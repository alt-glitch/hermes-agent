"""Why a model call failed (`Reason`) and the first recovery step for it (`Action`).

One table maps a reason to its action, for the main loop and auxiliary calls alike. `classify`
is ordered: transport failure, then HTTP status, then wording. This slice carries the status
rules and the overflow wording; the full wording table (`providers/errors.py` in the old tree,
checked against a 791-case corpus) moves in behind the same `classify` signature.
"""
from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass


class Reason(enum.Enum):
    auth = "auth"
    auth_permanent = "auth_permanent"
    billing = "billing"
    rate_limit = "rate_limit"
    upstream_rate_limit = "upstream_rate_limit"
    upstream_blocked = "upstream_blocked"
    region_blocked = "region_blocked"
    overloaded = "overloaded"
    server_error = "server_error"
    timeout = "timeout"
    ssl_cert_verification = "ssl_cert_verification"
    context_overflow = "context_overflow"
    payload_too_large = "payload_too_large"
    image_too_large = "image_too_large"
    image_corrupt = "image_corrupt"
    model_not_found = "model_not_found"
    provider_policy_blocked = "provider_policy_blocked"
    data_policy_denied = "data_policy_denied"
    content_policy_blocked = "content_policy_blocked"
    guardrail_blocked = "guardrail_blocked"
    model_entitlement = "model_entitlement"
    incomplete_response = "incomplete_response"
    format_error = "format_error"
    role_alternation = "role_alternation"
    invalid_encrypted_content = "invalid_encrypted_content"
    multimodal_tool_content_unsupported = "multimodal_tool_content_unsupported"
    reasoning_mandatory = "reasoning_mandatory"
    reasoning_configuration = "reasoning_configuration"
    thinking_signature = "thinking_signature"
    long_context_tier = "long_context_tier"
    oauth_long_context_beta_forbidden = "oauth_long_context_beta_forbidden"
    llama_cpp_grammar_pattern = "llama_cpp_grammar_pattern"
    unknown = "unknown"


class Action(enum.Enum):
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
    **dict.fromkeys((R.format_error, R.role_alternation, R.image_too_large, R.image_corrupt,
                     R.multimodal_tool_content_unsupported, R.invalid_encrypted_content, R.reasoning_mandatory,
                     R.thinking_signature, R.oauth_long_context_beta_forbidden, R.llama_cpp_grammar_pattern),
                    Action.REPAIR),
    **dict.fromkeys((R.upstream_rate_limit, R.upstream_blocked, R.region_blocked, R.model_not_found,
                     R.provider_policy_blocked, R.content_policy_blocked, R.guardrail_blocked,
                     R.ssl_cert_verification, R.incomplete_response, R.auth_permanent), Action.FALLBACK),
    **dict.fromkeys((R.data_policy_denied, R.reasoning_configuration), Action.ABORT),
}


@dataclass(frozen=True, slots=True)
class Classified:
    reason: Reason
    status: int | None = None
    message: str = ""
    retry_after: float | None = None

    @property
    def action(self) -> Action:
        return REASON_ACTIONS[self.reason]


class ModelError(Exception):
    """A failed model call, already classified."""

    def __init__(self, classified: Classified) -> None:
        super().__init__(classified.message or classified.reason.value)
        self.classified = classified


_STATUS: Mapping[int, Reason] = {
    401: R.auth, 403: R.auth, 402: R.billing, 404: R.model_not_found, 408: R.timeout, 413: R.payload_too_large,
    429: R.rate_limit, 500: R.server_error, 502: R.server_error, 503: R.overloaded, 504: R.timeout,
    529: R.overloaded,
}
_OVERFLOW_WORDS = ("context length", "context_length", "maximum context", "too many tokens", "prompt is too long",
                   "context window", "reduce the length")


def classify(status: int | None, message: str = "", retry_after: float | None = None) -> Classified:
    """`status` None means the request never got an HTTP answer (connect or read failure)."""
    if status is None:
        reason = R.ssl_cert_verification if "certificate verify failed" in message.lower() else R.timeout
    elif status in (400, 413) and any(word in message.lower() for word in _OVERFLOW_WORDS):
        reason = R.context_overflow
    elif status == 400:
        reason = R.format_error
    else:
        reason = _STATUS.get(status, R.server_error if status >= 500 else R.unknown)
    return Classified(reason, status, message, retry_after)
