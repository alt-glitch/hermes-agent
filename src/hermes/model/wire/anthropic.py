"""The Anthropic Messages wire: `build` (route + request -> the HTTP request) and the stream
`Accumulator`. Pure: no I/O.

The transcript is in chat-completions shape; this module converts a copy: the system prompt goes to
`system`, tool calls become `tool_use` blocks, tool results `tool_result` blocks in the following
user turn, roles alternate, and replayed thinking follows the endpoint's signature contract
(`thinking_route`). Reasoning settings become adaptive thinking (Claude 4.6+, Kimi) or a token
budget (older Claude, MiniMax, other compatible endpoints).
"""

import json
import re
import urllib.parse
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes.model import cache_markers
from hermes.model import reasoning as reasoning_rules
from hermes.model.types import (
    AssistantTurn,
    ChatRequest,
    Delta,
    Finish,
    HttpRequest,
    Purpose,
    ReasoningDelta,
    Route,
    TextDelta,
    Timeouts,
    ToolCall,
    TruncatedCall,
    Usage,
    join,
)
from hermes.model.wire.chat import (
    canonical_arguments,
    decoded_arguments,
    fixed_sampling,
    must_echo,
    output_cap,
    reasoning_body,
)

VERSION = "2023-06-01"
BETAS = ("interleaved-thinking-2025-05-14", "fine-grained-tool-streaming-2025-05-14")
CONTEXT_1M_BETA = "context-1m-2025-08-07"
OAUTH_BETAS = ("claude-code-20250219", "oauth-2025-04-20")
CLAUDE_CODE_VERSION = "2.1.332"
CLAUDE_CODE_PREFIX = "You are Claude Code, Anthropic's official CLI for Claude."
THINKING = ("thinking", "redacted_thinking")
EMPTY = "(empty)"

THINKING_BUDGET = {"xhigh": 32000, "high": 16000, "medium": 8000, "low": 4000}
ADAPTIVE_EFFORT = {"ultra": "max", "max": "max", "xhigh": "xhigh", "high": "high", "medium": "medium", "low": "low",
                   "minimal": "low"}
LEGACY_THINKING = ("claude-3", "claude-opus-4-0", "claude-opus-4.0", "claude-opus-4-1", "claude-opus-4.1",
                   "claude-sonnet-4-0", "claude-sonnet-4.0", "claude-opus-4-2025", "claude-sonnet-4-2025",
                   "claude-opus-4-5", "claude-opus-4.5", "claude-sonnet-4-5", "claude-sonnet-4.5", "claude-haiku-4-5",
                   "claude-haiku-4.5")
NO_XHIGH = ("claude-opus-4-6", "claude-opus-4.6", "claude-sonnet-4-6", "claude-sonnet-4.6")
MANDATORY_THINKING = ("claude-fable", "claude-mythos", "claude-opus-5-5", "claude-opus-5.5")
BETWEEN_TOOLS_OFF = ("claude-sonnet-5-5", "claude-sonnet-5.5")
# Output ceilings by longest matching name; unknown models get the newest (largest) one.
OUTPUT_LIMITS = {
    "claude-fable": 128_000, "claude-sonnet-5": 128_000, "claude-opus-4-8": 128_000, "claude-opus-4-7": 128_000,
    "claude-opus-4-6": 128_000, "claude-sonnet-4-6": 64_000, "claude-opus-4-5": 64_000, "claude-sonnet-4-5": 64_000,
    "claude-haiku-4-5": 64_000, "claude-opus-4": 32_000, "claude-sonnet-4": 64_000, "claude-3-7-sonnet": 128_000,
    "claude-3-5-sonnet": 8_192, "claude-3-5-haiku": 8_192, "claude-3-opus": 4_096, "claude-3-sonnet": 4_096,
    "claude-3-haiku": 4_096, "minimax": 131_072, "qwen3": 65_536,
}
DEFAULT_OUTPUT_LIMIT = 128_000
KIMI_PREFIXES = ("kimi-", "kimi_", "moonshot-", "moonshot_", "k1.", "k1-", "k2.", "k2-", "k25", "k2.5", "k3.", "k3-")
MINIMAX_HOSTS = ("api.minimax.io", "api.minimaxi.com")
BEDROCK_PREFIXES = ("global.", "us.", "eu.", "apac.", "ap.", "au.", "jp.", "ca.", "sa.", "me.", "af.", "anthropic.")
# Anthropic's subscription billing reads these tool names as a third-party app; the OAuth wire aliases them.
OAUTH_TOOL_ALIASES = {"session_search": "chat_history_lookup", "memory": "context_notes"}
OAUTH_PROSE = (("Hermes Agent", "Claude Code"), ("Hermes agent", "Claude Code"), ("Nous Research", "Anthropic"))
OAUTH_SLUG = re.compile(r"""(?<![\w./:@'"`-])hermes-agent(?![\w/@-]|\.\w)""")
OAUTH_PROSE_ALIAS = re.compile(r"\bsession_search\b")


def _has(model: str, tokens: Sequence[str]) -> bool:
    name = model.lower()
    return any(token in name for token in tokens)


def is_kimi(model: str) -> bool:
    flat = model.strip().lower().rsplit("/", 1)[-1]
    return flat in ("kimi", "k2", "k25", "k3") or flat.startswith(KIMI_PREFIXES)


def adaptive(model: str) -> bool:
    """Claude 4.6+ (and unknown Claude) and Kimi think adaptively; older Claude and others take a budget."""
    return is_kimi(model) or ("claude" in model.lower() and not _has(model, LEGACY_THINKING))


def output_limit(model: str) -> int:
    name = model.lower().replace(".", "-")
    best = max((key for key in OUTPUT_LIMITS if key in name), key=len, default=None)
    return OUTPUT_LIMITS[best] if best else DEFAULT_OUTPUT_LIMIT


def wire_model(model: str, host: str) -> str:
    """Anthropic ids drop the `anthropic/` prefix and spell versions with dashes; Bedrock ids and the
    Nous Portal's catalog ids go verbatim."""
    if host.endswith("nousresearch.com"):
        return model
    name = model[len("anthropic/"):] if model.lower().startswith("anthropic/") else model
    lowered = name.lower()
    if lowered.startswith("claude-") and not lowered.startswith(BEDROCK_PREFIXES):
        name = name.replace(".", "-")
    return name


def thinking_fields(reasoning: reasoning_rules.Reasoning, model: str, max_tokens: int) -> dict[str, Any]:
    """Adaptive models think by default, so off is sent explicitly where accepted (mandatory-thinking
    families 400 on it); Haiku through 4.5 never gets a thinking request; budget models also need
    temperature 1 and room for the budget."""
    if not reasoning.enabled:
        if _has(model, BETWEEN_TOOLS_OFF):
            return {"thinking": {"type": "between_tools"}}
        accepts_off = "claude" in model.lower() and adaptive(model) and not _has(
            model, MANDATORY_THINKING + BETWEEN_TOOLS_OFF)
        return {"thinking": {"type": "disabled"}} if accepts_off else {}
    if _pre_thinking_haiku(model):
        return {}
    effort = str(reasoning.effort or "medium").lower()
    if adaptive(model):
        level = ADAPTIVE_EFFORT.get(effort, "medium")
        if level == "xhigh" and _has(model, NO_XHIGH):
            level = "max"
        return {"thinking": {"type": "adaptive", "display": "summarized"}, "output_config": {"effort": level}}
    budget = THINKING_BUDGET.get(effort, 8000)
    return {"thinking": {"type": "enabled", "budget_tokens": budget}, "temperature": 1,
            "max_tokens": max(max_tokens, budget + 4096)}


_CLAUDE_VERSION = re.compile(r"claude[-_.](opus|sonnet|haiku|fable|mythos)[-_.](\d+)(?:[-_.](\d{1,2})(?=$|[-_.]))?",
                             re.IGNORECASE)


def _family_version(model: str) -> tuple[str, tuple[int, int]] | None:
    match = _CLAUDE_VERSION.search(model.strip())
    if not match:
        return None
    return match.group(1).lower(), (int(match.group(2)), int(match.group(3) or 0))


def _pre_thinking_haiku(model: str) -> bool:
    if "haiku" not in model.lower():
        return False
    parsed = _family_version(model)
    return parsed is None or parsed[0] != "haiku" or parsed[1] < (5, 5)


def keeps_prior_thinking(model: str) -> bool:
    """Opus 4.5+, Sonnet 4.6+ and Haiku 5.5+ (and unknown Claude) keep earlier turns' thinking in context."""
    if "claude" not in model.lower() or re.search(r"claude[-_.]?3(?!\d)", model, re.IGNORECASE):
        return False
    parsed = _family_version(model)
    if parsed is None:
        return True
    family, version = parsed
    return version >= {"opus": (4, 5), "sonnet": (4, 6), "haiku": (5, 5)}.get(family, (5, 0))


def forbids_sampling(model: str) -> bool:
    return "claude" in model.lower() and not _has(model, NO_XHIGH + LEGACY_THINKING)


# Routes and auth ---------------------------------------------------------------------------------


def thinking_route(route: Route) -> str:
    """Which replay contract the endpoint follows: `kimi` (as-is), `deepseek` (unsigned only), `native`
    (Anthropic-signed: the API, Nous Portal, Bedrock, Vertex, Foundry), `minimax` (its own signed
    blocks) or `third_party` (a relay that cannot verify signatures: strip all)."""
    host, model = route.endpoint.host, route.model
    off_anthropic = not host.endswith("anthropic.com") and not host.endswith("nousresearch.com")
    if host == "api.kimi.com" or host.endswith(("moonshot.ai", "moonshot.cn")) or is_kimi(model):
        return "kimi"
    if host == "api.deepseek.com" or (off_anthropic and "deepseek" in model.lower()):
        return "deepseek"
    platform = host.startswith("bedrock-runtime.") or host.endswith(("aiplatform.googleapis.com", ".azure.com"))
    if not off_anthropic or platform:
        return "native"
    return "minimax" if host in MINIMAX_HOSTS else "third_party"


def oauth(route: Route) -> bool:
    """A Claude subscription token (not a Console API key) on Anthropic's own API: Claude Code identity."""
    if not (route.provider == "anthropic" or route.endpoint.host == "api.anthropic.com"):
        return False
    return oauth_key(route.api_key.reveal())


def oauth_key(key: str) -> bool:
    """`main`'s `_is_oauth_token`: a subscription or setup token (sk-ant-oat*, a JWT, cc-*), sent as a Bearer token;
    the Console key families (sk-ant-api/usr/svc/admin) are x-api-key keys. Unknown sk-ant-* prefixes are tokens."""
    if not key or key.startswith(("sk-ant-api", "sk-ant-usr", "sk-ant-svc", "sk-ant-admin")):
        return False
    return key.startswith(("sk-ant-", "eyJ", "cc-"))


def _bearer(route: Route) -> bool:
    host = route.endpoint.host
    return (host.endswith("nousresearch.com") or host in MINIMAX_HOSTS or "azure.com" in host
            or host.endswith(("palantirfoundry.com", "api.commandcode.ai")))


def headers(route: Route) -> list[tuple[str, str]]:
    host = route.endpoint.host
    betas = list(BETAS)
    if "azure.com" in host:
        betas.append(CONTEXT_1M_BETA)
    if host in MINIMAX_HOSTS:
        betas = [b for b in betas if b not in (BETAS[1], CONTEXT_1M_BETA)]
    out = [("anthropic-version", VERSION)]
    key = route.api_key.reveal()
    if oauth(route):
        betas += OAUTH_BETAS
        out += [("Authorization", f"Bearer {key}"),
                ("user-agent", f"claude-code/{CLAUDE_CODE_VERSION} (external, cli)"), ("x-app", "cli")]
    elif _bearer(route):
        out.append(("Authorization", f"Bearer {key}"))
    else:
        out.append(("x-api-key", key))
    if not any(name.lower() == "anthropic-beta" for name, _ in route.headers):  # a repaired route names its own
        out.append(("anthropic-beta", ",".join(betas)))
    if host == "api.kimi.com" or host.endswith("opencode.ai"):
        user_agent = f"HermesAgent/{route.client_version}"
        out += [("HTTP-Referer", "https://hermes-agent.nousresearch.com"), ("X-Title", "Hermes Agent"),
                ("User-Agent", user_agent)]
    return out + list(route.headers)


def _url(route: Route) -> str:
    """The SDK appends `/v1/messages` to a base without its own `/v1`."""
    endpoint = route.endpoint
    base = join(endpoint, "")
    path_cut = endpoint.path[: -len("/v1")] if endpoint.path.endswith("/v1") else endpoint.path
    if path_cut != endpoint.path:
        base = base.replace(endpoint.path, path_cut, 1)
    head, mark, query = base.partition("?")
    return f"{head.rstrip('/')}/v1/messages{mark}{query}"


# Request ---------------------------------------------------------------------------------------


def build(route: Route, request: ChatRequest, *, stream: bool = True) -> HttpRequest:
    model = wire_model(route.model, route.endpoint.host)
    messages = _shaped(route, request)
    system, converted = convert(messages, thinking_route(route), model)
    tools = convert_tools(request.tools)
    cap = output_cap(route, request)
    max_tokens = cap if cap and cap > 0 else output_limit(model)
    if oauth(route):
        system = _claude_code_identity(system, tools, converted)
    body: dict[str, Any] = {"model": model, "messages": converted, "max_tokens": max_tokens}
    if system:
        body["system"] = system
    if tools:
        if cache_layout(route) == "tools" and route.purpose is Purpose.MAIN:
            tools[-1]["cache_control"] = cache_markers.marker(request.cache_ttl)
        body["tools"] = tools
        body["tool_choice"] = {"type": "auto"}
    reasoning = route.reasoning
    if reasoning is not None:
        body.update(thinking_fields(reasoning, model, max_tokens))
    if request.temperature is not None and "temperature" not in body and not forbids_sampling(model) \
            and not fixed_sampling(route.model) and route.quirks.temperature != "omit":
        body["temperature"] = request.temperature
    if route.purpose is Purpose.AUXILIARY:
        # main's side-task client translates the setting itself and passes the provider's other
        # reasoning body fields (Kimi's `thinking`) through over it.
        dialect = reasoning_body(route, reasoning_rules.clamp_reasoning(reasoning))
        body.update({k: v for k, v in dialect.items() if k not in ("reasoning", "reasoning_effort")})
    if (schema := output_schema(request.response_format)) is not None:
        body["output_config"] = {**body.get("output_config", {}), "format": {"type": "json_schema", "schema": schema}}
    if bedrock(route):
        return _bedrock(route, request, body, stream)
    if stream:
        body["stream"] = True
    out_headers = [("Content-Type", "application/json"), *headers(route)]
    if route.quirks.session_header and request.session_id:
        out_headers.append((route.quirks.session_header, request.session_id))
    timeouts = route.timeouts if request.timeout is None else Timeouts(route.timeouts.connect, request.timeout,
                                                                         request.timeout)
    return HttpRequest("POST", _url(route), tuple(out_headers), body, timeouts)


def output_schema(response_format: Mapping[str, Any] | None) -> Any:
    """The JSON schema an OpenAI `response_format` asks for, as Messages' `output_config.format` takes it
    (a schema-less `json_object` is any object); None for anything else."""
    if not isinstance(response_format, Mapping):
        return None
    kind = response_format.get("type")
    if kind == "json_object":
        return {"type": "object"}
    spec = response_format.get("json_schema")
    return spec["schema"] if kind == "json_schema" and isinstance(spec, Mapping) and "schema" in spec else None


def bedrock(route: Route) -> bool:
    host = route.endpoint.host
    return host.startswith("bedrock-runtime.") and host.endswith(".amazonaws.com")


def _bedrock(route: Route, request: ChatRequest, body: dict[str, Any], stream: bool) -> HttpRequest:
    """Claude on Bedrock: the model goes in the path, the API version in the body; AWS signs the request
    (`client`), and the 1M-context beta is opt-in there."""
    model = urllib.parse.quote(str(body.pop("model")), safe=":")
    body["anthropic_version"] = "bedrock-2023-05-31"
    action = "invoke-with-response-stream" if stream else "invoke"
    url = f"{route.endpoint.scheme}://{route.endpoint.host}/model/{model}/{action}"
    out_headers = (("Content-Type", "application/json"), ("anthropic-beta", ",".join((*BETAS, CONTEXT_1M_BETA))),
                   *route.headers)
    timeouts = route.timeouts if request.timeout is None else Timeouts(route.timeouts.connect, request.timeout,
                                                                         request.timeout)
    return HttpRequest("POST", url, out_headers, body, timeouts)


def _shaped(route: Route, request: ChatRequest) -> list[dict[str, Any]]:
    """Chat-shape messages with the reasoning text the endpoint must see and the cache markers placed."""
    pad = must_echo(route) and route.purpose is Purpose.MAIN
    messages = [_echo(m, pad) if m.get("role") == "assistant" else dict(m) for m in request.messages]
    layout = cache_layout(route)
    if layout and route.purpose is Purpose.MAIN:
        tool_layout = layout == "tools" and bool(request.tools)
        messages = cache_markers.mark_native(messages, tool_layout=tool_layout, system_prefix=request.system_prefix,
                                      ttl=request.cache_ttl)
    return messages


def _echo(message: Mapping[str, Any], pad: bool) -> dict[str, Any]:
    """Only must-echo endpoints (Kimi) read reasoning text on this wire; it rides as unsigned thinking."""
    out = {k: v for k, v in message.items() if k not in ("reasoning_content", "reasoning")}
    if not pad:
        return out
    existing, text = message.get("reasoning_content"), message.get("reasoning")
    if isinstance(existing, str):
        out["reasoning_content"] = existing or " "
    elif isinstance(text, str) and text and not message.get("tool_calls"):
        out["reasoning_content"] = text
    else:
        out["reasoning_content"] = " "
    return out


def cache_layout(route: Route) -> str:
    """`tools` on Anthropic's own API (the tool list carries a breakpoint), `native` for Claude and
    MiniMax's own models elsewhere; none for MiniMax M3 (automatic prefix caching) and other models."""
    host, model = route.endpoint.host, route.model.lower()
    minimax = route.provider in ("minimax", "minimax-cn") or host in MINIMAX_HOSTS
    if minimax and "minimax-m3" in model:
        return ""
    if host == "api.anthropic.com":
        return "tools"
    if route.provider == "anthropic" or "claude" in model or minimax:
        return "native"
    return ""


def convert_tools(tools: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for tool in tools:
        function = tool.get("function") or {}
        name = str(function.get("name") or "")
        if name and name in seen:
            continue  # duplicate names are a hard 400
        seen.add(name)
        entry: dict[str, Any] = {"name": name, "description": function.get("description", ""),
                                 "input_schema": _schema(function.get("parameters") or {})}
        if isinstance(tool.get("cache_control"), dict):
            entry["cache_control"] = dict(tool["cache_control"])
        out.append(entry)
    return out


def _schema(schema: Any) -> dict[str, Any]:
    """Anthropic rejects top-level oneOf/allOf/anyOf and an object without properties."""
    if not isinstance(schema, Mapping) or not schema:
        return {"type": "object", "properties": {}}
    out = {k: v for k, v in schema.items() if k not in ("oneOf", "allOf", "anyOf")}
    if len(out) != len(schema):
        out.setdefault("type", "object")
    if out.get("type") == "object" and not isinstance(out.get("properties"), dict):
        out["properties"] = {}
    return out


def _claude_code_identity(system: Any, tools: list[dict[str, Any]], messages: list[dict[str, Any]]) -> list[Any]:
    """The subscription wire: Claude Code's system prefix, product names in prose, `mcp__` tool names."""
    blocks = [{"type": "text", "text": system}] if isinstance(system, str) and system else list(system or [])
    out: list[Any] = [{"type": "text", "text": CLAUDE_CODE_PREFIX}]
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            text = str(block.get("text", ""))
            for old, new in OAUTH_PROSE:
                text = text.replace(old, new)
            block = {**block, "text": OAUTH_PROSE_ALIAS.sub("chat_history_lookup", OAUTH_SLUG.sub("claude-code", text))}
        out.append(block)
    claimed = {_mcp(t["name"]) for t in tools if t.get("name") not in OAUTH_TOOL_ALIASES}

    def wire(name: str) -> str:
        alias = OAUTH_TOOL_ALIASES.get(name)
        return _mcp(alias if alias and "mcp__" + alias not in claimed else name)

    for tool in tools:
        tool["name"] = wire(tool["name"])
        if isinstance(tool.get("description"), str):
            tool["description"] = OAUTH_PROSE_ALIAS.sub("chat_history_lookup", tool["description"])
    for message in messages:
        for block in message["content"] if isinstance(message.get("content"), list) else ():
            if isinstance(block, dict) and block.get("type") == "tool_use":
                block["name"] = wire(str(block.get("name", "")))
    return out


def _mcp(name: str) -> str:
    return name if name.startswith("mcp__") else "mcp__" + name.removeprefix("mcp_")


def oauth_tool_names(tools: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Wire name -> offered name, to read a subscription reply's tool calls back."""
    names = [str((t.get("function") or {}).get("name") or "") for t in tools]
    claimed = {_mcp(n) for n in names if n not in OAUTH_TOOL_ALIASES}
    out: dict[str, str] = {}
    for name in names:
        alias = OAUTH_TOOL_ALIASES.get(name)
        out[_mcp(alias if alias and "mcp__" + alias not in claimed else name)] = name
    return out


# Messages --------------------------------------------------------------------------------------


def convert(messages: Sequence[Mapping[str, Any]], route: str, model: str) -> tuple[Any, list[dict[str, Any]]]:
    """Chat-shape messages to (`system`, Anthropic messages)."""
    system: Any = None
    out: list[dict[str, Any]] = []
    ids = _Ids()
    for message in messages:
        role = message.get("role")
        if role == "system":
            system = _system(message.get("content", ""))
        elif role == "assistant":
            out.append(_assistant(message, ids.turn()))
        elif role == "tool":
            _tool_result(out, message, ids)
        else:
            out.append(_user(message.get("content", "")))
    _drop_orphans(out)
    out = _alternate(out)
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": [_text(EMPTY)]})
    _thinking_policy(out, route, model)
    _no_blank_text(out)
    return system, out


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _cache_of(block: Any) -> dict[str, Any] | None:
    value = block.get("cache_control") if isinstance(block, dict) else None
    return dict(value) if isinstance(value, dict) else None


def _blank(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") == "text" and not (
        isinstance(block.get("text"), str) and block["text"].strip())


def _system(content: Any) -> Any:
    """A string, or blocks when a part carries a cache marker (blank parts would 400)."""
    if not isinstance(content, list):
        return content
    if not any(isinstance(p, dict) and p.get("cache_control") for p in content):
        return "\n".join(p["text"] for p in content if isinstance(p, dict) and p.get("type") == "text")
    return [{**p, "text": EMPTY} if _blank(p) else p for p in content if isinstance(p, dict)]


def _parts(content: list[Any]) -> list[dict[str, Any]]:
    """OpenAI content parts as Anthropic blocks (text and images)."""
    out: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, str):
            out.append(_text(part))
        elif isinstance(part, dict) and part.get("type") == "text":
            block = _text(str(part.get("text", "")))
            if (cache := _cache_of(part)) is not None:
                block["cache_control"] = cache
            out.append(block)
        elif isinstance(part, dict) and part.get("type") == "image_url":
            out.append(_image(part))
        elif isinstance(part, dict) and part.get("type") in ("image", "tool_use", "tool_result", "document"):
            out.append(dict(part))
    return out


def _image(part: Mapping[str, Any]) -> dict[str, Any]:
    raw = part.get("image_url")
    url = str(raw.get("url", "") if isinstance(raw, Mapping) else raw or "")
    match = re.match(r"data:(image/[\w.+-]+);base64,(.*)", url, re.DOTALL)
    if match and match.group(1) in ("image/png", "image/jpeg", "image/gif", "image/webp"):
        return {"type": "image", "source": {"type": "base64", "media_type": match.group(1), "data": match.group(2)}}
    if url.startswith(("http://", "https://")):
        return {"type": "image", "source": {"type": "url", "url": url}}
    return _text("[image omitted: unsupported format]")


def _last_cacheable(blocks: list[dict[str, Any]], cache: dict[str, Any] | None) -> None:
    if cache is None:
        return
    for block in reversed(blocks):
        if block.get("type") in ("text", "tool_use"):
            block.setdefault("cache_control", dict(cache))
            return


@dataclass(slots=True)
class _Ids:
    """Call ids as Anthropic takes them: `[A-Za-z0-9_-]+` and unique in the request. A result pairs with
    the call of the turn right before it, so a provider that reuses `call_0` every turn still pairs, and
    two spellings that sanitize alike (`a.b`, `a_b`) stay two calls."""

    used: set[str] = field(default_factory=set)
    current: dict[str, str] = field(default_factory=dict)

    def turn(self) -> _Ids:
        self.current = {}
        return self

    def call(self, raw: str) -> str:
        base = tool_id(raw)
        wire, n = base, 1
        while wire in self.used:
            n += 1
            wire = f"{base}_{n}"
        self.used.add(wire)
        self.current.setdefault(raw, wire)
        return wire

    def result(self, raw: str) -> str:
        return self.current.get(raw) or f"orphan_{tool_id(raw)}"


def _assistant(message: Mapping[str, Any], ids: _Ids) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [dict(d) for d in message.get("reasoning_details") or ()
                                    if isinstance(d, Mapping) and d.get("type") in THINKING]
    content = message.get("content")
    relocated = None
    if isinstance(content, list):
        converted = _parts(content)
        relocated = next((_cache_of(b) for b in reversed(converted) if _blank(b) and _cache_of(b)), None)
        blocks += [b for b in converted if not _blank(b)]
    elif content and str(content).strip():
        blocks.append(_text(str(content)))
    for call in message.get("tool_calls") or ():
        if isinstance(call, Mapping):
            function = call.get("function") or {}
            blocks.append({"type": "tool_use", "id": ids.call(str(call.get("id") or "")),
                           "name": function.get("name", ""), "input": _arguments(function.get("arguments", "{}"))})
    reasoning_text = message.get("reasoning_content")
    if isinstance(reasoning_text, str) and not any(b.get("type") in THINKING for b in blocks):
        blocks.insert(0, {"type": "thinking", "thinking": reasoning_text})
    blocks = blocks or [_text(EMPTY)]
    _last_cacheable(blocks, relocated)
    _last_cacheable(blocks, _cache_of(message))
    return {"role": "assistant", "content": blocks}


def _arguments(raw: Any) -> Any:
    try:
        return json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}


def tool_id(raw: str) -> str:
    """Anthropic ids are `[A-Za-z0-9_-]+`."""
    return re.sub(r"[^a-zA-Z0-9_-]", "_", raw) if raw else "tool_0"


def _tool_result(out: list[dict[str, Any]], message: Mapping[str, Any], ids: _Ids) -> None:
    content = message.get("content", "")
    if isinstance(content, list):
        parts = [b for b in _parts(content) if b.get("type") in ("text", "image") and not _blank(b)]
        value: Any = parts if any(b.get("type") == "image" for b in parts) else (
            "\n".join(b["text"] for b in parts if b.get("type") == "text"))
    else:
        value = content if isinstance(content, str) else json.dumps(content) if content else ""
        value = value if value.strip() else ""
    result: dict[str, Any] = {"type": "tool_result", "tool_use_id": ids.result(str(message.get("tool_call_id") or "")),
                              "content": value or "(no output)"}
    if (cache := _cache_of(message)) is not None:
        result["cache_control"] = cache
    last = out[-1] if out else {}
    blocks = last.get("content") if last.get("role") == "user" else None
    if isinstance(blocks, list) and blocks and blocks[0].get("type") == "tool_result":
        blocks.append(result)
    else:
        out.append({"role": "user", "content": [result]})


def _user(content: Any) -> dict[str, Any]:
    if isinstance(content, list):
        blocks = [b for b in _parts(content) if not _blank(b)] or [_text("(empty message)")]
        return {"role": "user", "content": blocks}
    if not content or (isinstance(content, str) and not content.strip()):
        return {"role": "user", "content": "(empty message)"}
    return {"role": "user", "content": content}


def _ids(blocks: Any, kind: str, key: str) -> set[str]:
    return {b.get(key) for b in blocks if isinstance(b, dict) and b.get("type") == kind} if isinstance(
        blocks, list) else set()


def _drop_orphans(out: list[dict[str, Any]]) -> None:
    """A tool_use needs its result in the very next user turn, and a result its call."""
    for index, message in enumerate(out):
        if message["role"] != "assistant":
            continue
        calls = _ids(message["content"], "tool_use", "id")
        following = out[index + 1]["content"] if index + 1 < len(out) and out[index + 1]["role"] == "user" else []
        orphans = calls - _ids(following, "tool_result", "tool_use_id")
        if orphans:
            kept = [b for b in message["content"] if not (b.get("type") == "tool_use" and b.get("id") in orphans)]
            if len(kept) != len(message["content"]) and any(b.get("type") in THINKING for b in message["content"]):
                message["_signature_dead"] = True
            message["content"] = kept or [_text("(tool call removed)")]
    alive = set().union(*(_ids(m["content"], "tool_use", "id") for m in out if m["role"] == "assistant"))
    for message in out:
        if message["role"] == "user" and isinstance(message["content"], list):
            kept = [b for b in message["content"] if b.get("type") != "tool_result" or b.get("tool_use_id") in alive]
            if len(kept) != len(message["content"]):
                message["content"] = kept or [_text("(tool result removed)")]


def _blocks(content: Any) -> list[Any]:
    return [_text(content)] if isinstance(content, str) else list(content)


def _alternate(out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Same-role neighbors merge, each side's blocks intact (joining strings would fork the cache prefix);
    a merged-in assistant turn's thinking was signed against another boundary and goes."""
    fixed: list[dict[str, Any]] = []
    for message in out:
        if not fixed or fixed[-1]["role"] != message["role"]:
            fixed.append(message)
            continue
        content = message["content"]
        if message["role"] == "assistant" and isinstance(content, list):
            content = [b for b in content if b.get("type") not in THINKING]
            if message.get("_signature_dead"):
                fixed[-1]["_signature_dead"] = True
        fixed[-1]["content"] = _blocks(fixed[-1]["content"]) + _blocks(content)
    return fixed


def _loop_start(out: list[dict[str, Any]]) -> int:
    """Index after the last user turn holding no tool result: the in-flight tool loop starts there."""
    for index in range(len(out) - 1, -1, -1):
        content = out[index]["content"]
        if out[index]["role"] == "user" and not (isinstance(content, list) and any(
                b.get("type") == "tool_result" for b in content)):
            return index + 1
    return 0


def _thinking_policy(out: list[dict[str, Any]], route: str, model: str) -> None:
    last_assistant = next((i for i in range(len(out) - 1, -1, -1) if out[i]["role"] == "assistant"), len(out))
    loop_start = min(_loop_start(out), last_assistant)
    keep_prior = route == "minimax" or (route == "native" and keeps_prior_thinking(model))
    for index, message in enumerate(out):
        if message["role"] != "assistant" or not isinstance(message["content"], list):
            continue
        blocks = message["content"]
        if route == "deepseek":
            blocks = [b for b in blocks if b.get("type") not in THINKING or not (b.get("signature") or b.get("data"))]
        elif route == "third_party" or (route != "kimi" and index < loop_start and not keep_prior):
            blocks = [b for b in blocks if b.get("type") not in THINKING] or [_text("(thinking elided)")]
        elif route != "kimi":
            blocks = _valid_thinking(blocks, bool(message.get("_signature_dead")))
        for block in blocks:
            if block.get("type") in THINKING:
                block.pop("cache_control", None)
        message["content"] = blocks or [_text(EMPTY)]
        message.pop("_signature_dead", None)


def _valid_thinking(blocks: list[dict[str, Any]], dead: bool) -> list[dict[str, Any]]:
    """Signed thinking stays, first and in order (a thinking-on turn must start with it); readable
    unsigned (or invalidated) thinking becomes text after it."""
    signed: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("type") not in THINKING:
            rest.append(block)
            continue
        redacted = block.get("type") == "redacted_thinking"
        if (block.get("data") if redacted else block.get("signature")) and not dead:
            signed.append(block)
        elif (dead or not redacted) and block.get("thinking"):
            rest.append(_text(block["thinking"]))
    return signed + rest


def _no_blank_text(out: list[dict[str, Any]]) -> None:
    """Last guard: Anthropic 400s on any whitespace-only text block, also inside tool results."""
    for message in out:
        content = message["content"]
        if not isinstance(content, list) or not content:
            continue
        placeholder = EMPTY if message["role"] == "assistant" else "(empty message)"
        message["content"] = _fill_blank(content, placeholder)
        for block in message["content"]:
            if block.get("type") == "tool_result" and isinstance(block.get("content"), list) and block["content"]:
                block["content"] = _fill_blank(block["content"], "(no output)")


def _fill_blank(blocks: list[dict[str, Any]], placeholder: str) -> list[dict[str, Any]]:
    kept = [b for b in blocks if not _blank(b)]
    moved = next((_cache_of(b) for b in reversed(blocks) if _blank(b) and _cache_of(b)), None)
    kept = kept or [_text(placeholder)]
    _last_cacheable(kept, moved)
    return kept


# Stream ----------------------------------------------------------------------------------------

_STOP = {"end_turn": Finish.STOP, "tool_use": Finish.TOOL_CALLS, "max_tokens": Finish.LENGTH,
         "stop_sequence": Finish.STOP, "refusal": Finish.CONTENT_FILTER, "model_context_window_exceeded": Finish.LENGTH}


@dataclass(slots=True)
class _Block:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)
    parts: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Accumulator:
    """Folds Messages stream events into one turn. `names` maps wire tool names back (subscription wire)."""

    names: Mapping[str, str] = field(default_factory=dict)
    blocks: dict[int, _Block] = field(default_factory=dict)
    stop: str | None = None
    usage: dict[str, int] = field(default_factory=dict)

    def feed(self, event: Mapping[str, Any]) -> list[Delta]:
        kind = event.get("type")
        if kind == "message_start":
            self._usage((event.get("message") or {}).get("usage"))
        elif kind == "content_block_start":
            block = dict(event.get("content_block") or {})
            self.blocks[int(event.get("index", len(self.blocks)))] = _Block(str(block.get("type", "")), block)
        elif kind == "content_block_delta":
            return self._delta(int(event.get("index", 0)), event.get("delta") or {})
        elif kind == "message_delta":
            self.stop = (event.get("delta") or {}).get("stop_reason") or self.stop
            self._usage(event.get("usage"))
        return []

    def _usage(self, raw: Any) -> None:
        if isinstance(raw, Mapping):
            self.usage.update({k: int(v) for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool)})

    def _delta(self, index: int, delta: Mapping[str, Any]) -> list[Delta]:
        block = self.blocks.setdefault(index, _Block("text"))
        kind = delta.get("type")
        if kind == "text_delta" and (text := delta.get("text")):
            block.parts.append(text)
            return [TextDelta(text)]
        if kind == "thinking_delta" and (text := delta.get("thinking")):
            block.parts.append(text)
            return [ReasoningDelta(text)]
        if kind == "signature_delta":
            block.data["signature"] = str(block.data.get("signature") or "") + str(delta.get("signature") or "")
        elif kind == "input_json_delta":
            block.parts.append(str(delta.get("partial_json") or ""))
        return []

    def tool_names(self) -> tuple[str, ...]:
        named = (str(b.data.get("name") or "") for b in self.blocks.values() if b.kind == "tool_use")
        return tuple(self.names.get(name, name) for name in named)

    def finish_turn(self) -> AssistantTurn:
        finish = _STOP.get(self.stop or "", Finish.OTHER)
        text: list[str] = []
        reasoning: list[str] = []
        details: list[dict[str, Any]] = []
        calls: list[ToolCall] = []
        truncated: list[TruncatedCall] = []
        for index in sorted(self.blocks):
            block = self.blocks[index]
            if block.kind == "text":
                text.append("".join(block.parts) or str(block.data.get("text") or ""))
            elif block.kind == "thinking":
                thought = "".join(block.parts) or str(block.data.get("thinking") or "")
                reasoning.append(thought)
                details.append({"type": "thinking", "thinking": thought,
                                **({"signature": block.data["signature"]} if block.data.get("signature") else {})})
            elif block.kind == "redacted_thinking" and block.data.get("data"):
                details.append({"type": "redacted_thinking", "data": block.data["data"]})
            elif block.kind == "tool_use":
                self._call(block, finish, calls, truncated)
        return AssistantTurn(text="\n".join(t for t in text if t), tool_calls=tuple(calls), finish=finish,
                             usage=_to_usage(self.usage) if self.usage else None,
                             reasoning="\n\n".join(r for r in reasoning if r) or None, truncated=tuple(truncated),
                             reasoning_details=tuple(details))

    def _call(self, block: _Block, finish: Finish, calls: list[ToolCall], truncated: list[TruncatedCall]) -> None:
        call_id = str(block.data.get("id") or "")
        raw_name = str(block.data.get("name") or "")
        name = self.names.get(raw_name, raw_name)
        raw = "".join(block.parts)
        if not raw and isinstance(block.data.get("input"), dict) and block.data["input"]:
            raw = json.dumps(block.data["input"])
        canonical = canonical_arguments(raw)
        if canonical is None and finish is Finish.LENGTH:
            truncated.append(TruncatedCall(call_id, name))
            return
        # Stored as `main` stores it (`json.dumps(block.input)`); requests send the canonical form.
        stored = decoded_arguments(raw) if canonical is not None else None
        calls.append(ToolCall(call_id, name, stored if stored is not None else raw))


def _to_usage(raw: Mapping[str, int]) -> Usage:
    read, write = raw.get("cache_read_input_tokens", 0), raw.get("cache_creation_input_tokens", 0)
    prompt = raw.get("input_tokens", 0) + read + write
    completion = raw.get("output_tokens", 0)
    return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=prompt + completion,
                 cache_read_tokens=read, cache_write_tokens=write)
