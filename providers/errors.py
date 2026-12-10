"""Provider API errors: parse an exception once into ``ErrorFacts``, classify it with one rule table.

``classify()`` turns whatever a provider SDK raised into a frozen ``Classified`` verdict: a ``Reason``
plus recovery hints. Order: plugin hooks, then the provider profile's own hook, then ``RULES`` (first
match wins). A rule reads only ``ErrorFacts``; a guard that two paths share is one predicate, never a
copy, so a fix to one path cannot miss its sibling.

``REASON_ACTIONS`` maps each reason to its first recovery step, for the main loop and the auxiliary
ladder alike; the auxiliary ladder's decisions are at the end of this module.

Imports stay cheap (provider discovery imports every ``providers/*.py``): no config, no I/O, no SDK.
Lookups owned by higher layers (Nous welcome tier, model catalogue, reasoning-model table, plugin
hooks) are imported inside the predicate that needs them, so they run only when that rule is reached.
"""

from __future__ import annotations

import enum
import itertools
import json
import logging
import re
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

logger = logging.getLogger(__name__)

# The OpenAI SDK rejected a provider's SSE ``data:`` field before any chunk arrived (not a JSON parse
# error of a completion), and the same with an empty frame (a legal keepalive a degraded gateway sends
# for every streaming request: the caller switches to non-streaming instead of re-streaming).
PROVIDER_STREAM_NON_JSON_ERROR_CODE = "provider_stream_non_json_data"
PROVIDER_STREAM_EMPTY_FRAME_ERROR_CODE = "provider_stream_empty_frame"


class Reason(enum.Enum):
    """Why an API call failed; decides the recovery."""
    auth = "auth"                                  # 401/403, refresh or rotate
    auth_permanent = "auth_permanent"              # auth failed after refresh
    billing = "billing"                            # credits or quota spent
    rate_limit = "rate_limit"                      # throttled: back off, then rotate
    upstream_rate_limit = "upstream_rate_limit"    # an aggregator's upstream throttled; the key is fine
    upstream_blocked = "upstream_blocked"          # a WAF/CDN in front of the provider answered
    region_blocked = "region_blocked"              # refused by region policy; the key was accepted
    overloaded = "overloaded"                      # 503/529, server busy
    server_error = "server_error"                  # 500/502
    timeout = "timeout"                            # connect/read failure: rebuild the client and retry
    ssl_cert_verification = "ssl_cert_verification"  # deterministic TLS chain failure
    context_overflow = "context_overflow"          # context too large: compress
    payload_too_large = "payload_too_large"        # 413 or a byte cap: compress
    image_too_large = "image_too_large"            # one image over the per-image limit: shrink
    image_corrupt = "image_corrupt"                # undecodable image: strip (shrinking cannot help)
    model_not_found = "model_not_found"
    provider_policy_blocked = "provider_policy_blocked"  # account data/privacy policy excluded the endpoint
    data_policy_denied = "data_policy_denied"      # context needs a no-training model and none serves it
    content_policy_blocked = "content_policy_blocked"  # safety filter refused this prompt
    guardrail_blocked = "guardrail_blocked"        # aggregator prompt-injection guardrail (account setting)
    model_entitlement = "model_entitlement"        # this account cannot use the model: rotate, else fall back
    incomplete_response = "incomplete_response"    # an answer with no usable message
    format_error = "format_error"                  # the request is malformed; identical on every retry
    role_alternation = "role_alternation"          # strict template rejected adjacent same-role messages
    invalid_encrypted_content = "invalid_encrypted_content"  # Responses replay blob rejected
    multimodal_tool_content_unsupported = "multimodal_tool_content_unsupported"  # list content in tool messages
    reasoning_mandatory = "reasoning_mandatory"    # the route refuses a reasoning disable
    reasoning_configuration = "reasoning_configuration"  # the workspace refuses the effort
    thinking_signature = "thinking_signature"      # Anthropic thinking block cannot be verified
    long_context_tier = "long_context_tier"        # Anthropic long-context usage tier gate
    oauth_long_context_beta_forbidden = "oauth_long_context_beta_forbidden"  # retry without the 1M beta
    llama_cpp_grammar_pattern = "llama_cpp_grammar_pattern"  # strip regex pattern/format from tool schemas
    unknown = "unknown"                            # unclassifiable: retry with backoff


class Action(enum.Enum):
    """The first recovery step for a reason. The hint flags on ``Classified`` say which later rungs
    (credential rotation, provider fallback) stay open for that particular error."""
    RETRY = "retry"
    ROTATE = "rotate"
    COMPRESS = "compress"
    REPAIR = "repair"
    FALLBACK = "fallback"
    ABORT = "abort"


R = Reason
REASON_ACTIONS: Mapping[Reason, Action] = {
    **dict.fromkeys((R.timeout, R.overloaded, R.server_error, R.rate_limit, R.unknown), Action.RETRY),
    **dict.fromkeys((R.auth, R.billing, R.model_entitlement), Action.ROTATE),
    **dict.fromkeys((R.context_overflow, R.payload_too_large, R.long_context_tier), Action.COMPRESS),
    # The request's own shape failed: strip, shrink, merge or drop a field, then resend.
    **dict.fromkeys((R.format_error, R.role_alternation, R.image_too_large, R.image_corrupt,
                     R.multimodal_tool_content_unsupported, R.invalid_encrypted_content, R.reasoning_mandatory,
                     R.thinking_signature, R.oauth_long_context_beta_forbidden, R.llama_cpp_grammar_pattern),
                    Action.REPAIR),
    **dict.fromkeys((R.upstream_rate_limit, R.upstream_blocked, R.region_blocked, R.model_not_found,
                     R.provider_policy_blocked, R.content_policy_blocked, R.guardrail_blocked,
                     R.ssl_cert_verification, R.incomplete_response, R.auth_permanent), Action.FALLBACK),
    **dict.fromkeys((R.data_policy_denied, R.reasoning_configuration), Action.ABORT),
}

# Transport verdicts: the provider is expected back.
TRANSIENT_REASONS = frozenset({R.timeout, R.overloaded, R.server_error})
# A refusal of the request's content or data: no resend, strip or quota reading changes it.
POLICY_REFUSAL_REASONS = frozenset({R.data_policy_denied, R.content_policy_blocked, R.guardrail_blocked})
CONTEXT_PRESSURE_REASONS = frozenset(r for r, a in REASON_ACTIONS.items() if a is Action.COMPRESS)
CONTEXT_PRESSURE_REASON_VALUES = frozenset(r.value for r in CONTEXT_PRESSURE_REASONS)
# Kept retrying (with backoff) even when the verdict also allows fallback: the cascade comes after.
RETRYABLE_CLIENT_REASONS = CONTEXT_PRESSURE_REASONS | {R.rate_limit, R.upstream_rate_limit, R.overloaded,
                                                       R.thinking_signature}


@dataclass(frozen=True, slots=True)
class Hints:
    retryable: bool = True
    compress: bool = False
    rotate: bool = False
    fallback: bool = False


_STOP_FALLBACK = Hints(retryable=False, fallback=True)
_STOP_ROTATE = Hints(retryable=False, rotate=True, fallback=True)
_STOP = Hints(retryable=False)
_COMPRESS = Hints(compress=True)
# Hints a reason carries unless its rule says otherwise; an unlisted reason retries with no other rung.
REASON_HINTS: Mapping[Reason, Hints] = {
    R.billing: _STOP_ROTATE, R.auth: _STOP_ROTATE, R.model_entitlement: _STOP_ROTATE,
    R.rate_limit: Hints(rotate=True, fallback=True), R.upstream_rate_limit: Hints(fallback=True),
    R.context_overflow: _COMPRESS, R.payload_too_large: _COMPRESS, R.long_context_tier: _COMPRESS,
    R.reasoning_configuration: _STOP, R.data_policy_denied: _STOP,
    **dict.fromkeys((R.auth_permanent, R.model_not_found, R.upstream_blocked, R.region_blocked,
                     R.content_policy_blocked, R.guardrail_blocked, R.provider_policy_blocked,
                     R.ssl_cert_verification, R.incomplete_response, R.format_error, R.role_alternation),
                    _STOP_FALLBACK),
}


@dataclass(frozen=True)
class Classified:
    """A classified API error with its recovery hints."""
    reason: Reason
    status_code: int | None = None
    provider: str | None = None
    model: str | None = None
    message: str = ""
    error_context: dict[str, Any] = field(default_factory=dict)
    retryable: bool = True
    should_compress: bool = False
    should_rotate_credential: bool = False
    should_fallback: bool = False

    @property
    def is_auth(self) -> bool:
        return self.reason in (R.auth, R.auth_permanent)

    @property
    def billing_unverified(self) -> bool:
        """A ``billing`` verdict resting on a body that a content filter also sends."""
        return bool(self.error_context.get("billing_unverified"))

    @property
    def action(self) -> Action:
        return REASON_ACTIONS[self.reason]


# ── Wording tables (lowercased substrings) ───────────────────────────────────────────────────────

# The Nous gateway's "the free tier will not serve this": billing for a named account.
_FREE_TIER_REFUSAL = ("model_not_supported_on_free_tier", "not available on the free tier",
                      "isn't available on the free tier")
# "terminal billing limit" is not listed: a substring cannot exclude "non-terminal billing limit".
_BILLING = (
    "insufficient credits", "insufficient_quota", "insufficient balance", "credit balance", "credits exhausted",
    "credits have been exhausted", "requires available credits", "account balance is too low", "no usable credits",
    "top up your credits", "payment required", "billing hard limit", "exceeded your current quota",
    "account is deactivated", "plan does not include", "out of extra usage", "out of funds", "run out of funds",
    "balance_depleted", "insufficient funds", "can only afford", "budget limit exceeded", *_FREE_TIER_REFUSAL,
    "hard billing limit",
)
# A named daily/weekly window: billing unless a reset signal says otherwise.
_LONG_QUOTA_WINDOW = ("tokens per day", "daily limit", "daily quota", "weekly usage limit", "weekly limit",
                      "reached your session usage limit")
_QUOTA_WINDOW = _LONG_QUOTA_WINDOW + ("quota exceeded", "quota_exceeded", "upgrade for higher limits")
_ACCOUNT_WALL = _BILLING + _QUOTA_WINDOW + ("key limit exceeded", "spending limit", "budget limit",
                                            "requires a subscription", "upgrade for access")
_WALL_WORDS = _ACCOUNT_WALL + ("quota", "billing", "free tier", "free-tier")
_RESOURCE_EXHAUSTED = ("resource exhausted", "resource_exhausted", "resource-exhausted", "resourceexhausted")
_403_404_WALL = _ACCOUNT_WALL + _RESOURCE_EXHAUSTED
# Anthropic sends this body for a content-filter rejection too: billing, but unverified.
_UNVERIFIED_BILLING = ("out of extra usage",)
_XAI_SPENDING_LIMIT_CODE = "personal-team-blocked:spending-limit"
# Nous usage window spent and no top-up credits; honoured only on a Nous 402.
_NOUS_USAGE_WINDOW_CODE = "usage_window_and_credits_exhausted"
_BILLING_CODES = frozenset({
    "insufficient_quota", "billing_not_active", "payment_required", "insufficient_credits", "no_usable_credits",
    "balance_depleted", "model_not_supported_on_free_tier", "member_spend_cap_exceeded", "terminal_quota_exhausted",
    _XAI_SPENDING_LIMIT_CODE, "credit_balance_exhausted", "organization_spend_limit_exceeded",
    "organization_usage_limit_exceeded", "project_spend_limit_exceeded", "insufficient_credits_for_paid_model",
})
# Throttle wording that outranks quota/limit words. Bedrock "Throttling error: Too many tokens" also
# reads as overflow, so throttling is matched first wherever both are checked.
_STRONG_RATE_LIMIT = (
    "rate limit", "rate_limit", "too many requests", "throttled", "requests per minute", "tokens per minute",
    "requests per day", "try again in", "please retry after", "rate increased too quickly", "throttlingexception",
    "too many concurrent requests", "servicequotaexceededexception", "throttling",
)
_RATE_LIMIT = _STRONG_RATE_LIMIT + _RESOURCE_EXHAUSTED
# Gemini words its 429 "Resource has been exhausted (e.g. check quota)", the prose of RESOURCE_EXHAUSTED.
_RESOURCE_EXHAUSTED_WORDING = _RESOURCE_EXHAUSTED + ("resource has been exhausted",)
# Busy server, healthy credential: back off on the same key (Z.AI reuses 429 for this). Narrow, so a
# plain "you have been rate-limited" stays a rate limit.
_OVERLOADED = (
    "overloaded", "temporarily overloaded", "service is temporarily overloaded",
    "service may be temporarily overloaded", "server is overloaded", "server overloaded", "server overload",
    "server_overload", "service overloaded", "service is overloaded", "upstream overloaded", "currently overloaded",
    "upstream model provider is temporarily unavailable. please try again in a moment.", "at capacity",
    "over capacity",
)
# Limit wording that is billing OR a periodic quota, and the signals that make it periodic.
_USAGE_LIMIT = ("usage limit", "quota", "limit exceeded", "key limit exceeded")
_USAGE_LIMIT_TRANSIENT = ("try again", "retry", "resets at", "reset in", "resets in", "reset after", "available in",
                          "wait", "requests remaining", "periodic", "window", "per minute", "per second")
# 413 in prose: proxies embed the status or re-wrap it without one.
_PAYLOAD_TOO_LARGE = ("request entity too large", "payload too large", "error code: 413", "request_too_large",
                      "request exceeds the maximum size")
# Request-body byte caps reported as 400. A subject AND an overflow verb are required so field-length
# complaints stay out; a response-scoped subject never matches (shrinking a request cannot fix it).
_BYTE_SIZE_SUBJECT = re.compile(
    r"(?<!response )\b(?:(?:request ?size|(?:request )?(?:body|payload) size)(?: is)? (?:exceed|too large|too big)"
    r"|request body(?: is)? too large|(?:request )?payload(?: is)? too large"
    r"|\b(?:decoded|request) body exceeds \d+ bytes)")
_BYTE_SIZE_OVERFLOW = re.compile(r"exceed|too large|too big")
# A size subject that counts tokens is a token cap and keeps the token rules.
_TOKEN_COUNT = re.compile(r"\btokens?\b")
_REQUEST_WORDS = {"request", "requestsize", "byte", "bytes"}
# Per-image size/dimension/patch-budget rejections, and byte caps only an inline image can reach.
_IMAGE_TOO_LARGE = (
    "image exceeds", "image too large", "image_too_large", "image size exceeds", "image dimensions exceed",
    "dimensions exceed max allowed size", "max allowed size: 8000", "media exceeds", "media too large",
    "patches after processing", "make sure your payload is below", "streamreadconstraints.getmaxstringlength",
)
# Undecodable image bytes; full sentences because fragments also match non-image download failures.
_IMAGE_CORRUPT = ("invalid png image", "invalid jpeg image", "base64 string of provided image cannot be decoded",
                  "downloaded response does not contain a valid jpg, png, webp, or ico image")
# List-type ``content`` refused in tool messages: strip the image parts and retry.
_MULTIMODAL_TOOL_CONTENT = (
    "text is not set", "tool message content must be a string", "tool content must be a string",
    "tool message must be a string", "expected string, got list", "expected string, got array",
    "tool_call.content must be string", "tool.content.str", "input should be a valid string",
    "chatcompletionrequesttoolmessagecontent",
)
# A local server refusing on a prefill memory peak. Its tail says "reduce context length", but
# compression cannot lower a peak, so these come before overflow and before usage-limit wording
# ("memory limit exceeded" contains "limit exceeded"). Every token names memory, never tokens.
_MEMORY_CEILING = ("memory guard", "memory limit exceeded", "memory_guard_tier", "dynamic ceiling", "memory ceiling",
                   "available memory", "out of memory", "insufficient memory", "prefill would require",
                   "predicted peak would", "prefill safety cap", "metal_cap")
_OVERFLOW_CODES = frozenset({"context_length_exceeded", "context_window_exceeded"})
_MEMORY_CEILING_CODES = frozenset({"prefill_memory_exceeded", "prefill_memory_aborted", "omlx_prefill_memory_exceeded"})
# HF TGI wordings; its router reports validation errors as 422.
_TGI_OVERFLOW = ("`inputs` tokens + `max_new_tokens`", "`inputs` must have less than")
# Bare "max_tokens" is load-bearing: the output-cap retry keys off it (empty-response advisories that
# mention it are matched earlier). The overflow codes are listed too: some 5xx relays carry them as text.
_CONTEXT_OVERFLOW = (
    "context length", "context size", "maximum context", "token limit", "too many tokens", "reduce the length",
    "exceeds the limit", "context window", "prompt is too long", "prompt exceeds max length", "max_tokens",
    "maximum number of tokens", "exceeds the max_model_len", "max_model_len", "prompt length", "input is too long",
    "maximum model length", "context length exceeded", "truncating input", "slot context", "n_ctx_slot",
    "超过最大长度", "上下文长度", "tokens in request more than max tokens allowed", "max input token", "input token",
    "exceeds the maximum number of input tokens", "maximum allowed input length", "exceeds maximum input length",
    *_TGI_OVERFLOW, "range of input length should be", "must be less than max_seq_len", *sorted(_OVERFLOW_CODES),
)
# Invalid keys some providers return as 400 instead of 401.
_400_AUTH = ("incorrect api key provided", "api key not valid", "api_key_invalid", "no connected db",
             "no api key passed in")
_400_AUTH_INFO_REASONS = frozenset({"API_KEY_INVALID"})
CODEX_ACCOUNT_MODEL_ENTITLEMENT_MARKER = "model is not supported when using codex with a chatgpt account"
# Account gating of the model itself; an id carries a digit, separator or quote, so a feature named
# before the tail is not gating.
_ACCOUNT_GATING_TAIL = re.compile(r"is not supported (?:when using|for) this account")
_MODEL_ID = r"(?=[^\s,]{0,64}[\d\-:/.'\"`])[^\s,]{1,96}+(?<!:)"
_ACCOUNT_GATED_MODEL = re.compile(
    rf"(?:^|[^\w\s,]\s*)(?:(?:the|this|your|requested)\s+(?:{_MODEL_ID}\s+)?model(?:\s+{_MODEL_ID})?"
    rf"|model\s+{_MODEL_ID}|{_MODEL_ID}\s+model)\s+$")
_ROUTE_MODEL_REJECTION = ("model is not supported", "model_not_supported", "does not support this model",
                          "is not supported when using", "not supported with this", "not supported for this account")
# A retired ``:free`` route is dead for every credential: fall back, unlike the free-tier billing wording.
MODEL_NOT_FOUND_PATTERNS = (
    "is not a valid model", "invalid model", "model not found", "model_not_found", "does not exist", "no such model",
    "unknown model", "unsupported model", "no endpoints found that support tool use", "openrouter catalog",
    "is no longer free",
)
_NO_USER_QUERY = "no user query found"
# The transcript itself is invalid; compression cannot invent a missing turn.
_INVALID_MESSAGE_BODY = ("must have non-empty content", "messages must have non-empty", "invalid_request_body",
                         "text content blocks must be non-empty", "content field is required",
                         "messages: at least one message is required", _NO_USER_QUERY)
_ROLE_ALTERNATION = ("roles must alternate", "role must alternate", "must alternate between",
                     "consecutive user messages", "consecutive messages with the same role",
                     "consecutive messages of the same role", "same role in a row", "multiple user messages in a row",
                     "adjacent messages with the same role")
# A proxy rejecting the model's own tool-call JSON: no other provider can fix that output.
_MALFORMED_TOOL_ARGS = (
    *(f"invalid {s} arguments" for s in ("tool call", "tool_call", "tool_calls", "function call", "function_call")),
    *(f"{s} arguments are invalid" for s in ("tool call", "tool_call", "function call", "function_call")))
# Malformed request; some gateways send these as 5xx. ``invalid_request_error`` alone is not a 400
# validation signal (OpenAI stamps it on real overflow 400s).
_REQUEST_VALIDATION = ("unknown parameter", "unsupported parameter", "unrecognized request argument",
                       "invalid_request_error", "unknown_parameter", "unsupported_parameter")
_400_VALIDATION = tuple(p for p in _REQUEST_VALIDATION if p != "invalid_request_error")
_400_VALIDATION_CODES = frozenset({"unknown_parameter", "unsupported_parameter"})
_5XX_VALIDATION_CODES = _400_VALIDATION_CODES | {"invalid_request_error"}
# Parameters sent on some routes only: a rejection elsewhere means the gateway injected it (a flake).
SERVER_INJECTED_PARAM_SENDERS: Mapping[str, tuple[str, ...]] = {
    "prompt_cache_retention": ("meta", "muse", "msl", "model-api", "bedrock", "mantle"),
}
_PARAM_REJECTION_WORDS = ("not supported", "unsupported", "unknown", "unrecognized")
_THINKING_MUTATION = ("signature", "cannot be modified", "must remain as they were")
_MOA_ADAPTER_SHAPE_BUGS = ("'types.SimpleNamespace' object is not iterable",
                           "'types.SimpleNamespace' object has no attribute 'index'")
# The model exists, but the account's data policy excluded its only endpoint: fallback cannot help.
_PROVIDER_POLICY_BLOCKED = ("no endpoints available matching your guardrail",
                            "no endpoints available matching your data policy",
                            "no endpoints found matching your data policy")
_ACCOUNT_POLICY_BAN = ("blocked for a previous policy violation",)
# Verbatim safety-filter phrases, never a generic word like "policy" that collides with billing/auth.
_CONTENT_POLICY = (
    "flagged for possible cybersecurity risk", "trusted access for cyber", "violates our usage policies",
    "violates openai's usage policies", "your request was flagged by", "prompt was flagged by our safety",
    "responses cannot be generated due to safety", "content_filter", "responsibleaipolicyviolation", "new_sensitive",
    "content exists risk", "data may contain inappropriate content", "data_inspection_failed",
)
# Checked before the 403 WAF wording: its "Request blocked: ..." body would read as a CDN block.
_PROMPT_INJECTION_GUARDRAIL = ("prompt injection patterns detected",)
_AUTH = ("invalid api key", "invalid_api_key", "gateway_auth_failed", "authentication", "unauthorized",
         "error code: 401", "forbidden", "invalid token", "token expired", "token revoked", "access denied",
         "access token has been revoked", "failed to extract accountid from token")
# Empty-response advisories often mention "max_tokens"; they must not start compression.
_EMPTY_RESPONSE = ("returned an empty response", "empty response despite retries", "provider returned an empty response",
                   "model returning empty responses", "empty response stream")
_TIMEOUT_WORDING = ("timed out", "turn timed out", "request timed out", "deadline exceeded", "operation timed out",
                    "upstream timed out")
# A connection that never opened cannot be an overflow (unlike a mid-stream disconnect).
_CONNECTION_WORDING = ("connection refused", "econnrefused", "no route to host", "network is unreachable",
                       "network unreachable", "name or service not known", "temporary failure in name resolution",
                       "nodename nor servname provided", "getaddrinfo failed", "getaddrinfo enotfound", "eai_again",
                       "fetch failed", "failed to fetch", "upstream connect error")
_TRANSPORT_TYPES = frozenset({
    "ReadTimeout", "ConnectTimeout", "PoolTimeout", "ConnectError", "RemoteProtocolError", "ConnectionError",
    "ConnectionResetError", "ConnectionAbortedError", "BrokenPipeError", "TimeoutError", "ReadError",
    "ServerDisconnectedError", "SSLError", "SSLZeroReturnError", "SSLWantReadError", "SSLWantWriteError",
    "SSLEOFError", "SSLSyscallError", "APIConnectionError", "APITimeoutError",
})
_TRANSPORT_TYPE_MARKERS = ("Connection", "Timeout", "DNS", "SSL")
# Ambiguous disconnects: a hiccup, or a gateway dropping an oversized request.
_SERVER_DISCONNECT = ("server disconnected", "peer closed connection", "connection reset by peer",
                      "connection was closed", "network connection lost", "unexpected eof", "incomplete chunked read")
_PREMATURE_CLOSE = ("connection reset", "response ended prematurely", "remoteprotocolerror", "localprotocolerror")
# Checked before the transient SSL alerts, which these also contain ("[ssl:").
_SSL_CERT_VERIFY = ("certificate verify failed", "certificate_verify_failed", "unable to get local issuer certificate",
                    "self-signed certificate", "self signed certificate", "certificate has expired",
                    "hostname mismatch, certificate is not valid", "unable to verify the first certificate")
_SSL_TRANSIENT = ("bad record mac", "ssl alert", "tls alert", "ssl handshake failure", "tlsv1 alert", "sslv3 alert",
                  "bad_record_mac", "ssl_alert", "tls_alert", "tls_alert_internal_error", "[ssl:")
# WAF/CDN pages and relay blocks; a bare "forbidden" stays auth (providers word real refusals so).
_UPSTREAM_BLOCKED = ("your request was blocked", "request blocked", "sorry, you have been blocked",
                     "enable javascript and cookies to continue", "cdn-cgi/challenge-platform", "cf-browser-verification",
                     "challenge-error-text", "__cf_chl", "cf-error-details", "attention required! | cloudflare",
                     "unable to load site", "cloudflare ray id")
_REGION_BLOCKED_CODES = frozenset({"unsupported_country_region_territory"})
_REGION_BLOCKED = ("unsupported_country_region_territory", "country, region, or territory not supported",
                   "not available in your country", "not available in your region", "not supported in your region",
                   "user location is not supported", "region is not supported")
# Gateway codes on a 403 meaning "upstream down, retry"; ``server_error`` counts only inside the relay
# wrapper whose inner code says so (the same wrapper also carries subscription and region refusals).
_403_TRANSIENT_CODES = frozenset({"upstream_unavailable"})
_403_SERVER_ERROR_WRAPPER = ("upstream request failed: [server_error]",)
# A permission-typed 403 was refused for access; relays reuse a billing-shaped code on it.
_PERMISSION_REFUSAL_TYPES = frozenset({"permission_error", "permission_denied"})
# A proxy that cannot reach its upstream relays the connect failure as 401: the key was never judged.
_CONNECT_REFUSAL = ("all connection attempts failed", "connection refused", "connectionrefused", "econnrefused",
                    "connection aborted", "connection reset by peer", "no route to host", "network is unreachable",
                    "network unreachable")
_CONNECT_TO_UPSTREAM = re.compile(r"\b(?:cannot|can't|could not|couldn't|unable to|failed to) connect to (?:the )?"
                                  r"(?:upstream|backend|host|server|origin|endpoint|deployment)\b")
_STREAM_RENDER_ERROR = ("error rendering", "rendering prompt", "jinja template", "jinja render")
_NOUS_SLUGS = frozenset({"nous", "nous-portal", "nousresearch"})
_PROVIDER_CODE_FAMILIES = {"openai-codex": "openai", "google": "gemini", "google-gemini": "gemini",
                           "google-ai-studio": "gemini", "vertex": "gemini", "google-vertex": "gemini"}
_RESET_FIELDS = ("resets_in_seconds", "resets_at", "reset_at", "retry_after")
_RESET_HEADERS = ("retry-after", "Retry-After", "x-ratelimit-reset", "X-RateLimit-Reset")

# Markers a provider 400 puts next to an offending parameter name (shared with the auxiliary ladder).
UNSUPPORTED_PARAM_MARKERS = (
    "unsupported parameter", "unsupported_parameter", "not supported", "does not support", "doesn't support",
    "is deprecated for this model", "unknown parameter", "unrecognized request argument", "unrecognized parameter",
    "invalid parameter", "extra inputs are not permitted", "invalid option: expected one of",
)
# Reasoning wire-field names, standalone only: never a model-id segment nor "... reasoning models".
_REASONING_FIELD = re.compile(
    r"(?<![\w\-/])(?:reasoning_effort|thinking_config|thinking_budget|enable_thinking|thinkingconfig"
    r"|thinkingbudget|reasoning|thinking|think)(?![\w\-/])(?!\s+models?\b)")
# A structured ``param``/code naming a reasoning field: a rejection even with no message at all.
_REASONING_PARAM_REJECTION = re.compile(
    r"""['"]param['"]\s*:\s*['"](?:reasoning(?:[._]effort)?|thinking(?:_config|_budget)?|enable_thinking)['"]"""
    r"""|invalid_reasoning_effort""")
_REASONING_REQUIRED = ("mandatory", "cannot be disabled", "can't be disabled", "must be enabled", "is required",
                       "always enabled", "cannot be turned off")
_REASONING_LEVEL_REJECTION = ("must be one of", "invalid value for")
_REASONING_CONFLICT = ("conflicting values", "both provided", "mutually exclusive", "cannot be used together")


def _has(text: str, patterns: tuple[str, ...]) -> bool:
    return any(p in text for p in patterns)


def _near_field(text: str, before: int, after: int) -> str | None:
    token = _REASONING_FIELD.search(text)
    return None if token is None else text[max(0, token.start() - before):token.end() + after]


def is_workspace_reasoning_rejection(text: str) -> bool:
    """The workspace refuses the requested effort; another credential cannot repair it."""
    msg = (text or "").lower()
    return ("reasoning_effort_not_allowed" in msg
            or "reasoning level isn't available for the selected model in your workspace" in msg)


def is_reasoning_level_rejection(text: str) -> bool:
    """A 400 refusing the *value* of a reasoning control against a closed level set ("'reasoning_effort'
    must be one of: 'minimal', ..."): the field stays, only the disabled level is invalid."""
    near = _near_field((text or "").lower(), 48, 96)
    return near is not None and _has(near, _REASONING_LEVEL_REJECTION)


def is_reasoning_required_rejection(text: str) -> bool:
    """A 400 saying reasoning cannot be switched off (or refusing the off level): step the effort up to
    the floor rather than dropping the field."""
    msg = (text or "").lower()
    near = _near_field(msg, 48, 96)
    return near is not None and (_has(near, _REASONING_REQUIRED) or is_reasoning_level_rejection(msg))


def is_reasoning_field_rejection(text: str) -> bool:
    """A 400 rejecting a reasoning control by name (field token plus an unsupported marker or a conflict
    word nearby), or a structured ``param``/code naming it. A thinking *state* complaint ("not supported
    when thinking is enabled") also matches: one dropped-disable retry is the cost."""
    msg = (text or "").lower()
    if _REASONING_PARAM_REJECTION.search(msg):
        return True
    near = _near_field(msg, 32, 32)
    if near is None:
        return False
    if "unsupported" in near or _has(msg, UNSUPPORTED_PARAM_MARKERS):
        return True
    return any(_has(msg[max(0, m.start() - 64):m.end() + 96], _REASONING_CONFLICT)
               for m in _REASONING_FIELD.finditer(msg))


def names_quota_exhaustion(text: str) -> bool:
    """Whether error text says an allowance is spent rather than throttled: the credential pool sizes a
    reset-less 429's bench from this. Overload or explicit rate-limit wording is a throttle."""
    msg = (text or "").lower()
    if not msg or _has(msg, _OVERLOADED):
        return False
    if "usage_limit_reached" in msg or _has(msg, _ACCOUNT_WALL):
        return True
    return _has(msg, _USAGE_LIMIT) and not _has(msg, _RATE_LIMIT)


# ── Parsing: the exception, read once ─────────────────────────────────────────────────────────────

def _chain(error: BaseException) -> Iterator[Any]:
    """The error and up to four links of its ``__cause__``/``__context__`` chain."""
    current: Any = error
    for _ in range(5):
        yield current
        cause = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
        if cause is None or cause is current:
            return
        current = cause


def _first(error: BaseException, pick: Callable[[Any], Any]) -> Any:
    return next((found for exc in _chain(error) if (found := pick(exc)) is not None), None)


def _http_status(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and 100 <= value < 600 else None


def _status_of(exc: Any) -> int | None:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    if (status := _http_status(getattr(exc, "status", None))) is not None:
        return status
    # botocore ClientError and httpx HTTPStatusError keep the status on their response.
    response = getattr(exc, "response", None)
    meta = response.get("ResponseMetadata") if isinstance(response, dict) else None
    return _http_status(meta.get("HTTPStatusCode") if isinstance(meta, dict) else getattr(response, "status_code", None))


def _body_of(exc: Any) -> dict | None:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        return body
    response = getattr(exc, "response", None)
    try:
        parsed = response.json() if response is not None else None
    except Exception:
        return None
    return parsed if isinstance(parsed, dict) else None


def _headers_of(exc: Any) -> Any:
    headers = getattr(getattr(exc, "response", None), "headers", None)
    return headers if headers and hasattr(headers, "get") else None


def _error_obj(body: Any) -> dict:
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, dict) else {}


def _payload(body: Any) -> dict:
    """The error object: ``body["error"]``, or the body itself when the SDK already unwrapped it."""
    return _error_obj(body) or (body if isinstance(body, dict) else {})


def _json_dict(text: Any) -> dict | None:
    if not (isinstance(text, str) and text.strip()):
        return None
    try:
        inner = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return inner if isinstance(inner, dict) else None


def _status_from_body(body: dict) -> int | None:
    """A numeric 400-599 ``code``/``status`` in the body: how a relay reports an upstream failure inside an
    HTTP-200 stream. String codes stay symbolic."""
    err = _error_obj(body)
    candidates = [err.get(k) for k in ("status_code", "status", "http_status", "code")] + [body.get("code")]
    return next((c for c in candidates if isinstance(c, int) and not isinstance(c, bool) and 400 <= c < 600), None)


def extract_status_code(error: BaseException) -> int | None:
    """HTTP status from the error or its cause chain, else a numeric ``code`` its body carries."""
    status = _first(error, _status_of)
    return status if status is not None else _status_from_body(_first(error, _body_of) or {})


def _code_from(payload: Any, top_keys: tuple[str, ...], peek_message: bool) -> str:
    """``error.code`` (else ``error.type``; a numeric code defers to Gemini's symbolic ``error.status``),
    a JSON ``error.message``'s nested code, or a top-level key. ``"400"`` is not a code."""
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error", {})
    if isinstance(err, dict):
        code = err.get("code") or err.get("type") or ""
        if not isinstance(code, str):
            code = err.get("status") or code
        if isinstance(code, str) and code.strip() and code.strip() != "400":
            return code.strip()
        message = err.get("message")
        if peek_message and isinstance(message, str) and message.strip().startswith("{"):
            if nested := _code_from(_json_dict(message), ("code", "error_code"), False):
                return nested
    code = next((payload.get(k) for k in top_keys if payload.get(k)), "")
    text = str(code).strip() if isinstance(code, (str, int)) else ""
    return text if text and text != "400" else ""


def _message_candidates(body: dict) -> Iterator[Any]:
    """Body message fields: OpenAI, flat, litellm/Bedrock proxy, FastAPI ``detail``."""
    yield _error_obj(body).get("message")
    yield body.get("message")
    yield body.get("errorMessage")
    args = body.get("errorArgs")
    yield args.get("reason") if isinstance(args, dict) else None
    detail = body.get("detail")
    yield detail.get("message") if isinstance(detail, dict) else detail if isinstance(detail, str) else None


def _text(error: BaseException, body: dict) -> str:
    """Lowercased ``str(error)`` plus the body message and OpenRouter's wrapped upstream message (the
    SDK's ``__str__`` omits the body)."""
    parts = [str(error).lower()]
    err = _error_obj(body)
    body_msg = str(err.get("message") or "").lower() or str(body.get("message") or "").lower()
    metadata = err.get("metadata", {}) if err else {}
    inner = _json_dict(metadata.get("raw")) if isinstance(metadata, dict) else None
    wrapped = str(_error_obj(inner).get("message") or "").lower() if inner else ""
    if body_msg and body_msg not in parts[0]:
        parts.append(body_msg)
    if wrapped and wrapped not in parts[0] and wrapped not in body_msg:
        parts.append(wrapped)
    return " ".join(parts)


@dataclass(frozen=True)
class ErrorFacts:
    """Everything a rule may read about one failed call, parsed once."""
    error: BaseException
    type_name: str
    type_names: frozenset[str]  # every class name on the MRO: Hermes errors matched without importing them
    status: int | None
    carried_status: bool        # the exception (not its body) carried the status
    body: dict
    raw_body: Any               # the exception's own ``body`` attribute, as the SDK set it
    headers: Any
    code: str                   # structured code, lowercased
    code_raw: str
    text: str                   # lowercased message + body messages
    body_message: str           # the first non-empty body message, lowercased
    error_info_reasons: frozenset[str]
    gemini_prompt_block: bool
    provider: str
    model: str
    base_url: str
    anonymous: bool
    approx_tokens: int
    context_length: int
    num_messages: int

    @property
    def http(self) -> bool:
        return self.status is not None and 400 <= self.status < 600

    @property
    def provider_slug(self) -> str:
        return (self.provider or "").strip().lower()

    @property
    def model_slug(self) -> str:
        return (self.model or "").strip().lower()

    @property
    def family(self) -> str:
        """The provider family whose native codes apply (aliases collapse to one key)."""
        return _PROVIDER_CODE_FAMILIES.get(self.provider_slug, self.provider_slug)

    def large_session(self, frac: float, tokens: int, messages: int) -> bool:
        """Absolute thresholds stand in for small context windows only."""
        return self.approx_tokens > self.context_length * frac or (
            self.context_length <= 256000 and (self.approx_tokens > tokens or self.num_messages > messages))


def parse(error: BaseException, *, provider: str = "", model: str = "", approx_tokens: int = 0,
          context_length: int = 200000, num_messages: int = 0, base_url: str = "", api_key: Any = None) -> ErrorFacts:
    from hermes_cli.anon_auth import is_anonymous_request
    carried = _first(error, _status_of)
    body = _first(error, _body_of) or {}
    status = carried if carried is not None else _status_from_body(body)
    if status is None:  # some SDK RateLimitError / AuthenticationError classes set no status
        name = type(error).__name__
        status = 429 if name == "RateLimitError" else 401 if "authenticationerror" in name.lower() else None
    code = _code_from(body, ("code", "error_code", "errorCode"), True) if body else ""
    details = _error_obj(body).get("details")
    reasons = {str(d.get("reason")) for d in details if isinstance(d, dict)} if isinstance(details, list) else set()
    parsed = getattr(error, "details", None)
    if isinstance(parsed, dict) and parsed.get("reason"):
        reasons.add(str(parsed["reason"]))
    return ErrorFacts(
        error=error, type_name=type(error).__name__, type_names=frozenset(k.__name__ for k in type(error).__mro__),
        status=status, carried_status=carried is not None, body=body, raw_body=getattr(error, "body", None),
        headers=_first(error, _headers_of), code=code.lower(), code_raw=code, text=_text(error, body),
        body_message=next((m for m in (str(x or "").strip().lower() for x in _message_candidates(body)) if m), ""),
        error_info_reasons=frozenset(reasons),
        gemini_prompt_block=any(type(e).__name__ == "GeminiAPIError" and getattr(e, "code", None) == "gemini_prompt_blocked"
                                for e in _chain(error)),
        provider=provider, model=model, base_url=str(base_url or ""),
        anonymous=is_anonymous_request(provider, api_key),
        approx_tokens=approx_tokens, context_length=context_length, num_messages=num_messages)


# ── Predicates shared by more than one rule ───────────────────────────────────────────────────────

def _transient_limit(f: ErrorFacts) -> bool:
    """A limit response that names its reset window (wording, body reset field or header)."""
    if _has(f.text, _USAGE_LIMIT_TRANSIENT):
        return True
    if any(p.get(k) not in (None, "") for p in (f.body, _error_obj(f.body)) for k in _RESET_FIELDS):
        return True
    return bool(f.headers) and any(f.headers.get(h) not in (None, "") for h in _RESET_HEADERS)


def _explicit_rate_limit(f: ErrorFacts) -> bool:
    """Throttle wording that outranks quota or limit words ("Rate limit exceeded" contains "limit
    exceeded"). A resource-exhausted signal, in words or as the structured code, yields to billing words:
    Gemini words a throttle and a spent free tier alike as RESOURCE_EXHAUSTED."""
    if _has(f.text, _STRONG_RATE_LIMIT):
        return True
    exhausted = _has(f.text, _RESOURCE_EXHAUSTED_WORDING) or f.code == "resource_exhausted"
    return exhausted and not _has(f.text, _BILLING)


def _periodic_limit(f: ErrorFacts) -> bool:
    """Usage-limit wording that names its window ("usage limit, try again in 5 minutes"): a periodic
    quota, not spent money."""
    return _has(f.text, _USAGE_LIMIT) and _has(f.text, _USAGE_LIMIT_TRANSIENT)


def _quota_wall(f: ErrorFacts) -> bool:
    return f.code == "usage_limit_reached" or _has(f.text, ("usage_limit_reached",) + _USAGE_LIMIT + _ACCOUNT_WALL)


def _byte_size_limit(text: str) -> bool:
    if not _BYTE_SIZE_OVERFLOW.search(text) or _TOKEN_COUNT.search(text):
        return False
    if _BYTE_SIZE_SUBJECT.search(text):
        return True
    # "content length" alone is a field complaint unless the request or bytes are named; "_" stays inside
    # a word so the body's "invalid_request_error" is not "request".
    return ("content length" in text or "content-length" in text) and bool(
        _REQUEST_WORDS & set(re.split(r"[^a-z0-9_]+", text)))


def _account_gates_model(text: str) -> bool:
    for tail in itertools.islice(_ACCOUNT_GATING_TAIL.finditer(text), 4):
        if _ACCOUNT_GATED_MODEL.search(text, max(0, tail.start() - 160), tail.start()):
            return not _has(text, _WALL_WORDS)
    return False


def _openrouter_upstream(f: ErrorFacts) -> bool:
    """OpenRouter's "Provider returned error" wrapper: the upstream failed, the key is healthy."""
    err = _error_obj(f.body)
    if str(err.get("message") or "").strip().lower() != "provider returned error":
        return False
    metadata = err.get("metadata")
    return f.provider_slug == "openrouter" or isinstance(metadata, dict) and ("raw" in metadata or "provider_name" in metadata)


def _server_injected_param(f: ErrorFacts) -> bool:
    for param, senders in SERVER_INJECTED_PARAM_SENDERS.items():
        if f.text and param in f.text and _has(f.text, _PARAM_REJECTION_WORDS):
            return not any(s in f.provider_slug for s in senders)
    return False


def _codex_masked_replay(f: ErrorFacts) -> bool:
    """Codex masks a rejected encrypted-reasoning replay behind ``invalid_prompt: Request blocked.`` or a
    bare ``{"detail": "Unsupported content type"}``: exact envelopes, provider-gated."""
    if f.provider_slug != "openai-codex" or f.status not in (None, 400):
        return False
    if str(f.body.get("detail") or "").strip().lower() == "unsupported content type" or (
            not f.body and "unsupported content type" in f.text and "detail" in f.text):
        return True
    first = next((str(m).strip().lower() for m in _message_candidates(f.body) if m), "")
    return (f.code == "invalid_prompt" and first == "request blocked.") or f.text.strip() == "invalid_prompt: request blocked."


def _anthropic_thinking(text: str) -> bool:
    """A thinking block the upstream will not verify: a mutated signature or another model's sealed blob."""
    return "thinking" in text and (_has(text, _THINKING_MUTATION) or ("redacted_thinking" in text and "invalid" in text))


def _grammar_hit(text: str) -> bool:
    return ("error parsing grammar" in text or "json-schema-to-grammar" in text
            or ("unable to generate parser" in text and "template" in text)
            or ("invalid json schema" in text and "regex lookaround" in text and "not supported" in text))


def _invalid_encrypted(f: ErrorFacts) -> bool:
    t = f.text
    return (f.code == "invalid_encrypted_content" or "invalid_encrypted_content" in t
            or ("encrypted content for item" in t and "could not be verified" in t)
            or "could not decrypt the provided encrypted_content" in t
            or "encrypted content could not be decrypted or parsed" in t
            or ("encrypted_content" in t and "was not issued to this caller" in t)
            or "conflicting authenticated continuation identities" in t)


def _workspace_reasoning(f: ErrorFacts) -> bool:
    return is_workspace_reasoning_rejection(f.code) or is_workspace_reasoning_rejection(f.text)


def _oversized_message_content(f: ErrorFacts) -> bool:
    """A pydantic ``string_type`` rejection of a message (not tool) ``content`` whose rejected value holds an
    inline image the shrink pass would rewrite: the image bytes are the trigger, not the list shape."""
    from agent.conversation_compression_image_shrink import _IMAGE_SHRINK_TARGET_BYTES
    details = f.body.get("detail")
    for detail in details if isinstance(details, list) else ():
        loc = detail.get("loc") if isinstance(detail, dict) else None
        if detail.get("type") != "string_type" or not isinstance(loc, list) or len(loc) < 2:
            continue
        parts = [str(x).lower() for x in loc]
        if parts[:2] != ["body", "messages"] or parts[-2:] != ["content", "str"] or any(x.startswith("tool") for x in parts):
            continue
        content = detail.get("input")
        for part in content if isinstance(content, list) else ():
            image = part.get("image_url") if isinstance(part, dict) else None
            url = image.get("url") if isinstance(image, dict) else image
            if isinstance(url, str) and url.startswith("data:image/") and len(url) > _IMAGE_SHRINK_TARGET_BYTES:
                return True
    return False


def _bare_400(f: ErrorFacts) -> bool:
    """A 400 whose body says nothing (Anthropic can answer a bare "Error")."""
    return len(f.body_message) < 30 or f.body_message in {"error", ""}


def _permission_refusal(f: ErrorFacts) -> bool:
    """A permission-typed 403 whose own prose names no money (its reused ``code`` is not trusted)."""
    err = _payload(f.body)
    if str(err.get("type") or "").strip().lower() not in _PERMISSION_REFUSAL_TYPES:
        return False
    return not _has(str(err.get("message") or "").lower(), _403_404_WALL)


def _xai_spend(f: ErrorFacts) -> bool:
    return f.provider_slug == "xai-oauth" and f.code == _XAI_SPENDING_LIMIT_CODE


def _permission_403(f: ErrorFacts) -> bool:
    """A permission refusal, unless xAI's own spending-limit code outranks its type label."""
    return not _xai_spend(f) and _permission_refusal(f)


def _region(f: ErrorFacts) -> bool:
    return f.code in _REGION_BLOCKED_CODES or _has(f.text, _REGION_BLOCKED)


def _explicit_code(f: ErrorFacts) -> str:
    code = _payload(f.body).get("code")
    return code.strip().lower() if isinstance(code, str) else ""


def _connect_refusal(f: ErrorFacts) -> bool:
    return _has(f.text, _CONNECT_REFUSAL) or bool(_CONNECT_TO_UPSTREAM.search(f.text))


def _nous_route(f: ErrorFacts) -> bool:
    if f.provider_slug == "nous":
        return True
    from utils import base_url_host_matches
    return bool(f.base_url) and base_url_host_matches(f.base_url, "nousresearch.com")


def _model_missing_prefix(f: ErrorFacts) -> bool:
    """A bare model id the catalogue knows only as ``vendor/id``; never a guess."""
    name = f.model_slug
    if not name or "/" in name:
        return False
    try:
        from hermes_cli.model_normalize import suggest_prefixed_model_id
        return bool(suggest_prefixed_model_id(f.provider_slug, name))
    except Exception:
        return False


def _reasoning_model(f: ErrorFacts) -> bool:
    from agent.reasoning_timeouts import get_reasoning_stale_timeout_floor
    return get_reasoning_stale_timeout_floor(f.model) is not None


def _message_reset(f: ErrorFacts) -> float | None:
    from agent.retry_utils import reset_delay_from_message
    return reset_delay_from_message(f.text)


def _reset_seconds(f: ErrorFacts) -> float | None:
    """Seconds until a limit window reopens: body reset fields, then ``Retry-After``, then the wording."""
    from agent.retry_utils import parse_retry_after_seconds
    for payload in (p for p in (f.body, _error_obj(f.body)) if isinstance(p, dict)):
        for name in _RESET_FIELDS:
            value = payload.get(name)
            if value in (None, ""):
                continue
            if name.endswith("_at") and isinstance(value, (int, float)):
                return max(0.0, float(value) - time.time())
            if (seconds := parse_retry_after_seconds(value)) is not None:
                return seconds
    if (seconds := parse_retry_after_seconds(f.headers)) is not None:
        return seconds
    return _message_reset(f)


def _reset_at(seconds: float | None) -> dict[str, Any]:
    return {"reset_at": time.time() + seconds} if seconds else {}


# The Nous welcome (free) tier. A named credential's fairshare 429 is an ordinary rate limit.
def _welcome_route(f: ErrorFacts, base_url: str | None = None) -> str | None:
    from hermes_cli.anon_auth import welcome_route_refusal
    return welcome_route_refusal(f.status, f.text, base_url)


def _anon_welcome_route(f: ErrorFacts) -> str | None:
    """A host cross-refusal; the dark-tier 403 is keyed on the route only when the 403 names nothing
    else (a safety block or billing wall on the welcome host keeps its own reading)."""
    named = _has(f.text, _CONTENT_POLICY + tuple(p for p in _BILLING if p not in _FREE_TIER_REFUSAL))
    return _welcome_route(f, None if named else f.base_url)


def _welcome_refusal(f: ErrorFacts) -> dict[str, Any]:
    from agent.nous_rate_guard import welcome_refusal_from_headers
    from hermes_cli.anon_auth import parse_welcome_refusal
    return parse_welcome_refusal(f.body) or welcome_refusal_from_headers(f.headers, body_wait=_reset_seconds(f))


def _welcome_gate(f: ErrorFacts) -> bool:
    """A model or feature the free tier never serves: retrying is pointless."""
    from hermes_cli.anon_auth import WELCOME_TIER_GATE_REASONS
    return _welcome_refusal(f)["reason"] in WELCOME_TIER_GATE_REASONS


def _welcome_429_context(f: ErrorFacts) -> dict[str, Any]:
    refusal = _welcome_refusal(f)
    return {"welcome_refusal": refusal, **_reset_at(refusal["retry_after"] if refusal["retry_after"] > 0 else None)}


def _on_welcome_host(f: ErrorFacts) -> bool:
    from hermes_cli.anon_auth import route_is_welcome_host
    return route_is_welcome_host(f.base_url)


def _unverified_billing(f: ErrorFacts) -> dict[str, Any]:
    return {"billing_unverified": True, "possible_content_filter": True} if _has(f.text, _UNVERIFIED_BILLING) else {}


def _usage_window_context(f: ErrorFacts) -> dict[str, Any]:
    """Tagged so recovery skips the paid-entitlement refresh; the server's own wording rides along."""
    for holder in (f.body, f.body.get("error")):
        value = holder.get("display_message") if isinstance(holder, dict) else None
        if isinstance(value, str) and value.strip():
            return {"usage_window": True, "display_message": value.strip()[:500]}
    return {"usage_window": True}


def _upstream_context(f: ErrorFacts) -> dict[str, Any]:
    metadata = _error_obj(f.body).get("metadata")
    name = metadata.get("provider_name") if isinstance(metadata, dict) else None
    return {"upstream_provider": name.strip()} if isinstance(name, str) and name.strip() else {}


# ── The rule table ────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    when: Callable[[ErrorFacts], bool]
    reason: Reason
    hints: Hints | None = None  # None: REASON_HINTS[reason]
    context: Callable[[ErrorFacts], dict[str, Any]] | None = None
    log: str = ""               # logged when this rule decides


def _says(*tables: tuple[str, ...]) -> Callable[[ErrorFacts], bool]:
    return lambda f: any(_has(f.text, t) for t in tables)


def _status_is(*codes: int) -> Callable[[ErrorFacts], bool]:
    return lambda f: f.status in codes


RULES: tuple[Rule, ...] = (
    # Shapes a status would misroute, whatever the status.
    Rule("data-policy-denied", lambda f: f.code == "data_policy_denied", R.data_policy_denied),
    Rule("welcome-named-on-free-host", lambda f: not f.anonymous and f.provider == "nous" and f.status == 400
         and _welcome_route(f) == "named_on_welcome_host", R.format_error,
         context=lambda f: {"welcome_route": "named_on_welcome_host"}),
    # The free tier has no credits to top up: a payment wall on its host is the tier refusing.
    Rule("welcome-402", lambda f: f.anonymous and f.status == 402 and _on_welcome_host(f), R.auth_permanent,
         context=lambda f: {"welcome_refusal": {"reason": "refused", "retry_after": 0, "alternates": [], "upgrade_url": ""}}),
    Rule("welcome-tier-gate", lambda f: f.anonymous and f.status == 429 and _welcome_gate(f), R.model_not_found,
         context=lambda f: {"welcome_refusal": _welcome_refusal(f)}),
    Rule("welcome-429", lambda f: f.anonymous and f.status == 429, R.rate_limit, Hints(fallback=True),
         context=_welcome_429_context),
    Rule("welcome-route-403", lambda f: f.anonymous and f.status == 403 and _anon_welcome_route(f) is not None,
         R.auth_permanent, context=lambda f: {"welcome_route": _anon_welcome_route(f)}),
    Rule("welcome-route", lambda f: f.anonymous and _anon_welcome_route(f) is not None, R.format_error,
         context=lambda f: {"welcome_route": _anon_welcome_route(f)}),
    Rule("content-policy", lambda f: _has(f.text, _CONTENT_POLICY) or f.gemini_prompt_block, R.content_policy_blocked),
    Rule("prompt-injection-guardrail", _says(_PROMPT_INJECTION_GUARDRAIL), R.guardrail_blocked),
    Rule("xai-bad-credentials", lambda f: "bad-credentials" in f.text and (f.status in (403, None) or "unauthenticated" in f.text), R.auth),
    Rule("account-policy-ban", _says(_ACCOUNT_POLICY_BAN), R.provider_policy_blocked),
    Rule("codex-masked-replay", _codex_masked_replay, R.invalid_encrypted_content, _STOP_FALLBACK),
    # Contains "thinking" and "signature": must beat the Anthropic rule, whose strip would resend it forever.
    Rule("responses-stale-replay", lambda f: f.status == 400 and (f.code == "thinking_signature_invalid"
         or "thinking_signature_invalid" in f.text), R.invalid_encrypted_content),
    Rule("anthropic-thinking", lambda f: f.status == 400 and _anthropic_thinking(f.text), R.thinking_signature),
    Rule("long-context-tier", lambda f: f.status == 429 and "extra usage" in f.text and "long context" in f.text, R.long_context_tier),
    Rule("long-context-beta", lambda f: f.status == 400 and "long context beta" in f.text and "not yet available" in f.text,
         R.oauth_long_context_beta_forbidden),
    # A poisoned transcript wrapped as "unable to generate parser" is not a grammar problem.
    Rule("llama-grammar", lambda f: f.status == 400 and _grammar_hit(f.text) and _NO_USER_QUERY not in f.text,
         R.llama_cpp_grammar_pattern),
    Rule("grok-entitlement", lambda f: "do not have an active grok subscription" in f.text
         or ("out of available resources" in f.text and "grok" in f.text), R.auth, _STOP_FALLBACK),

    # 400 and 422: request-shape rejections, cheapest repair first.
    Rule("oversized-message-content", lambda f: f.status in (400, 422) and _oversized_message_content(f), R.image_too_large),
    Rule("422-tgi-overflow", lambda f: f.status == 422 and _has(f.text, _TGI_OVERFLOW), R.context_overflow),
    Rule("multimodal-tool-content", lambda f: f.status in (400, 422) and _has(f.text, _MULTIMODAL_TOOL_CONTENT),
         R.multimodal_tool_content_unsupported),
    Rule("image-corrupt", lambda f: f.status in (400, 422) and _has(f.text, _IMAGE_CORRUPT), R.image_corrupt),
    Rule("image-too-large", lambda f: f.status in (400, 422) and _has(f.text, _IMAGE_TOO_LARGE), R.image_too_large),
    Rule("422", _status_is(422), R.format_error),
    Rule("codex-entitlement", lambda f: f.status == 400 and CODEX_ACCOUNT_MODEL_ENTITLEMENT_MARKER in f.text, R.model_entitlement),
    Rule("invalid-encrypted-content", lambda f: f.status == 400 and _invalid_encrypted(f), R.invalid_encrypted_content),
    Rule("workspace-reasoning-400", lambda f: f.status == 400 and _workspace_reasoning(f), R.reasoning_configuration),
    Rule("reasoning-disable-refused", lambda f: f.status == 400 and ("reasoning is mandatory" in f.text
         or is_reasoning_field_rejection(f.text) or is_reasoning_level_rejection(f.text)), R.reasoning_mandatory),
    Rule("server-injected-param", lambda f: f.status == 400 and _server_injected_param(f), R.server_error),
    Rule("malformed-tool-args", lambda f: f.status == 400 and _has(f.text, _MALFORMED_TOOL_ARGS), R.format_error, _STOP),
    Rule("role-alternation", lambda f: f.status == 400 and _has(f.text, _ROLE_ALTERNATION), R.role_alternation),
    Rule("byte-size-400", lambda f: f.status == 400 and _byte_size_limit(f.text), R.payload_too_large),
    # The OpenRouter wrapper carries the upstream's key rejection: OpenRouter's own key is healthy.
    Rule("invalid-key-400", lambda f: f.status == 400 and (_has(f.text, _400_AUTH) or bool(
         f.error_info_reasons & _400_AUTH_INFO_REASONS)) and not _openrouter_upstream(f), R.auth),
    # Before overflow: "Unsupported parameter: 'max_tokens'" contains an overflow word.
    Rule("request-validation-400", lambda f: f.status == 400 and (_has(f.text, _400_VALIDATION)
         or f.code in _400_VALIDATION_CODES), R.format_error),
    Rule("overflow-code-400", lambda f: f.status == 400 and f.code in _OVERFLOW_CODES, R.context_overflow),
    Rule("invalid-message-body", lambda f: f.status == 400 and (_has(f.text, _INVALID_MESSAGE_BODY)
         or f.code == "invalid_request_body"), R.format_error,
         log="malformed message array (an empty assistant stub?): failing fast instead of compressing"),
    Rule("memory-ceiling-code-400", lambda f: f.status == 400 and f.code in _MEMORY_CEILING_CODES, R.overloaded),
    Rule("account-gates-model-400", lambda f: f.status == 400 and _account_gates_model(f.text), R.model_entitlement),
    Rule("request-validation-5xx", lambda f: f.status in (500, 502) and (_has(f.text, _REQUEST_VALIDATION)
         or f.code in _5XX_VALIDATION_CODES) and not _server_injected_param(f), R.format_error),
    # A chat-template render failure repeats on every retry of the same request (LM Studio, llama.cpp).
    Rule("render-error-5xx", lambda f: f.status in (500, 502) and _has(f.text, _STREAM_RENDER_ERROR), R.format_error),
    # Overflow arriving as 400 or 5xx (llama.cpp reports overflow as 500, a model-load OOM as 503).
    Rule("empty-response", lambda f: f.status in (400, 500, 502, 503, 529) and _has(f.text, _EMPTY_RESPONSE), R.server_error),
    Rule("memory-ceiling", lambda f: f.status in (400, 500, 502, 503, 529) and _has(f.text, _MEMORY_CEILING), R.overloaded),
    Rule("overflow", lambda f: f.status in (400, 500, 502, 503, 529) and _has(f.text, _CONTEXT_OVERFLOW), R.context_overflow),
    Rule("policy-blocked-400", lambda f: f.status == 400 and _has(f.text, _PROVIDER_POLICY_BLOCKED), R.provider_policy_blocked),
    Rule("model-not-found-400", lambda f: f.status == 400 and _has(f.text, MODEL_NOT_FOUND_PATTERNS), R.model_not_found),
    Rule("rate-limit-400", lambda f: f.status == 400 and _has(f.text, _RATE_LIMIT), R.rate_limit),
    Rule("billing-400", lambda f: f.status == 400 and _has(f.text, _BILLING), R.billing, context=_unverified_billing),
    Rule("bare-400-large-session", lambda f: f.status == 400 and _bare_400(f) and f.large_session(0.4, 80000, 80),
         R.context_overflow),

    # 401, 402, 403, 404.
    Rule("401-connect-failure", lambda f: f.status == 401 and _connect_refusal(f), R.timeout,
         log="401 with connect wording is a relayed upstream connection failure, not an auth refusal"),
    Rule("401", _status_is(401), R.auth),
    Rule("402-nous-usage-window", lambda f: f.status == 402 and _nous_route(f) and f.code == _NOUS_USAGE_WINDOW_CODE,
         R.billing, Hints(retryable=False, rotate=True), context=_usage_window_context),
    Rule("402-periodic-quota", lambda f: f.status == 402 and _periodic_limit(f), R.rate_limit),
    # 403: a permission-typed body names a specific cause (region, workspace effort) or none; then money,
    # region, WAF. Billing and WAF stay decisive even when the body also carries a transient-looking code.
    Rule("403-permission-region", lambda f: f.status == 403 and _permission_403(f) and _region(f), R.region_blocked),
    Rule("403-permission-reasoning", lambda f: f.status == 403 and _permission_403(f) and _workspace_reasoning(f),
         R.reasoning_configuration),
    Rule("403-permission", lambda f: f.status == 403 and _permission_403(f), R.provider_policy_blocked),
    Rule("403-billing", lambda f: f.status == 403 and (_xai_spend(f) or _has(f.text, _403_404_WALL)), R.billing),
    Rule("403-region", lambda f: f.status == 403 and _region(f), R.region_blocked),
    Rule("403-upstream-blocked", lambda f: f.status == 403 and _has(f.text, _UPSTREAM_BLOCKED), R.upstream_blocked),
    Rule("403-workspace-reasoning", lambda f: f.status == 403 and _workspace_reasoning(f), R.reasoning_configuration),
    # A proxy soft throttle names its reset window in the 403 body; only the wording counts.
    Rule("403-reset-window", lambda f: f.status == 403 and bool(_message_reset(f)), R.rate_limit,
         context=lambda f: _reset_at(_message_reset(f))),
    Rule("403-upstream-down", lambda f: f.status == 403 and (f.code in _403_TRANSIENT_CODES or (
         _explicit_code(f) == "server_error" and _has(f.text, _403_SERVER_ERROR_WRAPPER))), R.overloaded),
    Rule("403-nous", lambda f: f.status == 403 and f.provider_slug in _NOUS_SLUGS, R.provider_policy_blocked),
    Rule("403", _status_is(403), R.auth, _STOP_FALLBACK),
    # 404: Nous reports spent credits as a paid model vanishing; a policy block is not a missing model.
    Rule("404-billing", lambda f: f.status == 404 and (f.code in _BILLING_CODES or _has(f.text, _403_404_WALL)), R.billing),
    Rule("404-policy-blocked", lambda f: f.status == 404 and _has(f.text, _PROVIDER_POLICY_BLOCKED), R.provider_policy_blocked),
    Rule("404-model-not-found", lambda f: f.status == 404 and (_has(f.text, MODEL_NOT_FOUND_PATTERNS)
         or _model_missing_prefix(f)), R.model_not_found),
    Rule("404", _status_is(404), R.unknown),

    # 429, and the status-less limit wording that must read the same way.
    Rule("429-billing-code", lambda f: f.status == 429 and f.code in _BILLING_CODES, R.billing),
    Rule("429-overloaded", lambda f: f.status == 429 and _has(f.text, _OVERLOADED), R.overloaded),
    Rule("429-upstream", lambda f: f.status == 429 and _openrouter_upstream(f), R.upstream_rate_limit, context=_upstream_context),
    Rule("429-quota-wall", lambda f: f.status == 429 and not _transient_limit(f) and (_has(f.text, _LONG_QUOTA_WINDOW)
         or _quota_wall(f) and not _explicit_rate_limit(f)), R.billing),
    Rule("429", _status_is(429), R.rate_limit, context=lambda f: _reset_at(_reset_seconds(f))),

    Rule("402", _status_is(402), R.billing),
    Rule("408", _status_is(408), R.timeout),  # retry-safe; proxies send it when generation outruns the read window
    Rule("413", _status_is(413), R.payload_too_large),
    Rule("503-529", _status_is(503, 529), R.overloaded),
    Rule("4xx", lambda f: f.status is not None and 400 <= f.status < 500, R.format_error),
    Rule("5xx", lambda f: f.http, R.server_error),

    # Below here no HTTP status settled it (none, or outside 400-599).
    Rule("moa-adapter-shape", lambda f: f.provider_slug == "moa" and _has(str(f.error), _MOA_ADAPTER_SHAPE_BUGS),
         R.format_error, _STOP),
    Rule("moa-preset-missing", lambda f: "MoAPresetNotFoundError" in f.type_names, R.model_not_found, _STOP),
    Rule("invalid-provider-response", lambda f: "InvalidProviderResponseError" in f.type_names, R.incomplete_response),
    Rule("stream-request-validation", lambda f: f.code == PROVIDER_STREAM_NON_JSON_ERROR_CODE
         and "request validation failed:" in f.text, R.format_error),
    Rule("code-rate-limit", lambda f: f.code in ("resource_exhausted", "throttled", "rate_limit_exceeded"), R.rate_limit,
         Hints(rotate=True)),
    Rule("code-billing", lambda f: f.code in _BILLING_CODES, R.billing),
    Rule("code-model-not-found", lambda f: f.code in ("model_not_found", "model_not_available", "invalid_model"),
         R.model_not_found),
    Rule("code-overflow", lambda f: f.code in _OVERFLOW_CODES or f.code == "max_tokens_exceeded", R.context_overflow),
    Rule("code-memory-ceiling", lambda f: f.code in _MEMORY_CEILING_CODES, R.overloaded),
    Rule("code-invalid-encrypted", lambda f: f.code == "invalid_encrypted_content", R.invalid_encrypted_content),
    # Provider-native codes in a bare ``{"error": {"code": ...}}``, scoped so a coincidental name elsewhere stays unknown.
    Rule("code-server-error", lambda f: (f.family, f.code) in {("openai", "server_error"), ("gemini", "internal"),
                                                               ("anthropic", "api_error")}, R.server_error),
    Rule("code-unavailable", lambda f: (f.family, f.code) == ("gemini", "unavailable"), R.overloaded),
    Rule("code-deadline", lambda f: (f.family, f.code) == ("gemini", "deadline_exceeded"), R.timeout),
    Rule("code-anthropic-rate-limit", lambda f: (f.family, f.code) == ("anthropic", "rate_limit_error"), R.rate_limit),
    Rule("memory-ceiling-text", _says(_MEMORY_CEILING), R.overloaded),
    Rule("payload-too-large-text", _says(_PAYLOAD_TOO_LARGE), R.payload_too_large),
    Rule("role-alternation-text", _says(_ROLE_ALTERNATION), R.role_alternation),
    Rule("stream-render-error", _says(_STREAM_RENDER_ERROR), R.format_error),
    Rule("multimodal-tool-content-text", _says(_MULTIMODAL_TOOL_CONTENT), R.multimodal_tool_content_unsupported),
    Rule("image-corrupt-text", _says(_IMAGE_CORRUPT), R.image_corrupt),
    Rule("image-too-large-text", _says(_IMAGE_TOO_LARGE), R.image_too_large),
    Rule("byte-size-text", lambda f: _byte_size_limit(f.text), R.payload_too_large),
    Rule("long-quota-window", lambda f: _has(f.text, _LONG_QUOTA_WINDOW) and _transient_limit(f), R.rate_limit),
    Rule("long-quota-window-spent", _says(_LONG_QUOTA_WINDOW), R.billing),
    Rule("account-gates-model", lambda f: _account_gates_model(f.text), R.model_entitlement),
    # As on a 400: "Unsupported parameter: 'max_tokens'" contains an overflow word.
    Rule("request-validation-text", _says(_400_VALIDATION), R.unknown),
    # Limit wording: the 429 guard (throttle words outrank "limit exceeded"), then overflow wording.
    Rule("limit-rate-limit", lambda f: _has(f.text, _USAGE_LIMIT) and _explicit_rate_limit(f), R.rate_limit),
    Rule("limit-overflow", lambda f: _has(f.text, _USAGE_LIMIT) and _has(f.text, _CONTEXT_OVERFLOW)
         and not _has(f.text, _WALL_WORDS), R.context_overflow),
    Rule("limit-periodic", _periodic_limit, R.rate_limit),
    Rule("limit-spent", _says(_USAGE_LIMIT), R.billing),
    # Overload before limits so "overloaded" backs off instead of rotating.
    Rule("overloaded-text", _says(_OVERLOADED), R.overloaded),
    Rule("account-wall-text", _says(_ACCOUNT_WALL), R.billing, context=_unverified_billing),
    Rule("rate-limit-text", _says(_RATE_LIMIT), R.rate_limit),
    Rule("empty-response-text", _says(_EMPTY_RESPONSE), R.server_error),
    Rule("overflow-text", _says(_CONTEXT_OVERFLOW), R.context_overflow),
    Rule("auth-text", _says(_AUTH), R.auth),
    Rule("policy-blocked-text", _says(_PROVIDER_POLICY_BLOCKED), R.provider_policy_blocked),
    Rule("model-not-found-text", _says(MODEL_NOT_FOUND_PATTERNS), R.model_not_found),
    Rule("timeout-text", _says(_TIMEOUT_WORDING, _CONNECTION_WORDING), R.timeout),
    # Transport: certificates fail fast; a flaky handshake retries and never compresses.
    Rule("ssl-cert", _says(_SSL_CERT_VERIFY), R.ssl_cert_verification),
    Rule("ssl-transient", _says(_SSL_TRANSIENT), R.timeout),
    # A reasoning model's long thinking phase outlives gateway idle windows: never a phantom overflow.
    Rule("disconnect-reasoning-model", lambda f: _has(f.text, _SERVER_DISCONNECT) and not f.status and _reasoning_model(f),
         R.timeout),
    Rule("disconnect-large-session", lambda f: _has(f.text, _SERVER_DISCONNECT) and not f.status
         and f.large_session(0.6, 120000, 200), R.context_overflow),
    Rule("disconnect", lambda f: _has(f.text, _SERVER_DISCONNECT + _PREMATURE_CLOSE) and not f.status, R.timeout),
    # The stale-call circuit breaker: as unknown it would burn every retry instantly.
    Rule("stale-giveup", lambda f: f.type_name == "RuntimeError" and "consecutive stale attempts" in f.text
         and "aborting this call" in f.text, R.timeout, _STOP_FALLBACK),
    Rule("transport-type", lambda f: f.type_name in _TRANSPORT_TYPES or _has(f.type_name, _TRANSPORT_TYPE_MARKERS)
         or isinstance(f.error, OSError), R.timeout),
)


# ── Classification ────────────────────────────────────────────────────────────────────────────────

_HINT_KEYS = ("retryable", "should_compress", "should_rotate_credential", "should_fallback")


def _plugin_verdict(f: ErrorFacts) -> dict[str, Any] | None:
    """The first valid ``transform_api_error_classification`` plugin verdict. The hook dispatcher
    isolates callback failures; this guard covers import and dispatch only."""
    try:
        from hermes_cli.plugins import get_plugin_error_classification
        verdict = get_plugin_error_classification(
            provider=f.provider, model=f.model, status_code=f.status, error_type=f.type_name,
            error_code=f.code_raw, error_message=f.text, error_body=f.body, error=f.error,
            approx_tokens=f.approx_tokens, context_length=f.context_length, num_messages=f.num_messages)
    except Exception as exc:
        logger.debug("Plugin error classification unavailable: %s", exc)
        return None
    if verdict is not None:
        logger.info("API error classified by plugin hook: %s (provider=%s, status=%s)",
                    verdict["reason"].value, f.provider, f.status)
    return verdict


def _profile_verdict(f: ErrorFacts) -> dict[str, Any] | None:
    """The failing provider's own ``ProviderProfile.classify_api_error`` verdict: a model-provider plugin
    never enters the plugin hook lifecycle, so this is how it corrects a vendor-specific body."""
    if not f.provider_slug:
        return None
    try:
        from providers import get_provider_profile
        hook = getattr(get_provider_profile(f.provider_slug), "classify_api_error", None)
        if not callable(hook):
            return None
        result = hook(f.error, status_code=f.status, error_code=f.code_raw, message=f.text, body=f.body, model=f.model)
    except Exception as exc:
        logger.debug("Provider profile error classification failed for %s: %s", f.provider_slug, exc)
        return None
    reason = result.get("reason") if isinstance(result, dict) else None
    if isinstance(reason, str):
        try:
            reason = Reason(reason.strip().lower())
        except ValueError:
            return None
    if not isinstance(result, dict) or not isinstance(reason, Reason):
        return None
    hints = {k: bool(result[k]) for k in _HINT_KEYS if k in result}
    # A hook asking for fallback cascades like the built-in terminal verdicts (which pin retryable=False);
    # the rate-limit family stays retryable and reaches fallback after backoff.
    if hints.get("should_fallback") and "retryable" not in hints and reason not in RETRYABLE_CLIENT_REASONS:
        hints["retryable"] = False
    verdict: dict[str, Any] = {"reason": reason, **hints}
    if isinstance(result.get("error_context"), dict):
        verdict["error_context"] = result["error_context"]
    logger.info("API error classified by provider profile: %s (provider=%s, status=%s)", reason.value, f.provider, f.status)
    return verdict


def _shape(f: ErrorFacts, reason: Reason, hook: dict[str, Any] | None) -> dict[str, Any]:
    """Shape facts the recovery code reads beside the reason: ``transport`` (timeout | connection, also
    behind a 502), ``statusless_structured`` (an SSE error after HTTP 200), a hook's explicit vetoes
    (``hook_declines_rotation`` / ``hook_declines_fallback``), and for built-in verdicts
    ``quota_exhausted`` and ``route_rejects_model``."""
    extra: dict[str, Any] = {}
    if isinstance(f.error, TimeoutError) or "Timeout" in f.type_name or "timed out" in f.text:
        extra["transport"] = "timeout"
    elif reason is R.timeout and not f.status or _has(f.text, _SERVER_DISCONNECT + _PREMATURE_CLOSE + _CONNECTION_WORDING):
        extra["transport"] = "connection"
    body = f.raw_body if not f.carried_status else None
    err = body.get("error") if isinstance(body, dict) and "error" in body else body
    if isinstance(err, str) and err.strip() or isinstance(err, dict) and any(err.get(k) for k in ("type", "code", "message")):
        extra["statusless_structured"] = True
    if hook is not None:
        if hook.get("should_rotate_credential") is False:
            extra["hook_declines_rotation"] = True
        if hook.get("should_fallback") is False:
            extra["hook_declines_fallback"] = True
        return extra
    # An upstream's quota behind a healthy aggregator key, or quota words in a policy refusal, bench nothing.
    if (f.status in (None, 402, 403, 404, 429) and reason is not R.upstream_rate_limit
            and reason not in POLICY_REFUSAL_REASONS and _has(f.text, _QUOTA_WINDOW)):
        extra["quota_exhausted"] = True
    if (f.status in (None, 400) and reason in (R.format_error, R.unknown) and _has(f.text, _ROUTE_MODEL_REJECTION)
            and not _has(f.text, _WALL_WORDS)):
        extra["route_rejects_model"] = True
    return extra


def _off_route_host(f: ErrorFacts) -> str:
    """The contacted host when it is not the provider's own endpoint: an auth refusal from it reads as a
    credential sent to the wrong endpoint, not a bad key."""
    from hermes_cli.route_identity import provider_owns_route
    from utils import base_url_hostname
    host = base_url_hostname(f.base_url)
    return "" if not host or provider_owns_route(f.provider_slug, f.base_url) is True else host


def classify(error: BaseException, *, provider: str = "", model: str = "", approx_tokens: int = 0,
             context_length: int = 200000, num_messages: int = 0, base_url: str = "", api_key: Any = None) -> Classified:
    """Classify an API error. ``base_url`` is the route the call went to (the Nous free tier keys its
    dark-tier 403 on it); ``api_key`` only tells an anonymous request apart and never enters the result."""
    f = parse(error, provider=provider, model=model, approx_tokens=approx_tokens, context_length=context_length,
              num_messages=num_messages, base_url=base_url, api_key=api_key)
    hook = _plugin_verdict(f) or _profile_verdict(f)
    if hook is not None:
        reason = hook["reason"]
        hints = Hints(*(hook.get(k, d) for k, d in zip(_HINT_KEYS, (True, False, False, False))))
        context = hook.get("error_context") or {}
    else:
        rule = next((r for r in RULES if r.when(f)), None)
        reason = rule.reason if rule else R.unknown
        hints = rule.hints if rule and rule.hints else REASON_HINTS.get(reason, Hints())
        context = rule.context(f) if rule and rule.context else {}
        if rule and rule.log:
            logger.warning("%s (rule %s, provider=%s, messages=%s, tokens~%s)", rule.log, rule.name,
                           f.provider_slug or f.base_url or "?", f.num_messages, f.approx_tokens)
    if extra := _shape(f, reason, hook):
        context = {**context, **extra}
    candidate = next((m for m in _message_candidates(f.body) if isinstance(m, str) and m.strip()), None)
    message = (candidate.strip() if candidate else str(error))[:500]
    if reason in (R.auth, R.auth_permanent) and (host := _off_route_host(f)):
        message = f"{message} (endpoint: {host})"
    if hook is not None and "message" in hook:
        message = hook["message"]
    return Classified(reason, f.status, provider, model, message, context, hints.retryable, hints.compress,
                      hints.rotate, hints.fallback)


# ── The auxiliary ladder's decisions ──────────────────────────────────────────────────────────────
# Labels key the logs, unhealthy marks and candidate quarantine TTLs (agent/auxiliary_health.py).

AUTH_ERROR, PAYMENT_ERROR, MODEL_INCOMPATIBLE = "auth error", "payment error", "model incompatible with route"
MODEL_NOT_FOUND = "model not found"
# The request's own shape failed: another provider helps only once a parameter rung changed the request.
_REQUEST_SHAPE = frozenset(r for r, a in REASON_ACTIONS.items() if a in (Action.REPAIR, Action.COMPRESS))
_LABELS = {
    R.auth: AUTH_ERROR, R.auth_permanent: AUTH_ERROR, R.billing: PAYMENT_ERROR, R.rate_limit: "rate limit",
    R.upstream_rate_limit: "rate limit", R.model_not_found: MODEL_NOT_FOUND, R.model_entitlement: MODEL_INCOMPATIBLE,
    R.incomplete_response: "invalid provider response", R.overloaded: "provider overloaded",
    R.server_error: "server error", R.long_context_tier: "long context tier",
}
# The provider's own answer: a stream negotiation that ends this way is re-raised, not re-sent non-streaming.
_PROVIDER_REFUSALS = TRANSIENT_REASONS | {R.auth, R.auth_permanent, R.billing, R.rate_limit, R.upstream_rate_limit,
                                          R.provider_policy_blocked, R.ssl_cert_verification}


class Failure(NamedTuple):
    """A failed request, its verdict, whether a parameter rung's detector names the rejected field, and the
    client that sent it (whose pool and key a credential verdict is about)."""
    error: BaseException
    verdict: Classified
    rejects_parameter: bool = False
    client: Any = None


def classify_attempt(error: BaseException, provider: str | None, client: Any = None, model: Any = None,
                     base_url: str | None = "") -> Classified:
    """``classify`` on the backend, model, endpoint and credential ``client`` was sent to."""
    import httpx

    from agent.auxiliary_call_outcome import is_cancellation
    slug = str(provider or "").strip().lower()
    url, key = getattr(client, "base_url", None), getattr(client, "api_key", None)
    if is_cancellation(error):  # a cancelled task: no retry, no other provider
        return Classified(R.unknown, provider=slug, retryable=False, message=str(error), error_context={"interrupted": True})
    return classify(
        error, provider="" if slug == "auto" else slug, model=model if isinstance(model, str) else "",
        base_url=str(url) if isinstance(url, (str, httpx.URL)) and str(url) else str(base_url or ""),
        api_key=key if isinstance(key, str) else None)


def same_provider_retry(verdict: Classified) -> bool:
    return verdict.reason in TRANSIENT_REASONS and verdict.retryable


def auth_refresh(verdict: Classified) -> bool:
    return verdict.reason is R.auth and verdict.should_rotate_credential


def same_key_retry(verdict: Classified) -> bool:
    return verdict.reason is R.rate_limit and verdict.retryable and not verdict.error_context.get("quota_exhausted")


def resend_cannot_help(verdict: Classified) -> bool:
    """A policy or configuration refusal, or a cancellation, that no stripped field or stream flag repairs."""
    return (verdict.reason in POLICY_REFUSAL_REASONS or verdict.action is Action.ABORT
            or bool(verdict.error_context.get("interrupted")))


def benches_provider(verdict: Classified) -> bool:
    return verdict.reason is R.billing or bool(verdict.error_context.get("quota_exhausted"))


def fallback_label(failure: Failure, *, rung_spent: bool = False) -> str | None:
    """Why another provider should take this request, or None when the failure would follow it anywhere.
    ``rung_spent``: a parameter rung already changed the request and it still failed."""
    verdict = failure.verdict
    reason, context = verdict.reason, verdict.error_context
    structured = "structured provider error" if context.get("statusless_structured") else None
    if context.get("hook_declines_fallback"):
        return None
    if benches_provider(verdict):
        return PAYMENT_ERROR
    if reason is R.timeout:
        return "connection error" if context.get("transport") == "connection" else "request timed out"
    if reason in _LABELS:
        return _LABELS[reason]
    # A safety refusal is of the content itself: every provider would get the same request.
    if reason is R.content_policy_blocked or not (verdict.retryable or verdict.should_fallback):
        return None
    if failure.rejects_parameter or reason in _REQUEST_SHAPE and not context.get("route_rejects_model"):
        if rung_spent:
            return MODEL_INCOMPATIBLE
        return None if failure.rejects_parameter else structured
    if context.get("route_rejects_model"):
        return MODEL_INCOMPATIBLE
    return reason.value.replace("_", " ") if verdict.should_fallback else structured


def ladder_accepts(failure: Failure, *, rung_spent: bool = False) -> bool:
    """A later rung (credential rotation, provider fallback) acts on this failure; else it re-raises."""
    return failure.verdict.should_rotate_credential or fallback_label(failure, rung_spent=rung_spent) is not None


def stream_negotiation_reraises(verdict: Classified) -> bool:
    """A failed stream negotiation that is the provider's answer (or a certificate no stream flag repairs)."""
    return (verdict.reason in _PROVIDER_REFUSALS or verdict.status_code == 429 or benches_provider(verdict)
            or "welcome_refusal" in verdict.error_context or resend_cannot_help(verdict))
