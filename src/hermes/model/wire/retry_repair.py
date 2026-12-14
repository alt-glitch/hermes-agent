"""The REPAIR step of the error ladder: what the retry after a refused request sends.

`repair(route, request, classified)` returns the reshaped route and request `main` resends for that
refusal on that wire, or None where `main` resends nothing different (it then falls back or stops).
Pure: the caller decides whether to retry and keeps a repaired route for the session when the change
is a verdict about the route (a refused cache point, `stream_options`, a beta) as `main` remembers it.
"""

import dataclasses
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.model import reasoning as rules
from hermes.model.errors import Classified, Reason
from hermes.model.pictures import Fitter, PictureLimit
from hermes.model.types import ApiMode, ChatRequest, Purpose, Route

IMAGE_PARTS = frozenset({"image_url", "input_image"})
IMAGE_REMOVED = "[image content removed — server does not support images]"
TOOL_IMAGE_REMOVED = "[image content removed — provider does not accept list-type tool message content]"
CACHE_PLACEMENTS = ("tools", "system", "messages")
# Wordings `errors.toml` does not separate from a plain 400 yet; `main` reads them as these reasons
# (agent/error_classifier.py:653,1099-1112,1557-1569).
REFINED: tuple[tuple[Reason, Callable[[str], bool]], ...] = (
    (Reason.reasoning_mandatory, lambda m: "reasoning is mandatory" in m or "cannot be disabled" in m),
    (Reason.oauth_long_context_beta_forbidden, lambda m: "long context beta" in m and "not yet available" in m),
    (Reason.llama_cpp_grammar_pattern, lambda m: "no user query found" not in m and (
        "error parsing grammar" in m or "json-schema-to-grammar" in m
        or ("unable to generate parser" in m and "template" in m)
        or ("invalid json schema" in m and "regex lookaround" in m))),
    (Reason.invalid_encrypted_content, lambda m: "could not decrypt the provided encrypted_content" in m
        or "encrypted content could not be decrypted" in m or "conflicting authenticated continuation" in m
        or ("encrypted content for item" in m and "could not be verified" in m)),
    (Reason.image_corrupt, lambda m: "does not represent a valid image" in m or "failed to decode image" in m),
    (Reason.thinking_signature, lambda m: ("thinking" in m and any(
        w in m for w in ("signature", "cannot be modified", "must remain as they were")))
        or ("redacted_thinking" in m and "invalid" in m)),
)
REASONING_FIELDS = re.compile(r"reasoning_effort|thinking_config|thinking_budget|enable_thinking|reasoning|thinking")
CANNOT_DISABLE = ("cannot be disabled", "can't be disabled", "must be enabled", "is mandatory", "is required")


@dataclass(frozen=True, slots=True)
class Repaired:
    """What the retry sends, and why (for the log)."""

    route: Route
    request: ChatRequest
    note: str
    pictures: PictureLimit | None = None
    """The largest picture the route takes, when the refusal said its pictures were too large: the conversation
    sends its pictures within it from now on (`Reshaped.pictures`)."""


def repair(route: Route, request: ChatRequest, classified: Classified, *, fit: Fitter | None = None
           ) -> Repaired | None:
    """The route and request `main` retries with after *classified* on *route*'s wire, else None. *fit* brings
    pictures within a size limit (`image_too_large`; None: nothing resizes them, and that refusal stands)."""
    message = classified.message.lower()
    reason = classified.reason
    if reason in (Reason.format_error, Reason.unknown, Reason.payload_too_large):
        reason = next((refined for refined, matches in REFINED if matches(message)), reason)
    if reason is Reason.image_too_large:
        repaired = _too_large(route, request, message, fit) if fit is not None else None
    else:
        fix = FIXES.get(reason)
        repaired = fix(route, request, message) if fix is not None else None
    if repaired is None or _same_on_the_wire((route, request), (repaired.route, repaired.request)):
        return None  # resending what was refused cannot help
    return repaired


def _same_on_the_wire(sent: tuple[Route, ChatRequest], resend: tuple[Route, ChatRequest]) -> bool:
    from hermes.model.wire import build_request

    first, second = build_request(*sent), build_request(*resend)
    return (first.url, first.headers, first.body) == (second.url, second.headers, second.body)


# Refusals of a field -----------------------------------------------------------------------------


def _format(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """A plain 400: `main` repairs it only where the wording names what to leave out."""
    if "stream_options" in message and route.stream_usage and route.api_mode is ApiMode.CHAT and any(
            word in message for word in ("extra", "not supported", "unrecognized", "unexpected", "unknown")):
        return Repaired(route.without_stream_usage(), request, "the endpoint refuses stream_options")
    if "cachepoint" in message and ("not permitted" in message or "extraneous" in message):
        return _cache_point(route, request, message)
    if _sends_structured_output(route, request) and _names_structured_output(message):
        return Repaired(route, dataclasses.replace(request, response_format=None), "response_format refused")
    if route.purpose is not Purpose.AUXILIARY:
        return None  # main's conversation falls back instead (agent/turn_api_error.py:344-406)
    unsupported = any(w in message for w in ("unsupported", "unknown parameter", "not supported", "unrecognized"))
    if request.temperature is not None and "temperature" in message and unsupported:
        return Repaired(route, dataclasses.replace(request, temperature=None), "temperature refused")
    if request.max_tokens is not None and ("max_tokens" in message or "unsupported_parameter" in message):
        return Repaired(route, dataclasses.replace(request, max_tokens=None), "the output cap refused")
    return None


def _sends_structured_output(route: Route, request: ChatRequest) -> bool:
    """Whether this wire put the request's `response_format` on the request (Responses and Bedrock drop it)."""
    if route.api_mode is ApiMode.CHAT:
        from hermes.model.wire.chat import structured_output

        return structured_output(route, request) is not None
    if route.api_mode is ApiMode.ANTHROPIC:
        from hermes.model.wire.anthropic import output_schema

        return output_schema(request.response_format) is not None
    return False


def _names_structured_output(message: str) -> bool:
    if any(w in message for w in ("guided_grammar", "xgrammar", "compile_grammar_error", "response mime type",
                                  "response_schema", "response_json_schema")):
        return True
    named = "response_format" in message or "output_config" in message
    return named and any(w in message for w in ("unavailable", "json_schema", "extra inputs are not permitted",
                                                "unsupported", "unknown parameter", "unrecognized"))


def _cache_point(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """Bedrock names the refused section by JSON pointer (`#/toolConfig/tools/18`, `#/system/1`);
    that section goes unmarked for this route from now on."""
    if route.api_mode is not ApiMode.BEDROCK:
        return None
    from hermes.model.wire.bedrock import cache_placements

    path = (match.group(1).lower() if (match := re.search(r"#/([a-z0-9_./\[\]-]*)", message)) else "")
    refused = "tools" if ("toolconfig" in path or "tools" in path) else next(
        (place for place in ("system", "messages") if place in path), "tools")
    placements = cache_placements(route)
    if refused not in placements:
        return None
    kept = ",".join(p for p in placements if p != refused) or "none"
    quirks = dataclasses.replace(route.quirks, cache_markers=kept)
    return Repaired(dataclasses.replace(route, quirks=quirks), request, f"Bedrock refused the {refused} cache point")


def _beta(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """A subscription without the 1M-context beta: the header goes without it."""
    from hermes.model.wire.anthropic import CONTEXT_1M_BETA, headers, oauth

    if route.api_mode is not ApiMode.ANTHROPIC or not oauth(route):
        return None
    sent = dict((name.lower(), value) for name, value in headers(route)).get("anthropic-beta", "")
    if CONTEXT_1M_BETA not in sent.split(","):
        return None  # main rebuilds its client with the same header: the same request again
    kept = ",".join(b for b in sent.split(",") if b != CONTEXT_1M_BETA)
    others = tuple((n, v) for n, v in route.headers if n.lower() != "anthropic-beta")
    return Repaired(dataclasses.replace(route, headers=(*others, ("anthropic-beta", kept))), request,
                    "the subscription has no long-context beta")


def _reasoning(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """The route refused the reasoning setting sent: an enabled level goes to a level the error lists,
    else none is sent; a refused off switch becomes low effort where reasoning cannot be turned off,
    else the route's default (agent/turn_recovery.py:618-636, agent/chat_completion_helpers.py:1296-1324)."""
    sent = route.reasoning
    if sent is None:
        return None
    if sent.enabled:
        listed = tuple(level for level in rules.LADDER if re.search(rf"\b{level}\b", _after_choices(message)))
        level = rules.clamp(sent.effort, listed) if listed and sent.effort else None
        if level and level != sent.effort:
            return Repaired(dataclasses.replace(route, reasoning=rules.Reasoning(True, level)), request,
                            f"reasoning effort {sent.effort} refused; {level} is accepted")
        return Repaired(dataclasses.replace(route, reasoning=None), request, "reasoning settings refused")
    if any(phrase in message for phrase in CANNOT_DISABLE) and REASONING_FIELDS.search(message):
        return Repaired(dataclasses.replace(route, reasoning=rules.Reasoning(True, "low")), request,
                        "reasoning cannot be turned off here")
    return Repaired(dataclasses.replace(route, reasoning=None), request, "the off switch for reasoning refused")


def _after_choices(message: str) -> str:
    for marker in ("must be one of", "supported values", "expected one of", "allowed values", "one of"):
        if marker in message:
            return message.split(marker, 1)[1]
    return ""


# Message reshapes --------------------------------------------------------------------------------


def _image_corrupt(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """Every image part goes; a tool turn left empty says so, any other emptied message goes."""
    changed = False
    out: list[Mapping[str, Any]] = []
    for item in request.messages:
        content = item.get("content")
        if not isinstance(content, list) or not any(_is_image(p) for p in content):
            out.append(item)
            continue
        changed = True
        kept = [p for p in content if not _is_image(p)]
        if kept:
            out.append({**item, "content": kept})
        elif item.get("role") == "tool" or item.get("tool_calls"):
            out.append({**item, "content": IMAGE_REMOVED})
    if not changed:
        return None
    return Repaired(route, dataclasses.replace(request, messages=tuple(out)), "the server refused an image")


def _tool_images(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """Tool results that carry images go as their text alone."""
    changed = False
    out: list[Mapping[str, Any]] = []
    for item in request.messages:
        content = item.get("content")
        if item.get("role") == "tool" and isinstance(content, list) and any(_is_image(p) for p in content):
            texts = [str(p.get("text") or "") if isinstance(p, Mapping) else p for p in content
                     if isinstance(p, str) or (isinstance(p, Mapping) and p.get("type") == "text")]
            item = {**item, "content": "\n\n".join(t for t in texts if t) or TOOL_IMAGE_REMOVED}
            changed = True
        out.append(item)
    if not changed:
        return None
    return Repaired(route, dataclasses.replace(request, messages=tuple(out)), "tool results must be text here")


def _too_large(route: Route, request: ChatRequest, message: str, fit: Fitter) -> Repaired | None:
    """The data-URL pictures re-encoded to 4 MB, or to the side the refusal names (main's image-shrink retry,
    agent/turn_recovery.py:691-701). Nothing to resend when no picture was over it, or one could not be brought
    within it: the refusal stands and the fallback chain is next (main #112473)."""
    limit = PictureLimit.of(message)
    messages, whole = fit(request.messages, limit)
    if not whole or messages == tuple(request.messages):
        return None
    return Repaired(route, dataclasses.replace(request, messages=messages),
                    "Image(s) exceeded provider size limit — shrank and retrying", pictures=limit)


def _is_image(part: Any) -> bool:
    return isinstance(part, Mapping) and part.get("type") in IMAGE_PARTS


def _encrypted(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """Responses only: replayed encrypted reasoning the endpoint cannot open goes, every item of it."""
    if route.api_mode is not ApiMode.RESPONSES:
        return None
    out, changed = _without_reasoning(request.messages, lambda d: d.get("type") in ("reasoning", "compaction"),
                                      ("codex_reasoning_items",))
    if not changed:
        return None
    return Repaired(route, dataclasses.replace(request, messages=out), "encrypted reasoning refused")


def _signatures(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """Signed thinking the endpoint will not verify. Messages: the signed and redacted blocks and their
    readable mirror go; Bedrock Converse: the redacted blocks; elsewhere every reasoning detail."""
    if route.api_mode is ApiMode.ANTHROPIC:
        signed = lambda d: d.get("type") in ("thinking", "redacted_thinking")  # noqa: E731
        out, changed = _without_reasoning(request.messages, signed, ("reasoning", "reasoning_content"))
    elif route.api_mode is ApiMode.BEDROCK:
        out, changed = _without_reasoning(request.messages, lambda d: d.get("type") == "redacted_thinking", ())
    else:
        out, changed = _without_reasoning(request.messages, lambda d: True, ())
    if not changed:
        return None
    return Repaired(route, dataclasses.replace(request, messages=out), "replayed thinking refused")


def _without_reasoning(messages: Sequence[Mapping[str, Any]], drop: Callable[[Mapping[str, Any]], bool],
                       keys: tuple[str, ...]) -> tuple[tuple[Mapping[str, Any], ...], bool]:
    """Assistant rows minus the `reasoning_details` entries *drop* picks; *keys* go from any row that
    lost one (or that carries them, for item lists)."""
    out: list[Mapping[str, Any]] = []
    changed = False
    for item in messages:
        details = item.get("reasoning_details")
        if item.get("role") != "assistant":
            out.append(item)
            continue
        listed = isinstance(details, list)
        kept = [d for d in details if not (isinstance(d, Mapping) and drop(d))] if listed else []
        lost = listed and len(kept) != len(details)
        gone = [k for k in keys if k in item and (lost or k == "codex_reasoning_items")]
        if lost or gone:
            changed = True
            item = {k: v for k, v in item.items() if k not in gone}
            if lost:
                item = {**item, "reasoning_details": kept} if kept else {
                    k: v for k, v in item.items() if k != "reasoning_details"}
        out.append(item)
    return tuple(out), changed


def _grammar(route: Route, request: ChatRequest, message: str) -> Repaired | None:
    """llama.cpp cannot compile `pattern` / `format` into a grammar: they leave every tool schema."""
    tools = tuple(_plain_schema(tool) for tool in request.tools)
    if tools == request.tools:
        return None
    return Repaired(route, dataclasses.replace(request, tools=tools), "the server cannot compile schema patterns")


def _plain_schema(node: Any) -> Any:
    if isinstance(node, list):
        return [_plain_schema(item) for item in node]
    if not isinstance(node, Mapping):
        return node
    schema = bool(node.keys() & {"type", "anyOf", "oneOf", "allOf"})
    return {key: _plain_schema(value) for key, value in node.items()
            if not (schema and key in ("pattern", "format"))}


FIXES: Mapping[Reason, Callable[[Route, ChatRequest, str], Repaired | None]] = {
    Reason.format_error: _format,
    Reason.image_corrupt: _image_corrupt,
    Reason.multimodal_tool_content_unsupported: _tool_images,
    Reason.invalid_encrypted_content: _encrypted,
    Reason.reasoning_mandatory: _reasoning,
    Reason.thinking_signature: _signatures,
    Reason.oauth_long_context_beta_forbidden: _beta,
    Reason.llama_cpp_grammar_pattern: _grammar,
}
