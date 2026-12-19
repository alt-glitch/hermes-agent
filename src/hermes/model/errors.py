"""Why a model call failed (`Reason`) and what to do about it (`Action`), from one table.

`classify` reads a failure once: a structured error code first (OpenAI `error.code`, Anthropic
`error.type`), then the provider's wording (`errors.toml`, ordered rules), then the HTTP status
alone. It is total and deterministic: every input yields one reason, the same input the same one.
`REASON_LADDERS` says what to try, in order; the caller skips a step it cannot take (no other key
to rotate to, no fallback configured).

`limit_resets_at` reads when a refused limit lifts, as `main` does
(`agent_runtime_helpers.extract_api_error_context`, `provider_error_resets.py`): the body's own
window first (`resets_at`/`reset_at`, Codex's `resets_in_seconds`, an aggregator's copied
`x-ratelimit-reset`), then `Retry-After`, then the reset headers (`x-ratelimit-reset`, Anthropic's
plan window and per-bucket resets, OpenAI's durations), then the provider's words ("resets in 4
hours", "try again at 3:00 PM").
"""

import datetime
import enum
import functools
import math
import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from importlib import resources
from types import MappingProxyType
from typing import TYPE_CHECKING

from hermes.core.units import EpochSeconds, Seconds, UnitError, epoch_seconds, seconds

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
    """A failure as classified. `retry_after` is the wait in seconds the provider asked for
    (`Retry-After`); `resets_at` the instant (epoch seconds) it says the refused limit lifts, from
    any source; `window_at` the same instant when the refusal itself named it (a 429's body, its
    `Retry-After`, its words), which is what the failure text calls the usage window; `code` its
    structured error code (`error.code`/`type`), which `main` keeps on a benched key."""

    reason: Reason
    status: int | None = None
    message: str = ""
    retry_after: Seconds | None = None
    code: str = ""
    resets_at: EpochSeconds | None = None
    window_at: EpochSeconds | None = None
    # False when the provider says the next provider must not be tried (a subscription's plan limit: the
    # next one in the chain may bill per token). Set by a plugin transport (`ProviderError(fallback=False)`).
    fallback: bool = True
    # The window named by a rejected Claude plan. Some apply to the entire login.
    plan_window: str = ""
    # Nous refused this model until the plan allowance resets. A paid fallback needs user action.
    usage_window: bool = False
    # The provider's own account of the failure, shown after "Provider said:" as written (a plugin transport's
    # `ProviderError(as_is=True)`: `main` showed a GeminiAPIError's one-liner whole, api_error_summary.py:211).
    said: str = ""

    @property
    def account_window(self) -> bool:
        return self.plan_window in ACCOUNT_WINDOWS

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
    also: tuple[str, ...] = ()           # when given, one of these must be found too

    def matches(self, status: int | None, lowered: str) -> bool:
        # A year-long plan exclusion requires a real response from the provider.
        if status is None and self.reason is R.model_entitlement:
            return False
        return (status is None or not self.statuses or status in self.statuses) \
            and any(p in lowered for p in self.phrases) and (not self.also or any(p in lowered for p in self.also))


@dataclass(frozen=True, slots=True)
class _Table:
    codes: Mapping[str, Reason]
    rules: tuple[_Rule, ...]
    allowance: Mapping[str, tuple[str, ...]]


@functools.cache
def _table() -> _Table:
    data = tomllib.loads(resources.files("hermes.model").joinpath("errors.toml").read_text(encoding="utf-8"))
    codes = MappingProxyType({code.lower(): Reason(reason) for code, reason in data["codes"].items()})
    rules = tuple(_Rule(Reason(rule["reason"]), tuple(p.lower() for p in rule["phrases"]),
                        frozenset(rule.get("statuses", ())), tuple(p.lower() for p in rule.get("also", ())))
                  for rule in data["rule"])
    allowance = MappingProxyType({k: tuple(p.lower() for p in v) for k, v in data["allowance"].items()})
    return _Table(codes, rules, allowance)


def spends_allowance(text: str, *, strict: bool = False) -> bool:
    """Whether a refusal's code and words say an allowance is spent, not a momentary throttle.
    *strict*: only the words that make a first 429 leave the key at once (a plan's usage limit)."""
    words, table = text.lower(), _table().allowance
    if strict:
        return any(p in words for p in table["spent_now"])
    if not words.strip() or any(p in words for p in table["overloaded"]):
        return False
    if any(p in words for p in table["walls"]):
        return True
    return any(p in words for p in table["usage"]) and not any(p in words for p in table["throttle"])


_STATUS: Mapping[int, Reason] = MappingProxyType({
    401: R.auth, 403: R.auth, 402: R.billing, 408: R.timeout, 409: R.server_error,
    413: R.payload_too_large, 422: R.format_error, 429: R.rate_limit, 500: R.server_error, 502: R.server_error,
    503: R.overloaded, 504: R.timeout, 529: R.overloaded,
})


def classify(status: int | None, message: str = "", retry_after: Seconds | None = None, *, code: str = "",
             resets_at: EpochSeconds | None = None, window_at: EpochSeconds | None = None,
             plan_window: str = "") -> Classified:
    """`status` None means the request never got an HTTP answer, or the stream broke after it began."""
    table = _table()
    reason = table.codes.get(code.strip().lower()) if code else None
    lowered = message.lower()
    if reason is None:
        reason = next((rule.reason for rule in table.rules if rule.matches(status, lowered)), None)
    if reason is None:
        if status is None:
            reason = R.timeout
        elif status == 400:
            reason = R.format_error
        else:
            reason = _STATUS.get(status, R.server_error if status >= 500 else R.unknown)
    return Classified(reason, status, message, retry_after, code.strip(), resets_at, window_at, plan_window=plan_window)


# When a refused limit lifts ------------------------------------------------------------------------

_VENDOR_RESETS = ("x-ratelimit-reset-requests", "x-ratelimit-reset-tokens", "anthropic-ratelimit-requests-reset",
                  "anthropic-ratelimit-tokens-reset")
_PLAN_RESETS = ("anthropic-ratelimit-unified-5h-reset", "anthropic-ratelimit-unified-7d-reset")
_PLAN_STATUS = "anthropic-ratelimit-unified-status"
ACCOUNT_WINDOWS = frozenset({"five_hour", "seven_day"})


def rejected_window(headers: Mapping[str, str]) -> str:
    if headers.get(_PLAN_STATUS, "").strip().lower() == "rejected":
        return headers.get("anthropic-ratelimit-unified-representative-claim", "").strip().lower()
    return ""


def instant(value: object) -> EpochSeconds | None:
    """An instant as providers write one: epoch seconds, epoch milliseconds, or ISO 8601."""
    if isinstance(value, bool) or value is None:
        return None
    number = _finite(value)
    if number is None and isinstance(value, str):
        try:
            number = datetime.datetime.fromisoformat(value.strip()).timestamp()
        except (ValueError, OverflowError):
            return None
    elif number is None or number <= 0:
        return None
    else:
        number = number / 1000 if number > 1e12 else number
    try:
        return epoch_seconds(number)
    except UnitError:
        return None


def _finite(value: object) -> float | None:
    """A number written as a number or as text, if it is finite (`inf`, `1e400`, a 400-digit integer
    are not: a wait that long is no wait at all)."""
    try:
        number = float(value) if isinstance(value, int | float | str) and not isinstance(value, bool) else None
    except (ValueError, OverflowError):
        return None
    return number if number is not None and math.isfinite(number) else None


def wait_seconds(value: object, now: EpochSeconds) -> Seconds | None:
    """A `Retry-After` value: seconds, or an HTTP date (seconds until then); never below zero."""
    if isinstance(value, bool) or value is None:
        return None
    if (number := _finite(value)) is not None:
        return seconds(max(0.0, number))
    if not isinstance(value, str) or _looks_numeric(value):
        return None
    try:
        when = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=datetime.UTC)
    return seconds(max(0.0, when.timestamp() - now))


def _looks_numeric(text: str) -> bool:
    try:
        float(text)
    except (ValueError, OverflowError):
        return False
    return True


def _duration(text: str) -> Seconds | None:
    """OpenAI's reset durations: `6m0s`, `1.5s`, `20ms`, `1h2m3s`, or a bare number of seconds."""
    text = text.strip().lower()
    if _looks_numeric(text):
        return _wait(_finite(text))
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    scale = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    return _wait(_finite(sum(float(n) * scale[u] for n, u in parts)))


def _wait(number: float | None) -> Seconds | None:
    return seconds(number) if number is not None else None


def limit_resets_at(headers: Mapping[str, str], body: object, message: str, now: EpochSeconds) -> EpochSeconds | None:
    """The instant the provider names for its refused limit to lift, or None. *headers* are keyed in
    lower case; *body* is the parsed error body (or None)."""
    # A short Retry-After times one request, not the end of an account-wide plan window.
    if rejected_window(headers) in ACCOUNT_WINDOWS:
        reset = instant(headers.get("anthropic-ratelimit-unified-reset"))
        if reset is not None and reset > now:
            return reset
    payload = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else body
    payload = payload if isinstance(payload, dict) else {}
    named = next((payload[k] for k in ("resets_at", "reset_at") if payload.get(k) not in (None, "")), None)
    if named is not None:
        return instant(named) or _from_words(message, now)
    if isinstance(left := payload.get("resets_in_seconds"), int | float) and not isinstance(left, bool):
        return _later(now, _wait(_finite(left)))
    metadata = payload.get("metadata")
    copied = metadata.get("headers") if isinstance(metadata, dict) else None
    if isinstance(copied, dict):
        found = next((v for k, v in copied.items() if str(k).lower() == "x-ratelimit-reset"), None)
        if (at := instant(found)) is not None:
            return at
    holders = [payload] + ([body] if isinstance(body, dict) and body is not payload else [])
    for value in (headers.get("retry-after"), *(h.get("retry_after") for h in holders)):
        if (wait := wait_seconds(value, now)) is not None:
            return _later(now, wait)
    if headers.get("x-ratelimit-reset"):
        return instant(headers["x-ratelimit-reset"]) or _from_words(message, now)
    rejected = headers.get(_PLAN_STATUS, "").strip().lower() in ("rejected", "blocked")
    if rejected and (at := instant(headers.get("anthropic-ratelimit-unified-reset"))) is not None:
        return at
    for name in _VENDOR_RESETS:
        value = headers.get(name, "").strip()
        wait = _duration(value) if value else None
        if wait is None and value and (at := instant(value)) is not None:
            wait = seconds(at - now)
        if wait is not None and wait > 0:
            return _later(now, wait)
    if rejected:
        windows = [at for name in _PLAN_RESETS if (at := instant(headers.get(name))) is not None and at > now]
        if windows:
            return min(windows)
    return _from_words(message, now)


# The provider's own words for when a limit lifts, most explicit first: an explicit "retry after N
# seconds" names the throttle inside a longer window, so it wins over "resets in 8 hours".
_UNIT = r"(?![a-z])"
_LEAD = r"(?:resets?|try\s+again|retry|available(?:\s+again)?)"
_IN = re.compile(_LEAD + r"\s+(?:in|after)\s+"
                 + "".join(rf"(?:(\d+(?:\.\d+)?)\s*(?:{units}){_UNIT}\s*,?\s*)?" for units in (
                     "d|day|days", "h|hr|hrs|hour|hours", "m|min|mins|minute|minutes", "s|sec|secs|second|seconds"))
                 + rf"(?:(\d+(?:\.\d+)?)\s*(?:ms|msec|milliseconds){_UNIT})?", re.IGNORECASE)
_AT = re.compile(_LEAD + r"\s+(?:at|on)\s+(?:(\d{4}-\d{2}-\d{2}[t ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
                 r"(?:z|[+-]\d{2}:?\d{2})?)|(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
                 r"(?:\s*\(?(utc|gmt|z)\)?)?)(?![\d:])", re.IGNORECASE)
_QUOTA_DELAY = re.compile(r"quotaResetDelay[:\s\"]+(\d+(?:\.\d+)?)(ms|s)", re.IGNORECASE)
_RETRY_SECONDS = re.compile(r"retry\s+(?:after\s+)?(\d+(?:\.\d+)?)\s*(?:sec|secs|seconds|s\b)", re.IGNORECASE)
_SECONDS_FIELD = re.compile(r"resets_in_seconds\W{1,4}(\d+(?:\.\d+)?)", re.IGNORECASE)


def _later(now: EpochSeconds, wait: Seconds | None) -> EpochSeconds | None:
    """*now* plus a wait, if both make an instant (a wait of a million years is no reset at all)."""
    if wait is None:
        return None
    try:
        return epoch_seconds(now + wait)
    except UnitError:
        return None


def _in_words(match: re.Match[str]) -> Seconds | None:
    if not any(match.groups()):
        return None
    days, hours, minutes, secs, millis = (float(g or 0) for g in match.groups())
    return _wait(_finite(days * 86400 + hours * 3600 + minutes * 60 + secs + millis / 1000))


def _at_words(match: re.Match[str], now: EpochSeconds) -> Seconds | None:
    """Seconds until a stated instant; a bare clock time is its next occurrence (UTC when said,
    else this machine's local time); a bare number with neither minutes nor am/pm is not a time."""
    iso, hour, minute, meridiem, utc = match.groups()
    current = datetime.datetime.fromtimestamp(now, datetime.UTC)
    if iso:
        try:
            when = datetime.datetime.fromisoformat(iso.upper().replace(" ", "T"))
        except ValueError:
            return None
        return seconds(max(0.0, (when if when.tzinfo else when.astimezone()).timestamp() - now))
    if minute is None and meridiem is None:
        return None
    value = int(hour)
    if meridiem:
        if not 1 <= value <= 12:
            return None
        value = value % 12 + (12 if meridiem.lower().startswith("p") else 0)
    if value > 23 or int(minute or 0) > 59:
        return None
    local = current if utc else current.astimezone()
    when = local.replace(hour=value, minute=int(minute or 0), second=0, microsecond=0)
    if when <= local:
        when += datetime.timedelta(days=1)
    return seconds((when - local).total_seconds())


def _from_words(message: str, now: EpochSeconds) -> EpochSeconds | None:
    if not message:
        return None
    readers: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], Seconds | None]], ...] = (
        (_QUOTA_DELAY, lambda m: _wait(_finite(float(m.group(1)) / (1000 if m.group(2).lower() == "ms" else 1)))),
        (_RETRY_SECONDS, lambda m: _wait(_finite(m.group(1)))), (_SECONDS_FIELD, lambda m: _wait(_finite(m.group(1)))),
        (_IN, _in_words), (_AT, lambda m: _at_words(m, now)))
    for pattern, wait_of in readers:
        for match in pattern.finditer(message):
            if (wait := wait_of(match)) is not None:
                return _later(now, wait)
    return None
