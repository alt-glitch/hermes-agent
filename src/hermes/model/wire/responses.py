"""The OpenAI Responses wire, request side: `build` (route + request -> the HTTP request). The stream
side is `responses_stream`. Pure: no I/O, no knowledge of the turn loop.

One wire, several backends: OpenAI's API, the ChatGPT Codex backend, xAI, Ramp Router, Meta and
Azure. The transcript is in the chat-completions shape, so `build` converts a copy: the system
prompt becomes `instructions`, messages and tool calls become `input` items, tools become function
tools. Encrypted reasoning a previous reply minted is replayed only to the endpoint and model that
can open it (blobs are sealed to both; a foreign one is a 400).
"""

import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model import reasoning as rules
from hermes.model.types import (
    ChatRequest,
    HttpRequest,
    Purpose,
    Route,
    Timeouts,
    join,
)
from hermes.model.wire.chat import bounded_cache_key, content_cache_key

ENCRYPTED = "reasoning.encrypted_content"
MAX_ID = 64  # input ids, call ids and names past this are a non-retryable 400
# A request with no system prompt still needs instructions (the Codex backend 400s without them).
DEFAULT_INSTRUCTIONS = (
    "You are Hermes Agent, built by Nous Research. Be direct: match the length of your reply to the weight of the ask "
    "— a one-line question gets a one-line answer, and finished work gets a short report of what changed, what's "
    "verified, and what's left, never a replay of the process. No filler (\"Great question,\" \"I'd be happy to\"), no "
    "restating the request back, no re-summarizing what you already said, no narrating tool calls the user can see. "
    "Plain claims over adjectives; when unsure, say so plainly. Agree because it's right, not because the user said "
    "it. Depth is earned — give it when the user asks for detail, teaches, or the stakes demand it, not by default."
)
SIDE_TASK_INSTRUCTIONS = "You are a helpful assistant."
XAI_HOSTS = frozenset({"api.x.ai", "cli-chat-proxy.grok.com"})
OPENAI_HOSTS = frozenset({"api.openai.com", "chatgpt.com"})
RESIDENCY_HOSTS = frozenset({"us.api.openai.com", "eu.api.openai.com"})
# Function names a backend keeps for its own server-side tools (400 "function name 'X' is reserved").
OPENCODE_RESERVED = ("web_search", "search_files")
PERPLEXITY_RESERVED = ("web_search", "search_files", "fetch_url", "people_search", "finance_search")
ALIAS_PREFIX = "hermes_"
# The reverse map when no request was built: every alias any backend could have been sent.
DEFAULT_ALIASES: Mapping[str, str] = {ALIAS_PREFIX + name: name for name in
                                      (*PERPLEXITY_RESERVED, "tool_search")}
# GPT-6.2 and later bill top-level instructions uncached after the input: they go first, as developer.
DEVELOPER_MODELS = re.compile(r"(?:^|[/:.])gpt-(?:6\.(?:[2-9]|[1-9]\d+)|[7-9]|[1-9]\d+)(?:[-.]|$)")
# Models Bedrock Mantle keeps a 24h prompt cache for.
MANTLE_RETENTION = re.compile(r"(?:^|[./:])(?:gpt-5\.5-pro|gpt-5\.5|gpt-5\.4|gpt-5\.2|gpt-5\.1-codex-max|"
                              r"gpt-5\.1-codex-mini|gpt-5\.1-chat-latest|gpt-5\.1-codex|gpt-5\.1|gpt-5-codex|gpt-5|"
                              r"gpt-4\.1)(?:-\d{4}-\d{2}-\d{2})?$")
CRON_SESSION = re.compile(r"^(cron_.+)_\d{8}_\d{6}$")
FULLWIDTH_BAR = chr(0xFF5C)
HARMONY = re.compile(r"<\|(start|end|channel|message|constrain|return|call)\|>")
RASTER_IMAGES = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
ASSISTANT_IMAGE = "[Assistant image omitted during replay]"
PHASES = frozenset({"commentary", "final_answer"})
STATUSES = frozenset({"completed", "incomplete", "in_progress"})


# The backend -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Backend:
    """What a Responses endpoint is; every quirk below keys on this, not on strings."""

    codex: bool            # the ChatGPT Codex backend
    xai: bool
    openai_origin: bool    # api.openai.com itself, not a proxy or a lookalike
    azure: bool            # any Azure host: one replayed response's reasoning per request
    foundry: bool          # Foundry also refuses replayed reasoning right after a tool run
    issuer: str            # the stamp on reasoning this endpoint mints

    @classmethod
    def of(cls, route: Route) -> Backend:
        host, path = route.endpoint.host, route.endpoint.path.lower()
        codex = route.quirks.responses == "codex" or (_on(host, "chatgpt.com") and "/backend-api/codex" in path)
        xai = route.quirks.responses == "xai" or host in XAI_HOSTS
        foundry = route.provider == "azure-foundry" or _on(host, "services.ai.azure.com")
        issuer = "xai_responses" if xai else "codex_backend" if codex else f"other:{route.endpoint.url}"
        return cls(codex, xai, host == "api.openai.com", foundry or _on(host, "openai.azure.com"), foundry, issuer)


def _on(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _official_codex(endpoint: Endpoint) -> bool:
    return endpoint.scheme == "https" and endpoint.host == "chatgpt.com" and endpoint.port == 443 and (
        endpoint.path == "/backend-api/codex" or endpoint.path.startswith("/backend-api/codex/"))


def wire_model(model: str) -> str:
    """`-900k` is Hermes' own picker alias for a larger window; the backend knows only the base id."""
    return model[:-len("-900k")] if model.lower().endswith("-900k") else model


def _official_contract(route: Route, backend: Backend) -> bool:
    """Routes held to the GPT-6 Astra / 6.2 API contract (no off switch, no sampling knobs)."""
    if rules.is_gpt62(route.model):
        return backend.openai_origin or _official_codex(route.endpoint) or route.endpoint.host in RESIDENCY_HOSTS
    return rules.is_astra(route.model) and backend.openai_origin


# Build -----------------------------------------------------------------------------------------


def build(route: Route, request: ChatRequest, *, stream: bool = True) -> HttpRequest:
    backend = Backend.of(route)
    model = wire_model(route.model)
    side_task = route.purpose is Purpose.AUXILIARY
    instructions, messages = _split_system(request.messages, side_task)
    replay = not (backend.foundry and _ends_on_tool_run(messages))
    tools, aliases = wire_tools(route, request.tools, request.hosted)
    items = to_input(messages, backend, model, replay=replay, names={name: alias for alias, name in aliases.items()})
    body: dict[str, Any] = {"model": model, "instructions": instructions, "store": False, "input": items or (
        [{"type": "message", "role": "user", "content": ""}] if side_task else [])}
    if tools:
        body["tools"] = tools
        if not side_task:  # main's side-task client sends the tools alone
            body.update(tool_choice="auto", parallel_tool_calls=True)
    scope = _cache_scope(request.session_id)
    # A side task keys only on its static prefix; the conversation falls back to its own scope.
    key = bounded_cache_key(content_cache_key(instructions, tools, scope) or ("" if side_task else scope))
    if key and not backend.xai:
        body["prompt_cache_key"] = key
    if retention := route.quirks.cache_retention or _mantle_retention(route.endpoint, model):
        body["prompt_cache_retention"] = retention
    if side_task:
        body.update(_side_task_fields(route, backend, request.extra_body))
    else:
        body.update(_reasoning_fields(route, backend, model, replay))
        body.update(request.extra_body or {})
        body["model"] = model
        if not backend.codex and request.max_tokens is not None:
            body["max_output_tokens"] = request.max_tokens
    _apply_contracts(body, route, backend, model)
    headers = [("Content-Type", "application/json"), ("Accept", "text/event-stream" if stream else "application/json"),
               *route.bearer(), *route.headers]
    if backend.xai and request.session_id and not side_task:
        headers.append(("x-grok-conv-id", scope))
        body.setdefault("prompt_cache_key", key)  # xAI reads the key only beside a conversation id
    if "prompt_cache_key" in body and (bounded := bounded_cache_key(body.pop("prompt_cache_key"))):
        body["prompt_cache_key"] = bounded
    if backend.codex:
        headers.extend(_codex_identity(route))
        if not side_task:
            request_id = body.get("prompt_cache_key") or bounded_cache_key(scope)
            headers.extend((name, value) for name, value in (("session_id", request.session_id),
                                                             ("x-client-request-id", request_id)) if value)
        body.update({name: neutralize_harmony(body[name]) for name in ("instructions", "input", "tools")
                     if name in body})
    if stream:
        body["stream"] = True
    timeouts = route.timeouts if request.timeout is None else Timeouts(route.timeouts.connect, request.timeout,
                                                                         request.timeout)
    return HttpRequest("POST", join(route.endpoint, "/responses"), tuple(headers), body, timeouts)


def _split_system(messages: Sequence[Mapping[str, Any]], side_task: bool) -> tuple[str, Sequence[Mapping[str, Any]]]:
    """The system prompt as `instructions` (required by the Codex backend: a default stands in)."""
    default = SIDE_TASK_INSTRUCTIONS if side_task else DEFAULT_INSTRUCTIONS
    if messages and messages[0].get("role") == "system":
        content = messages[0].get("content")
        text = _plain_text(content) if isinstance(content, list) else str(content or "")
        return (text if side_task else text.strip()) or default, messages[1:]
    return default, messages


def _side_task_fields(route: Route, backend: Backend, extra: Mapping[str, Any] | None) -> dict[str, Any]:
    """A side task states its reasoning or sends none; of its chat-shaped body fields only the
    priority tier and a routing policy have a Responses spelling."""
    extra = extra or {}
    fields: dict[str, Any] = {}
    if isinstance(tier := extra.get("service_tier"), str) and tier.strip() and not backend.xai:
        fields["service_tier"] = tier.strip()
    if isinstance(extra.get("provider"), Mapping):
        fields["provider"] = dict(extra["provider"])
    # The route's own setting rides only where the provider has no reasoning dialect of its own (main
    # puts it in the generic `reasoning` object then; a dialect's top-level field never reaches this wire).
    setting = route.reasoning if route.quirks.reasoning in ("none", "nested") else None
    if isinstance(own := extra.get("reasoning"), Mapping):
        setting = rules.Reasoning(own.get("enabled") is not False, str(own.get("effort") or "") or None)
    # main's side tasks take the OpenAI vocabulary on every Responses route, xAI's included.
    supported = rules.responses_vocabulary(route.model, codex=backend.codex, openai_origin=backend.openai_origin,
                                           official=_official_contract(route, backend))
    return {**fields, **rules.side_task_reasoning(setting, supported, xai=backend.xai)}


def _cache_scope(session_id: str | None) -> str:
    """Repeat fires of one cron job share a scope: their session ids differ only in the timestamp."""
    sid = session_id or ""
    match = CRON_SESSION.match(sid)
    return match.group(1) if match else sid


def _mantle_retention(endpoint: Endpoint, model: str) -> str:
    parts = endpoint.host.split(".")
    mantle = len(parts) == 4 and parts[0] == "bedrock-mantle" and bool(parts[1]) and parts[2:] == ["api", "aws"]
    return "24h" if mantle and MANTLE_RETENTION.search(model.strip().lower().replace("_", "-")) else ""


def _apply_contracts(body: dict[str, Any], route: Route, backend: Backend, model: str) -> None:
    """Rules that hold after the caller's fields, so no override can put a rejected field back."""
    if not backend.xai and DEVELOPER_MODELS.search(model.strip().lower()):
        instructions = body.pop("instructions", None)
        items = body["input"]
        if isinstance(instructions, str) and instructions.strip() and not any(
                isinstance(i, Mapping) and i.get("role") == "developer" for i in items):
            body["input"] = [{"type": "message", "role": "developer",
                              "content": [{"type": "input_text", "text": instructions}]}, *items]
    if _official_contract(route, backend):
        reasoning = body.get("reasoning")
        if isinstance(reasoning, dict):
            requested = str(reasoning.get("effort") or "").strip().lower()
            reasoning["effort"] = rules.clamp(requested, rules.CODEX_ASTRA) if requested else "low"
        for name in ("temperature", "top_p", "top_logprobs", "logprobs", "prompt_cache_retention"):
            body.pop(name, None)
        if isinstance(body.get("include"), list):
            body["include"] = [i for i in body["include"] if "logprob" not in str(i).lower()]
    if backend.codex:
        body.pop("prompt_cache_retention", None)
    if backend.xai and not (rules.grok_efforts(route.model) == rules.XAI_GROK46
                            and body.get("service_tier") == "priority"):
        body.pop("service_tier", None)  # only Grok 4.6 takes priority processing; the rest 400 on the field


def _codex_identity(route: Route) -> list[tuple[str, str]]:
    """Who calls the Codex backend, and the workspace its OAuth token names (a residency-enforced
    workspace answers 401 without its region)."""
    if _official_codex(route.endpoint):
        headers = [("User-Agent", f"HermesAgent/{route.client_version}"), ("originator", "hermes-agent")]
    else:
        headers = [("User-Agent", "codex_cli_rs/0.0.0 (Hermes Agent)"), ("originator", "codex_cli_rs")]
    claims = _jwt_claims(route.api_key.reveal()).get("https://api.openai.com/auth")
    if isinstance(claims, Mapping):
        if isinstance(account := claims.get("chatgpt_account_id"), str) and account:
            headers.append(("ChatGPT-Account-ID", account))
        residency = claims.get("chatgpt_data_residency") or claims.get("chatgpt_compute_residency")
        if isinstance(residency, str) and residency.strip():
            headers.append(("x-openai-internal-codex-residency", residency.strip()))
    return headers


def _jwt_claims(token: str) -> Mapping[str, Any]:
    import base64

    parts = token.split(".")
    if len(parts) < 2:
        return {}
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return {}
    return claims if isinstance(claims, Mapping) else {}


# Reasoning -------------------------------------------------------------------------------------


def _vocabulary(route: Route, backend: Backend) -> tuple[str, ...]:
    if backend.xai:
        return rules.grok_efforts(route.model)
    return rules.responses_vocabulary(route.model, codex=backend.codex, openai_origin=backend.openai_origin,
                                      official=_official_contract(route, backend))


def _reasoning_fields(route: Route, backend: Backend, model: str, replay: bool) -> dict[str, Any]:
    all_turns = not backend.codex and backend.openai_origin and rules.all_turns_family(model) is not None
    return rules.responses_reasoning(route.reasoning, model, _vocabulary(route, backend), xai=backend.xai,
                                     all_turns=all_turns, include=[ENCRYPTED] if replay else [])


# Tools -----------------------------------------------------------------------------------------


def wire_tools(route: Route, tools: Iterable[Mapping[str, Any]],
               hosted: frozenset[str] = frozenset()) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Chat-shaped tools as Responses function tools, and `{wire alias: name}` for every reserved
    name renamed on this route (the accumulator maps replies back). A *hosted* `web_search` on the Codex
    backend is OpenAI's server-side search instead, last (`main`'s 1:1 swap, never an additional grant)."""
    backend = Backend.of(route)
    native = backend.codex and "web_search" in hosted
    converted = []
    for tool in tools:
        fn: Mapping[str, Any] = tool["function"] if isinstance(tool.get("function"), Mapping) else {}
        name = fn.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        if native and name == "web_search":
            continue
        parameters = fn.get("parameters", {"type": "object", "properties": {}})
        converted.append({"type": "function", "name": name, "description": fn.get("description", ""),
                          "strict": fn["strict"] if isinstance(fn.get("strict"), bool) else False,
                          "parameters": _xai_schema(parameters) if backend.xai else parameters})
    out, aliases = _alias(converted, _reserved(route, backend))
    if native and any(t.get("function", {}).get("name") == "web_search" for t in tools):
        out.append({"type": "web_search"})
    return out, aliases


def _reserved(route: Route, backend: Backend) -> tuple[str, ...]:
    host = route.endpoint.host
    names: list[str] = []
    if backend.xai:
        names.append("web_search")  # a client `web_search` collides with Grok's own: the turn never completes
    if route.provider in ("opencode-zen", "opencode-go") or host == "opencode.ai":
        names.extend(OPENCODE_RESERVED)
    if host == "api.perplexity.ai":
        names.extend(PERPLEXITY_RESERVED)
    if backend.xai or backend.codex or host in OPENAI_HOSTS:
        names.append("tool_search")
    return tuple(names)


def _alias(tools: list[dict[str, Any]], reserved: tuple[str, ...]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    taken = {tool["name"] for tool in tools}
    aliases: dict[str, str] = {}
    out = []
    for tool in tools:
        if tool["name"] in reserved:
            base = alias = ALIAS_PREFIX + tool["name"]
            suffix = 2
            while alias in taken:
                alias, suffix = f"{base}_{suffix}", suffix + 1
            taken.add(alias)
            aliases[alias] = tool["name"]
            tool = {**tool, "name": alias}
        out.append(tool)
    return out, aliases


def _xai_schema(node: Any) -> Any:
    """xAI's grammar compiler 400s on `pattern`/`format` keywords and on enums of `/` values."""
    if isinstance(node, list):
        return [_xai_schema(item) for item in node]
    if not isinstance(node, Mapping):
        return node
    schema = bool(node.keys() & {"type", "anyOf", "oneOf", "allOf"})
    enum = node.get("enum")
    slash_enum = isinstance(enum, list) and any(isinstance(v, str) and "/" in v for v in enum)
    return {key: _xai_schema(value) for key, value in node.items()
            if not (schema and key in ("pattern", "format")) and not (slash_enum and key == "enum")}


def neutralize_harmony(value: Any) -> Any:
    """The Codex backend refuses literal Harmony tokens (`<|start|>`...) anywhere in a request; fullwidth
    bars keep them legible. It strips format characters before checking, so the match does too."""
    if isinstance(value, list):
        return [neutralize_harmony(item) for item in value]
    if isinstance(value, Mapping):
        return {key: neutralize_harmony(item) for key, item in value.items()}
    if not isinstance(value, str) or "<" not in value or "|" not in value:
        return value
    kept = [i for i, char in enumerate(value) if unicodedata.category(char) != "Cf"]
    visible = "".join(value[i] for i in kept)
    out, cursor = [], 0
    for match in HARMONY.finditer(visible):
        start, end = kept[match.start()], kept[match.end() - 1] + 1
        out += [value[cursor:start], f"<{FULLWIDTH_BAR}{match.group(1)}{FULLWIDTH_BAR}>"]
        cursor = end
    return "".join(out) + value[cursor:]


# Input -----------------------------------------------------------------------------------------


def clamp_id(call_id: str) -> str:
    """A call id within the 64-character cap; one long id always maps to the same surrogate, so a call
    and its output agree."""
    if len(call_id) <= MAX_ID:
        return call_id
    return "call_" + hashlib.sha256(call_id.encode("utf-8", "replace")).hexdigest()[:32]


def _split_id(raw: Any) -> tuple[str | None, str | None]:
    """A stored id as (call id, item id): `call|fc` composites, a bare `fc_` item id, or a call id."""
    value = raw.strip() if isinstance(raw, str) else ""
    if "|" in value:
        call, item = value.split("|", 1)
        return call.strip() or None, item.strip() or None
    if not value:
        return None, None
    return (None, value) if value.startswith("fc_") else (value, None)


def _from_item_id(item_id: str | None) -> str | None:
    return f"call_{item_id[3:]}" if item_id and item_id.startswith("fc_") and len(item_id) > 3 else None


def _spellings(*raw: Any) -> frozenset[str]:
    names: set[str] = set()
    for value in raw:
        if isinstance(value, str) and value.strip():
            call, item = _split_id(value)
            names.update(n for n in (value.strip(), call, item, _from_item_id(item)) if n)
    return frozenset(names)


@dataclass(slots=True)
class _CallIds:
    """Wire call ids for one request. Unique across it (stored ids like `terminal:0` recur turn after turn,
    and a strict validator rejects the repeat), and each output takes the id of the call it answers: the
    oldest open call whose `id` it names verbatim (the transcript's own key), else whose `call_id` it
    names, else either up to whitespace, else one it shares a spelling with."""

    taken: set[str] = field(default_factory=set)
    open: list[tuple[tuple[frozenset[str], ...], str]] = field(default_factory=list)

    def for_call(self, call: Mapping[str, Any], call_id: str) -> str:
        base = wire = clamp_id(call_id)
        n = 1
        while wire in self.taken:
            wire, n = clamp_id(f"{base}_dup{n}"), n + 1
        self.taken.add(wire)
        written = [v if isinstance(v, str) and v.strip() else "" for v in (call.get("id"), call.get("call_id"))]
        keys = (frozenset(written[:1]), frozenset(written[1:]), frozenset(v.strip() for v in written),
                _spellings(call.get("id"), call.get("call_id"), call.get("response_item_id")))
        self.open.append((keys, wire))
        return wire

    def for_output(self, raw: str, fallback: str) -> str:
        verbatim = frozenset({raw}) if raw.strip() else frozenset()
        for tier, wanted in enumerate((verbatim, verbatim, frozenset({raw.strip()}) - {""}, _spellings(raw))):
            for index, (keys, wire) in enumerate(self.open):
                if wanted & keys[tier]:
                    del self.open[index]
                    return wire
        return clamp_id(fallback)


def derive_call_id(call: Mapping[str, Any], name: str, arguments: str, index: int, *, from_item: bool = True) -> str:
    """An explicit call id, else the call half of a composite id, else (on replay) the one an `fc_` item id
    implies, else a digest of the call (a random one would break the prompt cache)."""
    explicit = call.get("call_id")
    embedded, item = _split_id(call.get("id"))
    for candidate in (explicit, embedded, _from_item_id(item) if from_item else None):
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    seed = f"{name}:{arguments}:{index}"
    return "call_" + hashlib.sha256(seed.encode("utf-8", "replace")).hexdigest()[:12]


def tool_name(name: Any) -> str:
    """A replayed name as `^[A-Za-z0-9_-]{1,64}$`; a valid one is kept byte for byte (prompt cache)."""
    if not isinstance(name, str):
        return "fn"
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        return name
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9_-]", "_", name.strip())).strip("_")[:64] or "fn"


@dataclass(slots=True)
class _Input:
    """One conversion of a transcript into `input` items."""

    backend: Backend
    model: str
    replay: bool
    names: Mapping[str, str]       # a replayed call names its tool the way this request declares it
    newest: int = -1               # Azure: the one assistant row whose reasoning is replayed
    ids: _CallIds = field(default_factory=_CallIds)
    seen: set[str] = field(default_factory=set)
    items: list[dict[str, Any]] = field(default_factory=list)

    def typed(self, value: Any, role: str) -> Any:
        """The Codex backend takes only typed parts (a plain string content is "Unsupported content type")."""
        if self.backend.codex and isinstance(value, str):
            return [{"type": "output_text" if role == "assistant" else "input_text", "text": value}]
        return value


def to_input(messages: Sequence[Mapping[str, Any]], backend: Backend, model: str, *, replay: bool = True,
             names: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """The conversation (system prompt removed) as Responses input items."""
    state = _Input(backend, model, replay, names or {})
    if backend.azure:
        state.newest = max((i for i, m in enumerate(messages) if m.get("role") == "assistant" and any(
            item.get("type") != "compaction" for item in _stored_reasoning(m))), default=-1)
    for index, message in enumerate(messages):
        role = message.get("role")
        if role == "tool":
            state.items.extend(_tool_output(message, state))
        elif role == "user":
            content = message.get("content")
            parts = _parts(content, "user") if isinstance(content, list) else []
            text = _plain_text(content) if isinstance(content, list) else str(content or "")
            state.items.append({"type": "message", "role": "user", "content": state.typed(parts or text, "user")})
        elif role == "assistant":
            state.items.extend(_assistant(message, state, index))
    return state.items


def _tool_output(message: Mapping[str, Any], state: _Input) -> list[dict[str, Any]]:
    raw = message.get("tool_call_id")
    call, item = _split_id(raw)
    fallback = call or _from_item_id(item) or (raw.strip() if isinstance(raw, str) else "")
    if not fallback:
        return []
    content = message.get("content")
    output: Any = (_parts(content, "user") or "") if isinstance(content, list) else str(content or "")
    return [{"type": "function_call_output", "call_id": state.ids.for_output(str(raw), fallback), "output": output}]


def _stored_reasoning(message: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Encrypted items a row carries: `codex_reasoning_items` (sessions written before the rewrite) and
    the Responses entries of `reasoning_details`."""
    found = []
    for key in ("codex_reasoning_items", "reasoning_details"):
        for item in message.get(key) or ():
            if isinstance(item, Mapping) and item.get("type") in ("reasoning", "compaction") \
                    and item.get("encrypted_content"):
                found.append(item)
    return found


def _assistant(message: Mapping[str, Any], state: _Input, index: int) -> list[dict[str, Any]]:
    stored = _stored_reasoning(message)
    keep = state.replay and (state.newest < 0 or index == state.newest)
    reasoning = [(_position(i, "reasoning"), _replayed(i)) for i in stored if keep and _readable(i, state)]
    # A message id minted beside a reasoning item is bound to it; replaying it alone is a 400.
    linked = bool(stored) or bool(message.get("codex_reasoning_trimmed"))
    messages = [(_position(raw, "message"), item) for raw in message.get("codex_message_items") or ()
                if (item := _message_item(raw, linked, state)) is not None]
    content = message.get("content")
    parts = _parts(content, "assistant") if isinstance(content, list) else []
    text = _plain_text(content) if isinstance(content, list) else str(content or "")
    fallback: Any = None
    if not messages:
        fallback = parts or (text if text.strip() else "" if reasoning else None)
    calls = []
    for call in message.get("tool_calls") or ():
        fn = call.get("function") if isinstance(call, Mapping) and isinstance(call.get("function"), Mapping) else None
        if fn is None or not isinstance(fn.get("name"), str) or not fn["name"].strip():
            continue
        arguments = _arguments(fn.get("arguments", "{}"))
        call_id = derive_call_id(call, fn["name"], arguments, len(state.items) + len(reasoning) + len(messages) +
                           (fallback is not None) + len(calls))
        calls.append((_position(call, "function_call"), {"type": "function_call", "call_id":
                      state.ids.for_call(call, call_id), "name": tool_name(state.names.get(fn["name"], fn["name"])),
                      "arguments": arguments}))
    items = [item for _, item in sorted([*reasoning, *messages, *calls], key=lambda pair: pair[0])]
    # Reasoning followed only by calls needs no message; one alone needs a non-empty one (strict servers 400 on "").
    if fallback is not None and not (fallback == "" and calls):
        follower: dict[str, Any] = {"type": "message", "role": "assistant",
                                    "content": state.typed(" " if fallback == "" else fallback, "assistant")}
        if (phase := str(message.get("phase") or "").strip().lower()) in PHASES:
            follower["phase"] = phase
        at = next((i for i, item in enumerate(items) if item["type"] == "function_call"), len(items))
        items.insert(at, follower)
    return items


def _position(raw: Any, kind: str) -> float:
    """Where a stored item sat in its reply; rows from before positions were kept sort calls last."""
    index = raw.get("_codex_output_index") if isinstance(raw, Mapping) else None
    if type(index) is int and index >= 0:
        return index
    return math.inf if kind == "function_call" else -1


def _readable(item: Mapping[str, Any], state: _Input) -> bool:
    """Only the issuer and model that minted a blob can open it; api.openai.com also opens a sibling
    variant's blob within one all-turns family. Unstamped (older) items trust the endpoint."""
    if item.get("type") == "compaction":
        return False  # a checkpoint erases everything before it; only native compaction may send one
    item_id = item.get("id")
    if isinstance(item_id, str) and item_id in state.seen:
        return False
    issuer = _canonical_issuer(item.get("_issuer_kind"))
    if issuer is not None and issuer != state.backend.issuer:
        return False
    minted = item.get("_issuer_model")
    if minted is not None and minted != state.model:
        family = rules.all_turns_family(state.model)
        if not (family and family == rules.all_turns_family(str(minted)) and state.backend.openai_origin):
            return False
    if isinstance(item_id, str) and item_id:
        state.seen.add(item_id)
    return True


def _canonical_issuer(kind: Any) -> str | None:
    if isinstance(kind, str) and kind.startswith("other:"):
        try:
            return "other:" + Endpoint.parse(kind[len("other:"):]).url
        except ValueError:
            return kind
    return kind if isinstance(kind, str) else None


def _replayed(item: Mapping[str, Any]) -> dict[str, Any]:
    """Only the API's own fields: the item id 404s under `store: false`; the stamps are Hermes'."""
    summary = item.get("summary")
    return {"type": "reasoning", "encrypted_content": item["encrypted_content"],
            "summary": list(summary) if isinstance(summary, list) else []}


def _message_item(raw: Any, linked: bool, state: _Input) -> dict[str, Any] | None:
    """A stored assistant message item replayed exactly (id, phase) for prefix-cache hits."""
    if not isinstance(raw, Mapping) or raw.get("type") != "message" or raw.get("role") != "assistant":
        return None
    content = [{"type": "output_text", "text": str(part.get("text") or "")} for part in raw.get("content") or ()
               if isinstance(part, Mapping) and str(part.get("type") or "").strip() in ("output_text", "text")]
    if not content:
        return None
    status = str(raw.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_")
    item: dict[str, Any] = {"type": "message", "role": "assistant", "status": status if status in STATUSES
                            else "completed", "content": content}
    item_id = raw.get("id")
    # The Codex backend takes only its own `msg` ids; foreign issuers mint short UUIDs it rejects.
    if not linked and isinstance(item_id, str) and item_id.strip() and len(item_id.strip()) <= MAX_ID and not (
            state.backend.codex and not item_id.strip().startswith("msg")):
        item["id"] = item_id.strip()
    if isinstance(phase := raw.get("phase"), str) and phase.strip():
        item["phase"] = phase.strip()
    return item


def _arguments(arguments: Any) -> str:
    if isinstance(arguments, dict):
        arguments = json.dumps(arguments, ensure_ascii=False)
    return str(arguments).strip() or "{}"


def _plain_text(content: list[Any]) -> str:
    return "".join(p if isinstance(p, str) else str(p.get("text") or "") for p in content
                   if isinstance(p, str) or (isinstance(p, Mapping) and _part_type(p) in ("text", "input_text",
                                                                                          "output_text")))


def _part_type(part: Mapping[str, Any]) -> str:
    return str(part.get("type") or "").strip().lower()


def _parts(content: list[Any], role: str) -> list[dict[str, Any]]:
    """Chat content parts as Responses parts. Text is `input_text` from the user and `output_text` from
    the assistant (the API rejects the other); an image is legal only from the user."""
    text_type = "output_text" if role == "assistant" else "input_text"
    out: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            if part:
                out.append({"type": text_type, "text": part})
            continue
        if not isinstance(part, Mapping):
            continue
        kind = _part_type(part)
        if kind in ("video", "video_url", "input_video"):
            raise ValueError(f"the Responses wire does not take {kind} input; use a video-capable provider")
        if kind in ("text", "input_text", "output_text") and isinstance(part.get("text"), str) and part["text"]:
            out.append({"type": text_type, "text": part["text"]})
        elif kind in ("image_url", "input_image") and (image := _image(part, role)) is not None:
            out.append(image)
    return out


def _image(part: Mapping[str, Any], role: str) -> dict[str, Any] | None:
    if role == "assistant":
        return {"type": "output_text", "text": ASSISTANT_IMAGE}  # an assistant image 400s every later replay
    url, detail = part.get("image_url"), part.get("detail")
    if isinstance(url, Mapping):
        url, detail = url.get("url"), url.get("detail", detail)
    if not isinstance(url, str) or not url:
        return None
    header = url.partition(",")[0].lower()
    if header.startswith("data:image/"):
        subtype = header[len("data:image/"):].split(";", 1)[0].strip() or "unknown"
        mime = "image/jpeg" if subtype == "jpg" else f"image/{subtype}"
        if mime not in RASTER_IMAGES:  # one unsupported inline image 400s the whole request, every turn
            return {"type": "input_text", "text": f"[image omitted: {mime} is not a supported image format]"}
    image = {"type": "input_image", "image_url": url}
    if isinstance(detail, str) and detail.strip():
        image["detail"] = detail.strip()
    return image


def _ends_on_tool_run(messages: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the request ends on the results of the assistant turn before them (Foundry refuses
    replayed reasoning in exactly that request)."""
    trailing: set[str] = set()
    for message in reversed(messages):
        role = message.get("role")
        if role == "system":
            continue
        if role == "tool":
            names = _spellings(message.get("tool_call_id"))
            if not names:
                return False
            trailing |= names
            continue
        return role == "assistant" and any(
            trailing & _spellings(call.get("id"), call.get("call_id"))
            for call in message.get("tool_calls") or () if isinstance(call, Mapping))
    return False
