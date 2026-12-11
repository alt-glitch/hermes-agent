"""Why a model call failed (`Reason`) and what to do about it (`Action`), from one table.

`classify` reads a failure once: a structured error code first (OpenAI `error.code`, Anthropic
`error.type`), then the provider's wording (`errors.toml`, ordered rules), then the HTTP status
alone. It is total and deterministic: every input yields one reason, the same input the same one.
`REASON_LADDERS` says what to try, in order; the caller skips a step it cannot take (no other key
to rotate to, no fallback configured).
"""
from __future__ import annotations

import enum
import functools
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.model.types import Route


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
    plugin_unavailable = "plugin_unavailable"  # a plugin provider's code could not be loaded or keeps hanging
    unknown = "unknown"


class Action(enum.Enum):
    RETRY = "retry"          # the same request again, after a backoff (or the server's retry-after)
    REFRESH = "refresh"      # renew the OAuth access token, then retry
    ROTATE = "rotate"        # the next key in the provider's pool
    COMPRESS = "compress"    # compact the conversation, then retry
    REPAIR = "repair"        # reshape the request (strip what the route rejected), then retry once
    FALLBACK = "fallback"    # the next route in the fallback chain
    ABORT = "abort"          # stop and tell the user


R, A = Reason, Action
_TRANSIENT = (A.RETRY, A.FALLBACK)
_REPAIR = (A.REPAIR, A.FALLBACK)
_ELSEWHERE = (A.FALLBACK, A.ABORT)
REASON_LADDERS: Mapping[Reason, tuple[Action, ...]] = MappingProxyType({
    **dict.fromkeys((R.timeout, R.overloaded, R.server_error, R.unknown, R.incomplete_response), _TRANSIENT),
    R.rate_limit: (A.RETRY, A.ROTATE, A.FALLBACK),
    R.upstream_rate_limit: (A.FALLBACK, A.RETRY),
    R.auth: (A.REFRESH, A.ROTATE, A.FALLBACK, A.ABORT),
    **dict.fromkeys((R.billing, R.model_entitlement), (A.ROTATE, A.FALLBACK, A.ABORT)),
    **dict.fromkeys((R.context_overflow, R.payload_too_large, R.long_context_tier), (A.COMPRESS, A.ABORT)),
    **dict.fromkeys((R.format_error, R.role_alternation, R.image_too_large, R.image_corrupt,
                     R.multimodal_tool_content_unsupported, R.invalid_encrypted_content, R.reasoning_mandatory,
                     R.thinking_signature, R.oauth_long_context_beta_forbidden, R.llama_cpp_grammar_pattern), _REPAIR),
    **dict.fromkeys((R.upstream_blocked, R.region_blocked, R.model_not_found, R.provider_policy_blocked,
                     R.content_policy_blocked, R.guardrail_blocked, R.ssl_cert_verification, R.auth_permanent,
                     R.plugin_unavailable),
                    _ELSEWHERE),
    **dict.fromkeys((R.data_policy_denied, R.reasoning_configuration), (A.ABORT,)),
})
# The steps `recovery.Caller` takes; every other step of a ladder is the caller's caller's (the agent).
CALLER_STEPS = frozenset({A.RETRY, A.REFRESH, A.ROTATE, A.REPAIR, A.FALLBACK})
REASON_ACTIONS: Mapping[Reason, Action] = MappingProxyType(
    {reason: ladder[0] for reason, ladder in REASON_LADDERS.items()})


@dataclass(frozen=True, slots=True)
class Classified:
    reason: Reason
    status: int | None = None
    message: str = ""
    retry_after: float | None = None
    # False when the provider says the next provider must not be tried (a subscription's plan limit: the
    # next one in the chain may bill per token). Set by a plugin transport (`ProviderError(fallback=False)`).
    fallback: bool = True

    @property
    def action(self) -> Action:
        return REASON_ACTIONS[self.reason]

    @property
    def ladder(self) -> tuple[Action, ...]:
        return REASON_LADDERS[self.reason]


class ModelError(Exception):
    """A failed model call, already classified. Raised by a recovering call (`Caller.complete`) it
    also says how many attempts were made and on which route the last one ran."""

    def __init__(self, classified: Classified, *, attempts: int = 1, route: Route | None = None,
                 stage: str = "") -> None:
        super().__init__(classified.message or classified.reason.value)
        self.classified = classified
        self.attempts = attempts
        self.route = route
        # Where a transport failure struck: "connect" (no socket), "request" (no answer yet),
        # "stream" (the answer had begun); "" for an answer the provider gave.
        self.stage = stage
        self.text = ""                           # stream: the visible text that arrived before it
        self.tools: tuple[str, ...] = ()         # stream: the calls it was writing


@dataclass(frozen=True, slots=True)
class _Rule:
    reason: Reason
    phrases: tuple[str, ...]
    statuses: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class _Table:
    codes: Mapping[str, Reason]
    rules: tuple[_Rule, ...]


@functools.cache
def _table() -> _Table:
    data = tomllib.loads(resources.files("hermes.model").joinpath("errors.toml").read_text(encoding="utf-8"))
    codes = MappingProxyType({code.lower(): Reason(reason) for code, reason in data["codes"].items()})
    rules = tuple(_Rule(Reason(rule["reason"]), tuple(p.lower() for p in rule["phrases"]),
                        frozenset(rule.get("statuses", ()))) for rule in data["rule"])
    return _Table(codes, rules)


_STATUS: Mapping[int, Reason] = MappingProxyType({
    401: R.auth, 403: R.auth, 402: R.billing, 404: R.model_not_found, 408: R.timeout, 409: R.server_error,
    413: R.payload_too_large, 422: R.format_error, 429: R.rate_limit, 500: R.server_error, 502: R.server_error,
    503: R.overloaded, 504: R.timeout, 529: R.overloaded,
})


def classify(status: int | None, message: str = "", retry_after: float | None = None, *, code: str = ""
             ) -> Classified:
    """`status` None means the request never got an HTTP answer, or the stream broke after it began."""
    table = _table()
    reason = table.codes.get(code.strip().lower()) if code else None
    lowered = message.lower()
    if reason is None:
        reason = next((rule.reason for rule in table.rules
                       if (status is None or not rule.statuses or status in rule.statuses)
                       and any(phrase in lowered for phrase in rule.phrases)), None)
    if reason is None:
        if status is None:
            reason = R.timeout
        elif status == 400:
            reason = R.format_error
        else:
            reason = _STATUS.get(status, R.server_error if status >= 500 else R.unknown)
    return Classified(reason, status, message, retry_after)
