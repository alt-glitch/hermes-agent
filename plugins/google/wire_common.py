"""What the Interactions wire shares with main's native Gemini client (`native_adapter.py` of main's Google
plugin): the error type and its words, the OpenAI-shaped chunk builders, the tool-call helpers and the
server-sent-event reader. Only the pieces the Google AI Ultra transport uses are carried."""

from __future__ import annotations

import json
import logging
import time
import uuid
from types import SimpleNamespace
from typing import Any, Iterator, Optional

import httpx
from httpx_sse import EventSource

from .from_core import parse_retry_after_seconds
from .schema import prepare_gemini_tool_parameters, sanitize_gemini_tool_parameters

logger = logging.getLogger(__name__)

GEMINI_DEFAULT_MAX_OUTPUT_TOKENS = 65535
"""main's `agent.gemini_model_family.GEMINI_DEFAULT_MAX_OUTPUT_TOKENS`."""

_THINKING_KEYS = (
    ("thinkingBudget", "thinking_budget", (int, float), int),
    ("includeThoughts", "include_thoughts", bool, lambda v: v),
    ("thinkingLevel", "thinking_level", str, lambda v: v.strip().lower()),
)


def is_vertex_express_base_url(base_url: str) -> bool:
    """main's `agent.gemini_urls.is_vertex_express_base_url` (the wrong-surface key guidance asks it)."""
    normalized = str(base_url or "").strip().lower()
    return "aiplatform.googleapis.com" in normalized and "/endpoints/" not in normalized


def _normalize_thinking_config(config: Any) -> Optional[dict[str, Any]]:
    """Normalize a camelCase or snake_case Gemini thinking config dict to native camelCase (main's
    `agent.gemini_model_family.normalize_gemini_thinking_config`)."""
    if not isinstance(config, dict):
        return None
    values = {key: config.get(key, config.get(alias)) for key, alias, _, _ in _THINKING_KEYS}
    normalized = {
        key: norm(values[key])
        for key, _, types, norm in _THINKING_KEYS
        if isinstance(values[key], types) and (values[key].strip() if isinstance(values[key], str) else True)
    }
    return normalized or None


def _thinking_requests_output_headroom(thinking_config: Any) -> bool:
    """True when Gemini will spend output tokens on thinking (main's
    `agent.gemini_model_family.thinking_requests_output_headroom`, #91927)."""
    normalized = _normalize_thinking_config(thinking_config) or {}
    if normalized.get("includeThoughts") is False:
        return False
    budget = normalized.get("thinkingBudget")
    has_level = "thinkingLevel" in normalized
    return bool(normalized) and not (isinstance(budget, int) and budget <= 0 and not has_level)


def _effective_gemini_max_output_tokens(max_tokens: Optional[int], thinking_config: Any) -> int:
    """Native ``maxOutputTokens`` (main's `agent.gemini_model_family.effective_gemini_max_output_tokens`)."""
    try:
        requested = int(max_tokens or 0)
    except (TypeError, ValueError):
        requested = 0
    if requested <= 0 or _thinking_requests_output_headroom(thinking_config):
        return max(requested, GEMINI_DEFAULT_MAX_OUTPUT_TOKENS)
    return requested


_FREE_TIER_GUIDANCE = (
    "\n\nYour Google API key is on the free tier (a few hundred requests/day for Gemini Flash models). "
    "Hermes typically makes 3-10 API calls per user turn, so the free tier is exhausted in a handful of "
    "messages and cannot sustain an agent session. Enable billing on your Google Cloud project and "
    "regenerate the key in a billing-enabled project: https://aistudio.google.com/apikey"
)


_STANDARD_KEY_GUIDANCE = (
    "\n\nGoogle Gemini rejected this API key's type — you do NOT need OAuth. Google began rejecting legacy "
    "'Standard' Google Cloud keys for the Gemini API on June 19, 2026, and all Standard keys stop working in "
    "September 2026. Open https://aistudio.google.com/api-keys, check the key's type and status, and create a "
    "replacement Gemini API key (or, as a temporary bridge, restrict the Standard key to "
    "generativelanguage.googleapis.com). Then update GEMINI_API_KEY / GOOGLE_API_KEY in ~/.hermes/.env, "
    "delete any leftover Windows/system copy of those variables, and restart. A stale shell key can hide "
    "the .env value. Details: https://ai.google.dev/gemini-api/docs/api-key"
)


# Google issues ``AQ.…`` keys for both AI Studio and Vertex express mode; each surface only accepts
# its own keys, so a 403 usually means the key/host pairing is crossed rather than a bad key (#115306).
_EXPRESS_KEY_ON_STUDIO_GUIDANCE = (
    "\n\nGoogle issues 'AQ.' keys for both Google AI Studio and Vertex AI express mode, and each surface "
    "only accepts its own keys: a Vertex express key always gets 403 PERMISSION_DENIED on "
    "generativelanguage.googleapis.com. If this key came from Google Cloud / Vertex (express mode), point "
    "the provider at the express surface, e.g. set base_url / GEMINI_BASE_URL to "
    "https://aiplatform.googleapis.com/v1beta1."
)


_STUDIO_KEY_ON_EXPRESS_GUIDANCE = (
    "\n\nIf this 'AQ.' key came from Google AI Studio (https://aistudio.google.com/apikey), it only works "
    "on the default generativelanguage.googleapis.com host — remove the explicit aiplatform base_url so "
    "the default surface is used."
)


# Cross-provider tool_calls (e.g. fallback from xAI/Anthropic) carry no Gemini thoughtSignature;
# without this sentinel Gemini 3 thinking models reject replayed history with 400 INVALID_ARGUMENT.
_SKIP_SIGNATURE = "skip_thought_signature_validator"


_HTTP_ERROR_CODES = {401: "gemini_unauthorized", 429: "gemini_rate_limited", 404: "gemini_model_not_found"}


def _response_text(response: Any) -> str:
    try:
        return response.text or ""
    except Exception:
        return ""


def is_free_tier_quota_error(error_message: str) -> bool:
    """True when a Gemini 429 message indicates free-tier exhaustion."""
    return bool(error_message) and "free_tier" in error_message.lower()


def wrong_gemini_surface_guidance(base_url: str, api_key: str, err_status: str) -> str:
    """Guidance text for the 403 PERMISSION_DENIED key/host mismatches Google's AQ. rollout created.

    Google issues ``AQ.…`` keys for both AI Studio and Vertex express mode, so neither the key prefix
    nor the host alone proves the pairing; on a PERMISSION_DENIED, point the user at the surface their
    key likely belongs to: an AQ. key rejected by the Studio host may be an express key (the explicit
    aiplatform base_url is that key's only route there), and any key rejected by an explicitly
    configured aiplatform base may be an AI Studio key (#115306). Empty string when the shape matches
    neither."""
    if (err_status or "").strip().upper() != "PERMISSION_DENIED":
        return ""
    normalized = str(base_url or "").strip().lower()
    if is_vertex_express_base_url(normalized):
        return _STUDIO_KEY_ON_EXPRESS_GUIDANCE
    if "generativelanguage.googleapis.com" in normalized and str(api_key or "").strip().upper().startswith("AQ."):
        return _EXPRESS_KEY_ON_STUDIO_GUIDANCE
    return ""


def is_standard_key_auth_error(
    status: int, error_message: str, reason: str = "", *, api_key: str = "",
) -> bool:
    """True when Google rejected a legacy "Standard" (AIza) Cloud key.

    Original shape (June 2026): 401 + ``ACCESS_TOKEN_TYPE_UNSUPPORTED`` / "expected OAuth 2
    access token". After the September 2026 cutoff the same leftover AIza key often comes
    back as 400 ``API_KEY_INVALID`` ("API key not valid") — attach migration guidance on
    that 400 only when the presented key is still AIza-shaped, so a mistyped Auth (``AQ.``)
    key keeps the raw invalid-key message.
    """
    msg = (error_message or "").lower()
    if status == 401 and (reason == "ACCESS_TOKEN_TYPE_UNSUPPORTED" or "expected oauth 2 access token" in msg):
        return True
    if (
        status == 400
        and (api_key or "").startswith("AIza")
        and (reason == "API_KEY_INVALID" or "api key not valid" in msg)
    ):
        return True
    return False


class GeminiAPIError(Exception):
    """Error shape compatible with Hermes retry/error classification."""

    def __init__(self, message: str, *, code: str = "gemini_api_error", status_code: Optional[int] = None,
                 response: Optional[httpx.Response] = None, retry_after: Optional[float] = None, details: Optional[dict[str, Any]] = None):
        super().__init__(message)
        self.code, self.status_code, self.response = code, status_code, response
        self.retry_after, self.details = retry_after, details or {}


# ── OpenAI → Gemini request translation ──────────────────────────────────────
def _text_of(item: Any) -> Optional[str]:
    """Text of an OpenAI content item (plain str or ``{"type": "text"}`` dict), else None."""
    if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
        return item["text"]
    return item if isinstance(item, str) else None


def _coerce_content_to_text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(t for t in map(_text_of, content) if t is not None)
    return "" if content is None else str(content)


def _tool_call_extra_signature(tool_call: dict[str, Any]) -> Optional[str]:
    """Replayed Gemini thoughtSignature from ``extra_content`` (``google.thought_signature`` or flat)."""
    extra = tool_call.get("extra_content") or {}
    sig = (extra.get("google") or extra.get("thought_signature")) if isinstance(extra, dict) else None
    if isinstance(sig, dict):
        sig = sig.get("thought_signature") or sig.get("thoughtSignature")
    return sig if isinstance(sig, str) and sig else None


def _tool_call_id(tool_call: dict[str, Any]) -> str:
    return str(tool_call.get("id") or tool_call.get("call_id") or "")


def _looks_like_json_schema(node: Any) -> bool:
    """True if a parsed value contains a JSON-Schema ``$ref`` pointer (``#/...``): Gemini 3 resolves
    ``$ref``/``$defs`` inside functionResponse.response and rejects unknown pointers with HTTP 400, so a
    tool result that is itself a JSON Schema (e.g. ``tool_describe`` output) is forwarded as opaque text.
    False positives only lose the structured shape, never the content."""
    if isinstance(node, dict):
        return any((k == "$ref" and isinstance(v, str) and v.startswith("#/")) or _looks_like_json_schema(v) for k, v in node.items())
    return isinstance(node, list) and any(_looks_like_json_schema(item) for item in node)


def _function_declaration(tool: Any, *, json_schema: bool = False) -> Optional[dict[str, Any]]:
    fn = (tool.get("function") or {}) if isinstance(tool, dict) else None
    if not isinstance(fn, dict) or not (isinstance(fn.get("name"), str) and fn["name"]):
        return None
    decl: dict[str, Any] = {"name": fn["name"]}
    if isinstance(fn.get("description"), str) and fn["description"]:
        decl["description"] = fn["description"]
    if isinstance(fn.get("parameters"), dict):
        # Full JSON Schema where the API version has the field (unions, bare arrays,
        # $ref survive); the lossy OpenAPI subset elsewhere. Mutually exclusive on the wire.
        if json_schema:
            decl["parametersJsonSchema"] = prepare_gemini_tool_parameters(fn["parameters"])
        else:
            decl["parameters"] = sanitize_gemini_tool_parameters(fn["parameters"])
    return decl


# ── Gemini → OpenAI response translation ─────────────────────────────────────
def _tool_call_extra_from_part(part: dict[str, Any]) -> Optional[dict[str, Any]]:
    sig = part.get("thoughtSignature")
    return {"google": {"thought_signature": sig}} if isinstance(sig, str) and sig else None


def _provider_call_id(fc: dict[str, Any]) -> Optional[str]:
    fc_id = fc.get("id")
    return fc_id if isinstance(fc_id, str) and fc_id else None


def _new_call_id(fc: dict[str, Any]) -> str:
    """Echo the functionCall/delta ``id`` when present, else mint an OpenAI-style one."""
    return _provider_call_id(fc) or f"call_{uuid.uuid4().hex[:12]}"


def _envelope(model: str, object_: str, choice: SimpleNamespace, usage: Any, cls: type = SimpleNamespace) -> Any:
    """OpenAI chat.completion / chat.completion.chunk envelope around one choice."""
    return cls(id=f"chatcmpl-{uuid.uuid4().hex[:12]}", object=object_, created=int(time.time()), model=model,
               choices=[choice], usage=usage)


def _tool_call_ns(name: str, arguments: str, index: int, call_id: str, extra_content: Any) -> SimpleNamespace:
    """OpenAI-shaped tool call; ``extra_content`` attached only when it is a dict."""
    extra = {"extra_content": extra_content} if isinstance(extra_content, dict) else {}
    return SimpleNamespace(id=call_id, type="function", index=index, function=SimpleNamespace(name=name, arguments=arguments), **extra)


class _GeminiStreamChunk(SimpleNamespace): ...


def _make_stream_chunk(
    *, model: str, content: str = "", tool_call_delta: Optional[dict[str, Any]] = None, finish_reason: Optional[str] = None, reasoning: str = "",
    text_signature: Optional[str] = None,
) -> _GeminiStreamChunk:
    d = tool_call_delta
    tool_calls = None if d is None else [
        _tool_call_ns(d.get("name") or "", d.get("arguments") or "", d.get("index", 0), _new_call_id(d), d.get("extra_content"))
    ]
    delta = SimpleNamespace(role="assistant", content=content or None, tool_calls=tool_calls, reasoning=reasoning or None,
                            reasoning_content=reasoning or None,
                            extra_content=_tool_call_extra_from_part({"thoughtSignature": text_signature}))
    choice = SimpleNamespace(index=0, delta=delta, finish_reason=finish_reason)
    return _envelope(model, "chat.completion.chunk", choice, None, cls=_GeminiStreamChunk)


def _iter_sse_events(response: httpx.Response) -> Iterator[dict[str, Any]]:
    """The JSON object of each server-sent event on *response*, until `[DONE]` (main's hand-split reader, on
    httpx-sse here: a final event without its newline still counts, as main's pi#8997 fix made it)."""
    for event in EventSource(response).iter_sse():
        if event.data == "[DONE]":
            return
        try:
            payload = json.loads(event.data)
        except json.JSONDecodeError:
            logger.debug("Non-JSON Gemini SSE event: %s", event.data[:200])
            continue
        if isinstance(payload, dict):
            yield payload


def _error_info(err_obj: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """``(reason, metadata)`` from the first google.rpc.ErrorInfo detail (later ones fill gaps until reason is set)."""
    reason, metadata = "", {}
    details = err_obj.get("details")
    for detail in details if isinstance(details, list) else []:
        if isinstance(detail, dict) and not reason and str(detail.get("@type") or "").endswith("/google.rpc.ErrorInfo"):
            reason = detail["reason"] if isinstance(detail.get("reason"), str) else reason
            metadata = detail["metadata"] if isinstance(detail.get("metadata"), dict) else metadata
    return reason, metadata


def _error_object(body_text: str) -> dict[str, Any]:
    """The ``error`` object of a Google JSON error body, or ``{}``."""
    try:
        parsed = json.loads(body_text) if body_text else None
    except (ValueError, TypeError):
        return {}
    err_obj = parsed.get("error") if isinstance(parsed, dict) else None
    return err_obj if isinstance(err_obj, dict) else {}


def gemini_http_error(
    response: httpx.Response, *, body_text: Optional[str] = None, api_key: str = "", base_url: str = "",
    key_guidance: bool = True,
) -> GeminiAPIError:
    """``key_guidance=False`` for OAuth-bearer callers: the API-key fixes (free tier, Standard key, wrong
    key surface) are wrong advice when the credential is a user's OAuth access token."""
    status = response.status_code
    body_text = (_response_text(response) if body_text is None else body_text) or ""
    err_obj = _error_object(body_text)
    err_status, err_message = (str(err_obj.get(k) or "").strip() for k in ("status", "message"))
    reason, metadata = _error_info(err_obj)
    retry_after = parse_retry_after_seconds(response.headers)
    message = (
        f"Gemini HTTP {status} ({err_status or 'error'}): {err_message}" if err_message
        else f"Gemini returned HTTP {status}: {body_text[:500]}"
    )
    # Users who bypassed the setup wizard (raw GOOGLE_API_KEY in .env) still need to learn the free
    # tier cannot sustain an agent session; a legacy "Standard" key gets the real fix (Google's raw
    # 401 asks for OAuth; after Sept 2026 the same AIza key is often a 400 API_KEY_INVALID).
    if key_guidance and status == 429 and is_free_tier_quota_error(err_message or body_text):
        message += _FREE_TIER_GUIDANCE
    if key_guidance and is_standard_key_auth_error(status, err_message or body_text, reason, api_key=api_key):
        message += _STANDARD_KEY_GUIDANCE
    if key_guidance and status == 403:
        message += wrong_gemini_surface_guidance(base_url, api_key, err_status)
    return GeminiAPIError(
        message, code=_HTTP_ERROR_CODES.get(status, f"gemini_http_{status}"), status_code=status, response=response,
        retry_after=retry_after, details={"status": err_status, "reason": reason, "metadata": metadata, "message": err_message},
    )
