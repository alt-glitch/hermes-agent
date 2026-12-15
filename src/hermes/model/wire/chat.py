"""The OpenAI-compatible chat-completions wire: `build` (route + request -> the HTTP request) and the
stream `Accumulator`. Pure: no I/O, no knowledge of the turn loop.

The transcript holds messages in this wire's shape, so `build` shapes a copy for the route (what
the endpoint may read, cache markers, the replayed-reasoning pad, message quirks) and adds the
route's parameters. Stored history is never touched.
"""

import hashlib
import json
import string
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.core.json import JsonObject
from hermes.model import moonshot_schema
from hermes.model import reasoning as reasoning_rules
from hermes.model.cache_markers import envelope_markers, mark_envelope
from hermes.model.errors import Classified, ModelError, Reason, classify
from hermes.model.repetition import dominated
from hermes.model.types import (
    ApiMode,
    AssistantTurn,
    ChatRequest,
    Finish,
    HttpRequest,
    Purpose,
    Route,
    TextDelta,
    Timeouts,
    ToolCall,
    TruncatedCall,
    Usage,
    join,
)
from hermes.model.wire import ReasoningParts

RC, R, RD = "reasoning_content", "reasoning", "reasoning_details"
ALL_CARRIERS = frozenset({RC, R, RD})
# Keys the transcript keeps for itself; strict endpoints 400 on any unknown message key.
PRIVATE_KEYS = frozenset({
    "codex_reasoning_items", "codex_message_items", "tool_name", "effect_disposition", "timestamp",
    "platform_message_id", "message_id", "api_content", "anthropic_content_blocks", "bedrock_content_blocks",
})
CALL_PRIVATE_KEYS = frozenset({"call_id", "response_item_id", "_codex_output_index"})

# Which reasoning keys a route's message schema reads, first match wins (providers, hosts).
CARRIER_ROUTES: tuple[tuple[frozenset[str], frozenset[str], tuple[str, ...]], ...] = (
    (frozenset(), frozenset({"mistral", "groq", "cerebras", "sambanova"}),
     ("mistral.ai", "groq.com", "cerebras.ai", "sambanova.ai", "hunyuan.cloud.tencent.com")),
    (frozenset({RC}), frozenset({"fireworks"}), ("fireworks.ai",)),
    (ALL_CARRIERS, frozenset({"openrouter", "kilocode", "ai-gateway", "nous"}),
     ("openrouter.ai", "kilo.ai", "ai-gateway.vercel.sh", "nousresearch.com")),
    (frozenset({RC, RD}), frozenset({"novita", "tencent-tokenhub", "minimax", "minimax-cn"}),
     ("novita.ai", "tokenhub.tencentmaas.com", "tokenhub-intl.tencentcloudmaas.com", "minimax.io", "minimaxi.com")),
    (frozenset({RC, R}), frozenset({"ollama-cloud", "lmstudio", "upstage"}), ("ollama.com", "upstage.ai")),
)
# Endpoints that 400 on a replayed assistant turn without non-empty `reasoning_content`
# (providers, model substrings, hosts).
MUST_ECHO: tuple[tuple[frozenset[str], tuple[str, ...], tuple[str, ...]], ...] = (
    (frozenset({"kimi-coding", "kimi-coding-cn"}), (), ("api.kimi.com", "moonshot.ai", "moonshot.cn")),
    (frozenset({"deepseek"}), ("deepseek",), ("api.deepseek.com",)),
    (frozenset({"xiaomi"}), ("mimo",), ("api.xiaomimimo.com", "xiaomimimo.com")),
    (frozenset(), ("stealth/missingno",), ()),
)
MISTRAL_MODELS = ("mistral", "magistral", "mixtral", "devstral", "codestral", "ministral", "pixtral", "voxtral")
DEVELOPER_ROLE_MODELS = ("gpt-5", "codex")
CLAUDE_SAMPLING_OK = ("claude-opus-4-6", "claude-opus-4.6", "claude-sonnet-4-6", "claude-sonnet-4.6", "claude-3",
                      "claude-opus-4-0", "claude-opus-4.0", "claude-opus-4-1", "claude-opus-4.1", "claude-sonnet-4-0",
                      "claude-sonnet-4.0", "claude-opus-4-2025", "claude-sonnet-4-2025", "claude-opus-4-5",
                      "claude-opus-4.5", "claude-sonnet-4-5", "claude-sonnet-4.5", "claude-haiku-4-5",
                      "claude-haiku-4.5")
MAX_COMPLETION_TOKENS_MODELS = ("gpt-4o", "gpt-4.1", "gpt-5", "o1", "o3", "o4")
ANTHROPIC_COMPAT = frozenset({"minimax", "minimax-oauth", "minimax-cn"})
# Structured-output types a provider refuses outright (DeepSeek: 400 "This response_format type is
# unavailable now"); a side task sends without the field there, as main does up front.
REFUSED_FORMATS: tuple[tuple[str, str, frozenset[str]], ...] = (
    ("deepseek", "api.deepseek.com", frozenset({"json_schema"})),)


def _on_host(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def carriers(route: Route) -> frozenset[str]:
    host = route.endpoint.host
    for keys, providers, hosts in CARRIER_ROUTES:
        if route.provider in providers or any(_on_host(host, h) for h in hosts):
            return keys
    from hermes.model.routing import is_local

    return frozenset({RC, R}) if is_local(route.endpoint) else frozenset({RC})


def must_echo(route: Route) -> bool:
    model, host = route.model.lower(), route.endpoint.host
    return any(route.provider in providers or any(s in model for s in subs) or any(_on_host(host, h) for h in hosts)
               for providers, subs, hosts in MUST_ECHO)


type Prepare = Callable[[list[JsonObject]], list[JsonObject]]


def build(route: Route, request: ChatRequest, *, stream: bool = True, prepare: Prepare | None = None) -> HttpRequest:
    quirks = route.quirks
    reasoning = reasoning_rules.clamp_reasoning(route.reasoning)
    messages = _messages(route, request.messages, request.cache_ttl, prepare)
    body: dict[str, Any] = {"model": route.model, "messages": messages}
    temperature = request.temperature
    if temperature is not None and quirks.temperature != "omit" and not fixed_sampling(route.model):
        body["temperature"] = temperature
    if request.tools:
        moonshot = moonshot_schema.is_moonshot(route.model) and route.purpose is Purpose.MAIN
        body["tools"] = moonshot_schema.tools(request.tools) if moonshot else list(request.tools)
    _max_tokens(body, route, request, reasoning)
    body.update(reasoning_body(route, reasoning))
    body.update(_provider_fields(route, request))
    body.update(_caller_body(request.extra_body, reasoning))
    if (response_format := structured_output(route, request)) is not None:
        body["response_format"] = response_format
    _prompt_cache_key(body, route, request)
    if stream:
        body["stream"] = True
        if route.local_runtime:
            body["return_progress"] = True  # llama-server streams prompt-reading progress
        if route.stream_usage and not _native_gemini(route):
            body["stream_options"] = {"include_usage": True}
    headers = [("Content-Type", "application/json"), ("Accept", "text/event-stream" if stream else "application/json"),
               *route.bearer(), *route.headers]
    if quirks.session_header and request.session_id:
        headers.append((quirks.session_header, request.session_id))
    timeouts = route.timeouts if request.timeout is None else Timeouts(route.timeouts.connect, request.timeout,
                                                                         request.timeout)
    return HttpRequest("POST", join(route.endpoint, "/chat/completions"), tuple(headers), body, timeouts)


def reasoning_body(route: Route, reasoning: reasoning_rules.Reasoning | None) -> dict[str, Any]:
    """The body fields the route's reasoning dialect writes for *reasoning* (already clamped)."""
    auxiliary = route.purpose is Purpose.AUXILIARY
    # A side task states a setting or none; there is no conversation default to protect.
    supports = reasoning is not None if auxiliary else reasoning_rules.supports_reasoning(
        route.quirks.supports_reasoning, route.model)
    context = reasoning_rules.Context(host=route.endpoint.host, port=route.endpoint.port, path=route.endpoint.path,
                                      supports_reasoning=supports, auxiliary=auxiliary)
    dialect = "nested" if auxiliary and route.quirks.reasoning == "none" else route.quirks.reasoning
    return reasoning_rules.DIALECTS[dialect](reasoning, route.model, context)


def _caller_body(extra: Mapping[str, Any] | None, reasoning: reasoning_rules.Reasoning | None) -> dict[str, Any]:
    """Body fields a side task adds. Its own `reasoning` object rides beside the route's setting,
    clamped to the wire vocabulary, and goes when the call turns reasoning off."""
    fields = dict(extra or {})
    own = fields.get("reasoning")
    if isinstance(own, Mapping):
        if reasoning is not None and not reasoning.enabled:
            fields.pop("reasoning")
        elif own.get("effort"):
            effort = str(own["effort"]).strip().lower()
            fields["reasoning"] = {**own, "effort": reasoning_rules.clamp(effort, reasoning_rules.OPENAI_COMPAT)}
    return fields


def structured_output(route: Route, request: ChatRequest) -> dict[str, Any] | None:
    """The request's `response_format`, unless this route refuses its type."""
    wanted = request.response_format
    if not isinstance(wanted, Mapping):
        return None
    kind = str(wanted.get("type") or "")
    for provider, host, refused in REFUSED_FORMATS:
        if (route.provider == provider or _on_host(route.endpoint.host, host)) and kind in refused:
            return None
    return dict(wanted)


def fixed_sampling(model: str) -> bool:
    """Models that 400 on any temperature but the default: Kimi (server-managed), OpenAI reasoning
    families, Gemini 3.6+, and Claude from Opus 4.7 on (unknown Claude too)."""
    name = model.strip().lower()
    flat = name.rsplit("/", 1)[-1]
    if flat.startswith("kimi-") or flat == "kimi":
        return True
    if flat.startswith(("gpt-5", "o1", "o3", "o4")) and not flat.startswith("gpt-5-chat"):
        return True
    if reasoning_rules.gemini_version(flat) >= (3, 6):
        return True
    return "claude" in name and not any(token in name for token in CLAUDE_SAMPLING_OK)


def _native_gemini(route: Route) -> bool:
    return route.endpoint.host == "generativelanguage.googleapis.com" and not route.endpoint.path.rstrip(
        "/").endswith("/openai")


# Messages --------------------------------------------------------------------------------------


def _messages(route: Route, messages: Sequence[Mapping[str, Any]], ttl: str = "5m",
              prepare: Prepare | None = None) -> list[dict[str, Any]]:
    """The conversation's messages as this route may read them. A side task's own short request goes
    as written: no replay pad, no cache markers (nothing reads it back)."""
    auxiliary = route.purpose is Purpose.AUXILIARY
    keys, pad = carriers(route), must_echo(route) and not auxiliary
    pad = pad and RC in keys
    mistral = route.provider == "mistral" or _on_host(route.endpoint.host, "mistral.ai") or any(
        marker in route.model.lower() for marker in MISTRAL_MODELS)
    shaped = [_sanitize(message, keys, pad, mistral, _keeps_signatures(route)) for message in messages]
    if route.quirks.prepare == "strip_tool_name":
        shaped = [{k: v for k, v in m.items() if k not in ("name", "tool_name")} if m.get("role") == "tool" else m
                  for m in shaped]
    if envelope_markers(route) and not auxiliary:
        shaped = mark_envelope(shaped, ttl)
    if route.quirks.prepare == "qwen_parts":
        shaped = _qwen_parts(shaped)
    if prepare is not None:
        shaped = prepare(shaped)
    if not auxiliary and shaped and shaped[0].get("role") == "system" and any(
            p in route.model.lower() for p in DEVELOPER_ROLE_MODELS):
        shaped[0] = {**shaped[0], "role": "developer"}
    return shaped


def _keeps_signatures(route: Route) -> bool:
    """Gemini routes replay tool-call thought signatures; every other strict schema rejects the key."""
    model = route.model.lower()
    return "gemini" in model or "gemma" in model or route.provider in ("gemini", "vertex") or any(
        _on_host(route.endpoint.host, h) for h in ("generativelanguage.googleapis.com", "aiplatform.googleapis.com"))


def _reasoning_text(message: Mapping[str, Any]) -> str | None:
    for key in (RC, R):
        value = message.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _sanitize(message: Mapping[str, Any], keys: frozenset[str], pad: bool, mistral: bool, signatures: bool
              ) -> dict[str, Any]:
    out = {k: v for k, v in message.items() if k not in PRIVATE_KEYS and not k.startswith("_")}
    role = out.get("role")
    if role == "tool":
        out.pop("name", None)
        if mistral and isinstance(out.get("tool_call_id"), str):
            out["tool_call_id"] = mistral_tool_id(_pairing_key(out["tool_call_id"]))
    if role != "assistant":
        return out
    text = _reasoning_text(message)
    for key in (RC, R):
        out.pop(key, None)
    if RC in keys and (text is not None or pad):
        out[RC] = text if text is not None else " "
    if R in keys and text is not None:
        out[R] = text
    if RD not in keys:
        out.pop(RD, None)
    elif isinstance(out.get(RD), list):
        # Responses items (encrypted reasoning, compaction) mean nothing to a chat endpoint.
        details = [d for d in out[RD] if not (isinstance(d, Mapping) and d.get("type") in ("reasoning", "compaction")
                                              and d.get("encrypted_content"))]
        if details:
            out[RD] = details
        else:
            out.pop(RD)
    calls = out.get("tool_calls")
    if "tool_calls" in out and not calls:
        out.pop("tool_calls")
    elif isinstance(calls, list):
        out["tool_calls"] = [_call(call, mistral, signatures) for call in calls]
    return out


def _call(call: Any, mistral: bool, signatures: bool) -> Any:
    if not isinstance(call, Mapping):
        return call
    out = {k: v for k, v in call.items() if k not in CALL_PRIVATE_KEYS}
    if "extra_content" in out and not (signatures and _has_signature(out["extra_content"])):
        out.pop("extra_content")
    if mistral and isinstance(call.get("id"), str):
        out["id"] = mistral_tool_id(_pairing_key(str(call.get("call_id") or call["id"])))
    return out


def _has_signature(extra: Any) -> bool:
    if not isinstance(extra, Mapping):
        return False
    candidate = extra.get("thought_signature")
    google = extra.get("google")
    if candidate is None and isinstance(google, Mapping):
        candidate = google.get("thought_signature")
    return isinstance(candidate, str) and bool(candidate.strip())


def _pairing_key(call_id: str) -> str:
    """The call half of a Responses composite id (`call|item`)."""
    return call_id.split("|", 1)[0] if "|" in call_id else call_id


_BASE62 = string.digits + string.ascii_uppercase + string.ascii_lowercase


def mistral_tool_id(key: str) -> str:
    """Mistral accepts only 9 alphanumerics; one source id always maps to the same 9 (cache prefix)."""
    if len(key) == 9 and key.isascii() and key.isalnum():
        return key
    number = int.from_bytes(hashlib.sha256(key.encode("utf-8", "surrogatepass")).digest()[:8], "big")
    chars = []
    for _ in range(9):
        number, rest = divmod(number, 62)
        chars.append(_BASE62[rest])
    return "".join(chars)


def _qwen_parts(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The Qwen Portal wants content as parts, and a cache marker on the system prompt."""
    out = []
    system_seen = False
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            message = {**message, "content": [{"type": "text", "text": content}]}
        elif isinstance(content, list):
            parts = [{"type": "text", "text": p} if isinstance(p, str) else p for p in content
                     if isinstance(p, str | dict)]
            message = {**message, "content": parts}
        if not system_seen and message.get("role") == "system":
            system_seen = True
            parts = message.get("content")
            if isinstance(parts, list) and parts and isinstance(parts[-1], dict):
                message = {**message, "content": [*parts[:-1], {**parts[-1], "cache_control": {"type": "ephemeral"}}]}
        out.append(message)
    return out


# Parameters ------------------------------------------------------------------------------------


def _max_tokens(body: dict[str, Any], route: Route, request: ChatRequest,
                reasoning: reasoning_rules.Reasoning | None) -> None:
    value = output_cap(route, request)
    if route.purpose is Purpose.MAIN and value is None:
        value = route.quirks.max_tokens
    if value is None:
        return
    config = reasoning_rules.gemini_thinking(reasoning, route.model)
    if reasoning_rules.gemini_needs_headroom(config):
        value = max(value, reasoning_rules.GEMINI_MAX_OUTPUT)
    body[max_tokens_field(route)] = value


def output_cap(route: Route, request: ChatRequest) -> int | None:
    """The caller's output cap as this route sends it. A side task's goes only where a route needs or
    honors it (OpenRouter budgets the whole window without one, NIM answers empty, Messages endpoints
    other than Anthropic's own take it, a managed llama-server decodes to the window); elsewhere the
    provider's default applies. Every wire reads the cap through here."""
    if route.purpose is Purpose.MAIN:
        return request.max_tokens
    forwards = (route.quirks.forwards_max_tokens or route.task == "moa_reference" or _native_gemini(route)
                or route.local_runtime or route.provider in ANTHROPIC_COMPAT
                or "/anthropic" in route.endpoint.path.lower()
                or (route.provider == "nous" and route.api_mode is ApiMode.ANTHROPIC))
    return request.max_tokens if forwards else None


def max_tokens_field(route: Route) -> str:
    """OpenAI's own hosts and newer OpenAI families reject `max_tokens`; a provider may name its own."""
    host = route.endpoint.host
    if host == "api.openai.com" or host.endswith(".openai.azure.com"):
        return "max_completion_tokens"
    if route.quirks.max_tokens_param:
        return route.quirks.max_tokens_param
    flat = route.model.strip().lower().rsplit("/", 1)[-1]
    return "max_completion_tokens" if flat.startswith(MAX_COMPLETION_TOKENS_MODELS) else "max_tokens"


def _provider_fields(route: Route, request: ChatRequest) -> dict[str, Any]:
    quirks = route.quirks
    fields: dict[str, Any] = dict(quirks.body)
    if quirks.tags:
        tags = ["product=hermes-agent", f"client=hermes-client-v{route.client_version}"]
        if request.session_id:
            tags.append(f"conversation={request.session_id}")
        fields["tags"] = tags
    if quirks.session_body and request.session_id and route.purpose is Purpose.MAIN:
        fields["session_id"] = request.session_id  # sticky routing for the conversation; side tasks go anywhere
    if quirks.qwen_metadata and request.session_id:
        fields["metadata"] = {"sessionId": request.session_id, "promptId": str(uuid.uuid4())}
    return fields


def _prompt_cache_key(body: dict[str, Any], route: Route, request: ChatRequest) -> None:
    if "prompt_cache_key" in body:
        body["prompt_cache_key"] = bounded_cache_key(body["prompt_cache_key"])
        if not body["prompt_cache_key"]:
            body.pop("prompt_cache_key")
        return
    if not (route.quirks.prompt_cache_key or route.endpoint.host == "api.openai.com"):
        return
    first = body["messages"][0] if body["messages"] else {}
    instructions = ""
    if first.get("role") in ("system", "developer"):
        content = first.get("content")
        instructions = content if isinstance(content, str) else json.dumps(
            content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if key := content_cache_key(instructions, body.get("tools"), request.session_id or ""):
        body["prompt_cache_key"] = key


def bounded_cache_key(value: Any) -> str | None:
    key = "" if value is None else str(value).strip()
    if not key:
        return None
    return key if len(key) <= 64 else "pck_" + hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()[:24]


def content_cache_key(instructions: str, tools: Any, scope: str) -> str | None:
    """`pck_` + a digest of the static prefix (scope, instructions, tools by name): equal prefixes of one
    conversation share a cache bucket across turns, unrelated conversations never do."""
    if not instructions and not tools:
        return None
    tools_part = ""
    if tools:
        ordered = sorted((t for t in tools if isinstance(t, Mapping)), key=lambda t: str(t.get("name") or t.get("type")
                                                                                          or ""))
        tools_part = json.dumps(ordered, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    content = f"{scope}\x00{instructions or ''}\x00{tools_part}"
    return "pck_" + hashlib.sha256(content.encode("utf-8", "replace")).hexdigest()[:24]


# Stream ----------------------------------------------------------------------------------------


def canonical_arguments(text: str) -> str | None:
    """The wire form every request repeats: sorted keys, no spaces, ASCII escapes. None when the
    text is not one JSON object (a cut or malformed call)."""
    try:
        value = json.loads(text) if text.strip() else {}
        if not isinstance(value, dict):
            return None
        # A number past float range (1e400) parses as inf, which has no JSON spelling: keep the text.
        return json.dumps(value, separators=(",", ":"), sort_keys=True, allow_nan=False)
    except ValueError:
        return None


def decoded_arguments(text: str) -> str | None:
    """The stored form of a call whose arguments arrive as a JSON value to decode (Messages, Bedrock):
    `main` keeps `json.dumps(<decoded input>)`, Python's default spelling. None when not one object."""
    try:
        value = json.loads(text) if text.strip() else {}
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    try:
        return json.dumps(value, allow_nan=False)
    except ValueError:  # a number past float range: keep the text
        return text


@dataclass(slots=True)
class _Call:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


_MERGED_DETAILS = {"reasoning.text": "text", "reasoning.summary": "summary"}
_FINISH = {"stop": Finish.STOP, "tool_calls": Finish.TOOL_CALLS, "function_call": Finish.TOOL_CALLS,
           "length": Finish.LENGTH, "content_filter": Finish.CONTENT_FILTER}


@dataclass(slots=True)
class Accumulator:
    text: list[str] = field(default_factory=list)
    reasoning: list[str] = field(default_factory=list)
    calls: dict[int, _Call] = field(default_factory=dict)
    finish: str | None = None
    usage: Usage | None = None
    reported_model: str = ""
    details: list[dict[str, Any]] = field(default_factory=list)   # `reasoning_details`, replayed as they came

    def feed(self, chunk: Mapping[str, Any]) -> list[TextDelta | ReasoningParts]:
        """Fold one chunk in; returns the text and reasoning it carried, for a live display."""
        if isinstance(model := chunk.get("model"), str) and model:
            self.reported_model = model
        if isinstance(chunk.get("usage"), dict):
            self.usage = _usage(chunk["usage"])
        kind, message = chunk.get("error_type"), chunk.get("error_message")
        if not chunk.get("choices") and (kind or message):
            # The choiceless error chunk of some OpenAI-compatible providers (DeepInfra; `main` 48cca664c6): the
            # request was refused, so it is not sent again as it is (a 400, never a timeout to retry).
            raise ModelError(classify(400, f"Provider in-stream error ({kind or 'unknown'}): {message or dict(chunk)}",
                                      code=str(kind or "")))
        deltas: list[TextDelta | ReasoningParts] = []
        for choice in chunk.get("choices") or ():
            error = choice.get("error")
            if isinstance(error, Mapping) and any(error.values()):
                raise ModelError(classify(None, str(error.get("message") or error), code=str(error.get("code") or "")))
            # `main`'s _PROVIDER_STREAM_ERROR_FINISH_REASONS
            if choice.get("finish_reason") in ("error", "error_finish"):
                raise ModelError(Classified(Reason.incomplete_response, None, "Provider reply ended with an error."))
            delta = choice.get("delta") or {}
            if text := delta.get("content"):
                self.text.append(text)
                deltas.append(TextDelta(text))
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if reasoning:
                self.reasoning.append(reasoning)
            details = "".join(self._feed_detail(item) for item in delta.get(RD) or ())
            if details or reasoning:
                deltas.append(ReasoningParts(reasoning or "", details))
            for part in delta.get("tool_calls") or ():
                self._feed_call(part)
            if choice.get("finish_reason"):
                self.finish = choice["finish_reason"]
        return deltas

    def _feed_detail(self, detail: object) -> str:
        """A streamed `reasoning_details` entry: consecutive fragments of one text or summary block
        are one entry (later fragments fill in the signature and id the first lacked); opaque
        entries stay apart. Hundreds of one-word entries are refused when replayed."""
        if not isinstance(detail, Mapping):
            return ""
        kind = detail.get("type")
        key = _MERGED_DETAILS.get(kind) if isinstance(kind, str) else None
        text = detail.get(key) if key else None
        last = self.details[-1] if self.details else None
        if last is not None and key and last.get("type") == kind and isinstance(text, str):
            last[key] = (last.get(key) or "") + text
            for name in ("signature", "id", "format", "index"):
                if last.get(name) in (None, "") and detail.get(name) not in (None, ""):
                    last[name] = detail[name]
        else:
            self.details.append(dict(detail))
        return text if isinstance(text, str) else ""

    def _feed_call(self, part: Mapping[str, Any]) -> None:
        call = self.calls.setdefault(int(part.get("index", len(self.calls))), _Call())
        call.id = part.get("id") or call.id
        function = part.get("function") or {}
        call.name = function.get("name") or call.name
        if function.get("arguments"):
            call.arguments.append(function["arguments"])

    def tool_names(self) -> tuple[str, ...]:
        return tuple(self.calls[index].name or "?" for index in sorted(self.calls))

    def finish_turn(self) -> AssistantTurn:
        if self.finish is None and (cut := self._cut_short()) is not None:
            return cut
        finish = _FINISH.get(str(self.finish or "").lower(), Finish.OTHER)
        complete: list[ToolCall] = []
        truncated: list[TruncatedCall] = []
        for index in sorted(self.calls):
            call = self.calls[index]
            text = "".join(call.arguments)
            canonical = canonical_arguments(text)
            # Cut off by the length limit before its JSON closed (or began): never run.
            if finish is Finish.LENGTH and (canonical is None or not text.strip()):
                truncated.append(TruncatedCall(call.id, call.name))
                continue
            # The provider's text is kept (requests send the canonical form); no text at all is `{}`.
            complete.append(ToolCall(call.id, call.name, text if text.strip() else canonical or text))
        return AssistantTurn(text="".join(self.text), tool_calls=tuple(complete), finish=finish, usage=self.usage,
                             reasoning="".join(self.reasoning) or None, truncated=tuple(truncated),
                             reasoning_details=tuple(self.details), reported_model=self.reported_model)


    def _cut_short(self) -> AssistantTurn | None:
        """A stream that ended cleanly with no `finish_reason`, as `main` reads it (`_finish_chat_stream`):
        nothing at all is an error to retry; a call whose arguments never closed, or text with no
        usage to prove the provider finished, is a partial reply whose calls are never run."""
        text, reasoning = "".join(self.text), "".join(self.reasoning) or None
        if not self.text and not self.reasoning and not self.calls:
            raise ModelError(Classified(Reason.incomplete_response, None, EMPTY_STREAM), stage="stream")
        # With no finish event an absent argument stream is a dropped call,
        # even for a tool that accepts {}. A loop may leave valid JSON too.
        calls = [self.calls[i] for i in sorted(self.calls)]
        arguments = ("".join(call.arguments) for call in calls)
        dropped = any(not raw.strip() or canonical_arguments(raw) is None or dominated(raw) for raw in arguments)
        if dropped or (not calls and self.usage is None):
            return AssistantTurn(text=text, tool_calls=(), finish=Finish.LENGTH, usage=self.usage, reasoning=reasoning,
                                 truncated=tuple(TruncatedCall(c.id, c.name) for c in calls), partial=True,
                                 reported_model=self.reported_model)
        return None


EMPTY_STREAM = ("Provider returned an empty stream with no finish_reason (possible upstream error or malformed SSE "
                "response).")


def _usage(raw: Mapping[str, Any]) -> Usage:
    """`main`'s chat usage shape (`_CHAT_USAGE_SHAPE`): the first non-zero of each bucket's names, OpenAI's
    first, then the Anthropic-style names proxies routing Claude use, then DeepSeek's."""
    details = raw.get("prompt_tokens_details") or {}
    completion = raw.get("completion_tokens_details") or {}
    details = details if isinstance(details, Mapping) else {}

    def first(*found: object) -> int:
        return next((int(v) for v in found if isinstance(v, int | float) and v), 0)

    return Usage(prompt_tokens=first(raw.get("prompt_tokens"), raw.get("input_tokens")),
                 completion_tokens=first(raw.get("completion_tokens"), raw.get("output_tokens")),
                 total_tokens=int(raw.get("total_tokens") or 0),
                 cache_read_tokens=first(details.get("cached_tokens"), raw.get("cache_read_input_tokens"),
                                         raw.get("prompt_cache_hit_tokens"), raw.get("cached_tokens")),
                 cache_write_tokens=first(details.get("cache_write_tokens"), details.get("cache_creation_input_tokens"),
                                          raw.get("cache_creation_input_tokens"), raw.get("cache_write_tokens")),
                 reasoning_tokens=int(completion.get("reasoning_tokens") or 0))
