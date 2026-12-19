"""One conversation's way to the model, and the recovery steps of the error ladder that are the
model layer's: wait (the provider's `Retry-After`, else a jittered backoff), refresh an OAuth grant,
rotate to the next key in the provider's pool, and fall back along the configured chain.

Who owns which step of `errors.REASON_LADDERS` (the agent's plan has the same table):

| Step | Owner | Where |
|---|---|---|
| RETRY | model | `Caller`: backoff, `Retry-After`, the post-exhaustion recovery cycles, the 5xx probe |
| REFRESH | model | `Caller`: `credentials.refresh` with the token that was refused |
| ROTATE | model | `Caller`: `Pool.mark` then the next usable row for the same endpoint |
| REPAIR | model | `wire.repair` reshapes the request; `Caller` resends it once per reason |
| FALLBACK | model | `Caller`: the next route of `fallback_chain`, the primary again at a later turn |
| COMPRESS | agent | a `ModelError` whose ladder holds COMPRESS reaches the agent at once |
| ABORT | agent | the agent ends the turn with `failure_text(error)` |

The order is `main`'s: pool rotation first, then a repair, then the login's refresh; then the
attempt is counted and an eager fallback considered (a rate limit or spent credit the pool cannot
absorb, a transport failure on its second attempt, a refused login once); a reason that is not
retryable falls back or ends; a retryable one waits and resends until `max_retries`, then falls
back, then (transient outages only) waits out the recovery cycles.

The active route is one frozen `Route` replaced whole on every rotation, refresh and switch
(AC12): no request can carry one route's key to another route's endpoint.
"""

import dataclasses
import math
import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from hermes.core import units
from hermes.core.units import Seconds
from hermes.model import client, wire
from hermes.model.cancel import Cancel, Stop, StopIssuer
from hermes.model.credentials import (
    SPECS,
    AuthStore,
    Binding,
    Credential,
    CredentialKind,
    Failure,
    GrantRef,
    GrantState,
    Pool,
    PoolRow,
    Post,
    RefreshError,
    RowStatus,
    Strategy,
    grant,
    query,
    refresh,
    seed,
    urllib_post,
)
from hermes.model.credentials.login import nous
from hermes.model.credentials.oauth import POOL_REFRESH_FAILURE
from hermes.model.errors import Classified, ModelError, Reason, spends_allowance
from hermes.model.pictures import Fitter, PictureLimit
from hermes.model.provider_table import Catalog
from hermes.model.routing import RouteError, RouteRequest, fallback_ready, resolve
from hermes.model.types import ApiMode, AssistantTurn, ChatRequest, Delta, Finish, Route, Secret, TextDelta

R = Reason
RATE_LIMIT_REASONS = frozenset({R.rate_limit, R.billing, R.upstream_rate_limit})
TRANSPORT_REASONS = frozenset({R.timeout, R.overloaded})
TRANSIENT_REASONS = frozenset({R.timeout, R.overloaded, R.server_error})
COMPRESS_REASONS = frozenset({R.context_overflow, R.payload_too_large, R.long_context_tier})
# Retried with backoff although not retryable as such: their fallback runs after the backoff budget.
RETRYABLE_CLIENT_REASONS = COMPRESS_REASONS | {R.rate_limit, R.upstream_rate_limit, R.overloaded, R.thinking_signature}
RETRYABLE_REASONS = TRANSIENT_REASONS | {R.rate_limit, R.upstream_rate_limit, R.unknown, R.incomplete_response}
AUTH_REASONS = frozenset({R.auth, R.auth_permanent})
FALLBACK_REASONS = frozenset(R) - {R.data_policy_denied, R.reasoning_configuration} - COMPRESS_REASONS

RETRY_AFTER_CAP = 600.0          # a provider's cooldown longer than this is not believed
CYCLE_RETRY_AFTER_CAP = 120.0    # ... within a recovery cycle
CYCLE_BASE, CYCLE_CAP = 15.0, 60.0
PROBE_WINDOW = 60.0              # one non-streamed probe per minute after a 5xx kills a stream
CHAIN_EXHAUSTED_COOLDOWN = 5.0
LIVE_WAIT_CAP = 60.0             # a reset further out than this is not waited for on a key with idle siblings
STREAM_RETRIES = 2               # `HERMES_STREAM_RETRIES`: reopenings of a broken stream per attempt
STREAM_RETRY_BASE, STREAM_RETRY_CAP = 1.0, 4.0
MID_CALL_MARK = "\n\n⚠ Connection dropped mid tool-call; reconnecting…\n\n"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """`agent.api_max_retries` (attempts per call) and `agent.auto_recovery_cycles` (waits after the
    attempts and the fallback chain are spent, for transient outages only)."""

    max_retries: int = 3
    recovery_cycles: int = 5

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> RetryPolicy:
        agent = config.get("agent")
        agent = agent if isinstance(agent, Mapping) else {}
        return cls(max(_int(agent.get("api_max_retries"), 3), 1), max(_int(agent.get("auto_recovery_cycles"), 5), 0))


def _int(value: Any, default: int) -> int:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else default
    except (TypeError, ValueError):
        return default


def _kind(error: ModelError) -> str:
    return _kind_of(error.stage, error.classified.message)


def _kind_of(stage: str, message: str) -> str:
    """The failure as `main`'s HTTP client names it in its status lines."""
    if stage == "stream":
        return "EmptyStreamError" if message.startswith("Provider returned an empty stream") else "ReadError"
    return "APITimeoutError" if message == "Request timed out." else "APIConnectionError"


def doubling(base: float, exponent: int, cap: float) -> float:
    """`min(base * 2^exponent, cap)`, never computing a power too large to represent: `main`'s guard
    (`agent/retry_utils.py` `jittered_backoff`, since e1befe5077) takes the cap from exponent 63 on."""
    return cap if exponent >= 63 or base <= 0 else min(base * 2 ** max(exponent, 0), cap)


def backoff(attempt: int, rng: random.Random, *, base: float = 2.0, cap: float = 60.0, jitter: float = 0.5) -> float:
    """`min(base * 2^(attempt-1), cap)` plus up to `jitter` of itself; `attempt` counts from 1."""
    delay = doubling(base, attempt - 1, cap)
    return delay + rng.uniform(0, jitter * delay)


# What the user may be shown --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Waiting:
    """A wait before the next attempt. `cycle` > 0: a recovery cycle after the attempts were spent
    (shown at once); otherwise an ordinary backoff (`main` shows these only if the turn fails)."""

    reason: Reason
    delay: float
    attempt: int
    attempts: int
    cycle: int = 0
    cycles: int = 0

    def text(self, stop_hint: str = "") -> str:
        if self.cycle:
            line = (f"⏳ Provider temporarily unavailable — retrying automatically in {self.delay:.0f}s "
                    f"(cycle {self.cycle}/{self.cycles})")
            return f"{line}; {stop_hint}" if stop_hint else line
        if self.reason in (R.rate_limit, R.upstream_rate_limit):
            return f"⏱️ Rate limited. Waiting {self.delay:.1f}s (attempt {self.attempt + 1}/{self.attempts})..."
        return f"⏳ Retrying in {self.delay:.1f}s (attempt {self.attempt}/{self.attempts})..."


@dataclass(frozen=True, slots=True)
class Dropped(Waiting):
    """The stream broke before any text was shown and is opened again (`main`'s in-stream retry,
    shown only if the turn fails, as a backoff is)."""

    provider: str = ""
    kind: str = ""                     # the failure's name, as `main`'s client names it
    after: float = 0.0                 # seconds into the attempt

    def text(self, stop_hint: str = "") -> str:
        return (f"⚠️ {self.provider or 'provider'} stream drop ({self.kind}) after {self.after:.1f}s "
                f"— attempt {self.attempt}/{self.attempts} dropped, reconnecting")


@dataclass(frozen=True, slots=True)
class Rebuilt:
    """The attempts on a transport failure are spent: a fresh connection and one more round of
    attempts on the primary, after a short wait (`main`'s primary transport recovery)."""

    provider: str
    kind: str
    delay: float

    def text(self) -> str:
        return (f"🔁 Transient {self.kind} on {self.provider} — rebuilt client, waiting {self.delay:.0f}s "
                "before one last primary attempt.")


@dataclass(frozen=True, slots=True)
class Rotated:
    """The next key of the provider's pool took over (`main` logs this; it shows the user nothing)."""

    provider: str
    label: str
    reason: Reason

    def text(self) -> str:
        return ""


@dataclass(frozen=True, slots=True)
class Refreshed:
    provider: str
    status: int | None

    def text(self) -> str:
        names = {"openai-codex": "Codex", "xai-oauth": "xAI OAuth", "nous": "Nous agent key"}
        if self.provider in ("openai-codex", "xai-oauth"):
            return f"🔐 {names[self.provider]} auth refreshed after {self.status}. Retrying request..."
        if self.provider == "nous":
            return "🔐 Nous agent key refreshed after 401. Retrying request..."
        return f"🔐 {self.provider} credentials refreshed after {self.status}. Retrying request..."


@dataclass(frozen=True, slots=True)
class FellBack:
    """The conversation moved to the next route of the fallback chain."""

    previous: Route
    route: Route
    reason: Reason
    detail: str
    cooldown: int | None = None        # seconds until the primary may be tried again

    def text(self) -> str:
        why = _FALLBACK_LABELS.get(self.reason, self.reason.value.replace("_", " "))
        detail = " ".join(self.detail.split())
        if detail:
            why = f"{why}: {detail if len(detail) <= 200 else detail[:199].rstrip() + '…'}"
        line = (f"⚠️ Model fallback: {self.previous.model} via {self.previous.provider} could not respond "
                f"({why}); using {self.route.model} via {self.route.provider}.")
        if self.cooldown is not None:
            line += f" Primary retry eligible in ~{self.cooldown} s; recovery is not guaranteed."
        return line


@dataclass(frozen=True, slots=True)
class Restored:
    """A new turn went back to the primary route after a fallback."""

    previous: Route
    route: Route

    def text(self) -> str:
        return (f"✅ Primary model restored: {self.route.model} via {self.route.provider}; "
                f"fallback {self.previous.model} via {self.previous.provider} is no longer active.")


@dataclass(frozen=True, slots=True)
class Reshaped:
    """The refused request was reshaped and sent again (`note` says how; `main` logs it)."""

    reason: Reason
    note: str
    pictures: PictureLimit | None = None
    """For `image_too_large`: the largest picture the route takes, which the conversation keeps to from now on."""

    def text(self) -> str:
        return ""


Notice = Waiting | Dropped | Rebuilt | Rotated | Refreshed | Reshaped | FellBack | Restored

_FALLBACK_LABELS = {
    R.auth: "authentication failed", R.auth_permanent: "authentication permanently failed",
    R.billing: "billing or quota exhausted", R.rate_limit: "rate limit",
    R.upstream_rate_limit: "upstream model rate limit",
    R.overloaded: "provider overloaded", R.server_error: "provider server error", R.timeout: "request timeout",
    R.ssl_cert_verification: "TLS certificate verification failed", R.context_overflow: "context window exceeded",
    R.payload_too_large: "request payload too large", R.image_too_large: "image payload too large",
    R.model_not_found: "model not found", R.provider_policy_blocked: "provider policy blocked the request",
    R.content_policy_blocked: "content policy blocked the request",
    R.region_blocked: "provider does not serve this region",
    R.format_error: "request format rejected", R.role_alternation: "adjacent same-role messages rejected",
    R.invalid_encrypted_content: "encrypted reasoning state rejected",
    R.multimodal_tool_content_unsupported: "multimodal tool content unsupported",
    R.thinking_signature: "thinking signature rejected", R.long_context_tier: "long-context tier unavailable",
    R.oauth_long_context_beta_forbidden: "OAuth long-context beta unavailable",
    R.llama_cpp_grammar_pattern: "grammar pattern rejected", R.unknown: "provider failure",
}


# The call ---------------------------------------------------------------------------------------


class Send(Protocol):
    def __call__(self, route: Route, request: ChatRequest, environ: Mapping[str, str], *,
                 on_delta: Callable[[Delta], None] | None = ..., cancel: Cancel | None = ...,
                 stream: bool = ...) -> AssistantTurn: ...


@dataclass(slots=True)
class _Attempt:
    """One call's recovery state (`main`'s per-call retry state): reset when a reply arrives."""

    retries: int = 0
    retried_429: bool = False
    refreshed: set[GrantRef] = field(default_factory=set)
    auth_fallback: bool = False
    cycles: int = 0
    delivered: bool = False
    shown: bool = False                                # text reached the reader's display
    stream_retries: int = 0                            # in-stream reopenings in this attempt
    rebuilt: bool = False                              # the primary's fresh round is spent
    stage: str = ""                                    # where the last transport failure struck
    started: float = 0.0
    request: ChatRequest | None = None                 # what the next attempt sends (a repair reshapes it)
    repaired: set[Reason] = field(default_factory=set)


class Caller:
    """The routes of one conversation (the primary, then the fallback chain) and the credentials
    behind them. `complete` sends one request and recovers from what the provider refuses; what it
    cannot recover from leaves as `ModelError`. Not thread-safe: one call at a time."""

    def __init__(self, primary: Route, environ: Mapping[str, str], *, store: AuthStore | None = None,
                 chain: tuple[RouteRequest, ...] = (), policy: RetryPolicy | None = None,
                 config: Mapping[str, Any] | None = None, send: Send = client.complete,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 rng: random.Random | None = None, post: Post = urllib_post,
                 wait: Callable[[Cancel, Seconds], bool] = Cancel.wait, table: Catalog | None = None,
                 profile_problem: Callable[[], str | None] | None = None, pictures: Fitter | None = None) -> None:
        self.primary = self.route = primary
        self.table = table  # the provider table fallbacks resolve against (plugins' providers included)
        self.environ, self.store, self.chain, self.policy = environ, store, chain, policy or RetryPolicy()
        self.config = config or {}
        self.send, self.clock, self.wall, self.post, self.wait = send, clock, wall, post, wait
        self.rng = rng or random.Random()
        self._index = 0
        self._unavailable: set[tuple[str, str, str]] = set()
        self._rate_limited_until = 0.0
        self._backoff_level = 0
        self._probed_at: float | None = None
        self._pools: dict[str, Pool] = {}
        self._pick_due = True
        self.profile_problem = profile_problem
        self.pictures = pictures   # brings a refused request's pictures within the limit (None: nothing resizes)
        self._start()

    def _check(self, cancel: Cancel) -> None:
        """A retry or non-streamed probe is another outbound call, possibly after a long wait."""
        if self.profile_problem and (problem := self.profile_problem()):
            cancel.set(Stop.by(StopIssuer.PROFILE, problem))
        cancel.check()

    def _start(self) -> None:
        """Load the selected route's pool as the conversation starts, as `main` loads it while it resolves the route
        (8d59881a62, `load_pool` in `_resolve_from_pool`): each environment key gets its row and a login its
        mirror row before the first request, so the bench, the rotation strategy and `hermes auth list` all
        see every key the conversation may use, and a key gone from the environment loses its row. Not for a
        key given on the command line (`main`'s explicit path) or an endpoint known only by its URL."""
        route, credential = self.route, self.route.credential
        if credential is not None and credential.kind is CredentialKind.WELCOME:
            return
        if self.store is None or credential is None or route.provider in ("", "custom") \
                or route.provider != credential.provider or route.quirks.transport is not None:
            return
        try:
            self._pool()
        except (OSError, ValueError):  # a lock timeout, a read-only home, a file that does not decode
            return  # `main` resolves without its pool then (`except Exception: pool = None`)

    @property
    def on_fallback(self) -> bool:
        return _identity(self.route) != _identity(self.primary)

    # Turns ----------------------------------------------------------------------------------------

    def begin_turn(self) -> Restored | None:
        """Each turn starts on the primary again once its cooldown has passed; the chain restarts."""
        self._index = 0
        if not self.on_fallback or self.clock() < self._rate_limited_until:
            return None
        previous, self.route = self.route, self.primary
        return Restored(previous, self.primary)

    def close(self) -> None:
        if self.profile_problem and self.profile_problem():
            return  # Pending pick counts belong to the original profile.
        for pool in self._pools.values():
            pool.close()

    # One call -------------------------------------------------------------------------------------

    def complete(self, request: ChatRequest, *, on_delta: Callable[[Delta], None] | None = None,
                 on_notice: Callable[[Notice], None] | None = None, cancel: Cancel | None = None) -> AssistantTurn:
        cancel = cancel or Cancel()
        attempt = _Attempt(request=request)
        notify = on_notice or (lambda _notice: None)

        def delta(piece: Delta) -> None:
            attempt.delivered = True
            if on_delta is not None:
                attempt.shown = attempt.shown or isinstance(piece, TextDelta)
                on_delta(piece)

        while True:
            if self._pick_due:
                # A refusal before dispatch is not a provider response. It must
                # never bench a key, rotate a login or trigger a paid fallback.
                self._check(cancel)
                self._select()
                self._pick_due = False
            attempt.started = self.clock()
            try:
                return self._send(attempt.request or request, delta, cancel, attempt)
            except ModelError as error:
                self._check(cancel)  # Before rotating, refreshing a login or selecting a fallback.
                step = self._stream_step(error, attempt, notify, on_delta)
                if isinstance(step, AssistantTurn):
                    return step
                if step is None:
                    attempt.stream_retries = 0
                    step = self._recover(error, attempt, notify)
                delay = step
            if delay and self.wait(cancel, units.seconds(delay)):
                cancel.check()

    def _welcome(self, credential: Credential, *, rejected: str = "") -> None:
        from hermes.model.credentials import welcome
        from hermes.model.credentials.login import free_tier

        if (self.store is None or self.route.endpoint != welcome.ENDPOINT
                or self.route.provider != "nous" or self.route.model != welcome.MODEL):
            raise ModelError(Classified(R.auth, message="Sign in to Nous Portal to continue.", fallback=False))
        try:
            bearer = welcome.access(self.store, credential, self.config, self.environ, self.post,
                                    now=units.epoch_seconds(self.wall()), rejected=rejected)
        except free_tier.Refused as error:
            reason = free_tier.words(error.code, error.retry_after)
            raise ModelError(Classified(R.auth, message=reason, fallback=False)) from None
        except (OSError, ValueError):
            raise ModelError(Classified(R.auth, message="Could not access the free tier.", fallback=False)) from None
        fresh = dataclasses.replace(credential, secret=bearer)
        self.route = dataclasses.replace(self.route, api_key=bearer, credential=fresh)
        if self.primary.credential == credential:
            self.primary = dataclasses.replace(self.primary, api_key=bearer, credential=fresh)

    def _send(self, request: ChatRequest, delta: Callable[[Delta], None], cancel: Cancel,
              attempt: _Attempt) -> AssistantTurn:
        self._check(cancel)
        if self.route.credential and self.route.credential.kind is CredentialKind.WELCOME:
            self._welcome(self.route.credential)
            self._check(cancel)
        elif self.route.provider == "nous" and self.route.credential is not None:
            self._ensure_nous(self.route.credential, attempt)
            self._check(cancel)
        route = self.route
        try:
            return self.send(route, request, self.environ, on_delta=delta, cancel=cancel)
        except ModelError as error:
            probe = self._probe(route, request, error, attempt, cancel)
            if probe is None:
                raise
            if isinstance(probe, ModelError):
                raise probe from error
            return probe

    def _stream_step(self, error: ModelError, attempt: _Attempt, notify: Callable[[Notice], None],
                     on_delta: Callable[[Delta], None] | None) -> AssistantTurn | float | None:
        """`main`'s in-stream recovery, before the ladder: once text is on the reader's screen a
        resend would repeat it, so the text that arrived is the reply (a partial one the turn
        continues from), unless a call was being written (reopen, marked, while reopenings last);
        a stream that broke before any text is reopened up to `HERMES_STREAM_RETRIES` times."""
        limit = _int(self.environ.get("HERMES_STREAM_RETRIES"), STREAM_RETRIES)
        transient = error.stage == "stream" and error.classified.reason in (R.timeout, R.incomplete_response)
        if attempt.shown and error.classified.reason not in COMPRESS_REASONS:
            if not (error.tools and transient and attempt.stream_retries < limit):
                return self._partial(error, on_delta)
            if on_delta is not None:
                on_delta(TextDelta(MID_CALL_MARK))
            attempt.shown = attempt.delivered = False
        elif not transient or attempt.stream_retries >= limit:
            return None
        attempt.delivered = False
        attempt.stream_retries += 1
        delay = doubling(STREAM_RETRY_BASE, attempt.stream_retries - 1, STREAM_RETRY_CAP)
        notify(Dropped(error.classified.reason, delay, attempt.stream_retries, limit + 1, provider=self.route.provider,
                       kind=_kind(error), after=max(0.0, self.clock() - attempt.started)))
        return delay

    def _partial(self, error: ModelError, on_delta: Callable[[Delta], None] | None) -> AssistantTurn:
        text = error.text
        if error.tools:
            names = ", ".join(error.tools[:3]) + (f", +{len(error.tools) - 3} more" if len(error.tools) > 3 else "")
            warning = (f"\n\n⚠ Stream stalled mid tool-call ({names}); the action was not executed. "
                       "Ask me to retry if you want to continue.")
            text += warning
            if on_delta is not None:
                on_delta(TextDelta(warning))
        return AssistantTurn(text=text.strip(), tool_calls=(), finish=Finish.LENGTH, partial=True)

    def _probe(self, route: Route, request: ChatRequest, error: ModelError, attempt: _Attempt,
               cancel: Cancel) -> AssistantTurn | ModelError | None:
        """A 5xx that killed a chat stream before any text: once a minute, the same request without
        streaming, because some gateways only report the real (4xx) error there. A probe's 4xx
        replaces the 5xx; any other probe failure keeps it."""
        status = error.classified.status
        if status is None or status < 500 or attempt.delivered or route.api_mode is not ApiMode.CHAT:
            return None
        now = self.clock()
        if self._probed_at is not None and now - self._probed_at < PROBE_WINDOW:
            return None
        self._check(cancel)
        self._probed_at = now
        try:
            return self.send(route, request, self.environ, cancel=cancel, stream=False)
        except ModelError as probe:
            probe_status = probe.classified.status
            return probe if probe_status is not None and 400 <= probe_status < 500 else None

    # The ladder -----------------------------------------------------------------------------------

    def _recover(self, error: ModelError, attempt: _Attempt, notify: Callable[[Notice], None]) -> float:
        """The wait before the next attempt (the route may have changed), or raise to give up."""
        found = error.classified
        attempt.stage = error.stage
        if (step := self._credential_step(found, attempt, notify)) is not None:
            return step
        attempt.retries += 1
        if (moved := self._eager_fallback(found, attempt, notify)) is not None:
            return moved
        if found.reason in COMPRESS_REASONS:
            raise self._give_up(found, attempt)
        retryable = found.reason in RETRYABLE_REASONS or found.reason in RETRYABLE_CLIENT_REASONS
        if not retryable:
            if found.reason in FALLBACK_REASONS and self._fall_back(found, attempt, notify):
                return 0.0
            raise self._give_up(found, attempt)
        if attempt.retries >= self.policy.max_retries:
            rebuild = self._rebuild_due(found, attempt)
            # A socket that never opened tries the chain first: a fresh one on the same dead
            # endpoint repeats the failure (`main`'s `rebuild_primary_before_fallback`).
            if rebuild and not (attempt.stage == "connect" and self._index < len(self.chain)):
                return self._rebuild(found, attempt, notify)
            if self._fall_back(found, attempt, notify):
                return 0.0
            if rebuild:
                return self._rebuild(found, attempt, notify)
            return self._cycle(found, attempt, notify)
        return self._wait(found, attempt, notify)

    def _credential_step(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]
                         ) -> float | None:
        """Rotation within the provider's pool, a repair of the request, then the login's own refresh:
        0.0 to resend now."""
        if self._rotate(found, attempt, notify):
            return 0.0
        if self._repair(found, attempt, notify):
            return 0.0
        if found.status == 401 and found.reason is not R.timeout and self._refresh(attempt):
            notify(Refreshed(self.route.provider, found.status))
            return 0.0
        return None

    def _repair(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]) -> bool:
        """The reshaped request `main` resends for this refusal (once per reason per call). A change
        that is a verdict about the route (a refused cache point, `stream_options`) stays with it."""
        if found.reason in attempt.repaired or attempt.request is None:
            return False
        attempt.repaired.add(found.reason)
        fixed = wire.repair(self.route, attempt.request, found, fit=self.pictures)
        if fixed is None:
            return False
        if _identity(self.route) == _identity(self.primary):
            self.primary = fixed.route
        self.route, attempt.request = fixed.route, fixed.request
        notify(Reshaped(found.reason, fixed.note, fixed.pictures))
        return True

    def _rebuild_due(self, found: Classified, attempt: _Attempt) -> bool:
        """Once per call, on the primary, after a transport failure; not for aggregators that retry
        on their side (OpenRouter, Nous outside its Messages wire)."""
        route = self.route
        aggregator = "openrouter.ai" in route.endpoint.host or (
            route.provider == "nous" and route.api_mode is not ApiMode.ANTHROPIC)
        return (not attempt.rebuilt and bool(attempt.stage) and found.status is None and found.reason is R.timeout
                and not self.on_fallback and not aggregator)

    def _rebuild(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]) -> float:
        delay = float(min(3 + attempt.retries, 8))
        attempt.rebuilt, attempt.retries, attempt.retried_429 = True, 0, False
        self._index = 0
        notify(Rebuilt(self.route.provider, _kind_of(attempt.stage, found.message), delay))
        return delay

    def _wait(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]) -> float:
        if found.retry_after is not None:
            delay = min(found.retry_after, RETRY_AFTER_CAP)
        else:
            delay = backoff(attempt.retries, self.rng)
        notify(Waiting(found.reason, delay, attempt.retries, self.policy.max_retries))
        return delay

    def _cycle(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]) -> float:
        """Attempts and chain spent on a transient outage: wait a cycle and start the attempts over."""
        total = self.policy.recovery_cycles
        if found.reason not in TRANSIENT_REASONS or attempt.delivered or attempt.cycles >= total:
            raise self._give_up(found, attempt)
        attempt.cycles += 1
        if found.retry_after is not None:
            delay = min(found.retry_after, CYCLE_RETRY_AFTER_CAP)
        else:
            delay = backoff(attempt.cycles, self.rng, base=CYCLE_BASE, cap=CYCLE_CAP, jitter=0.2)
        attempt.retries = 0
        notify(Waiting(found.reason, delay, 0, self.policy.max_retries, attempt.cycles, total))
        return delay

    def _give_up(self, found: Classified, attempt: _Attempt) -> ModelError:
        return ModelError(found, attempts=max(min(attempt.retries, self.policy.max_retries), 1), route=self.route)

    # Credentials ----------------------------------------------------------------------------------

    def _select(self) -> None:
        """Charge a pool once for a new conversation or fallback, never for previews or retries."""
        credential = self.route.credential
        if (credential is None or credential.kind is CredentialKind.WELCOME or self.store is None
                or self.route.quirks.transport is not None):
            return
        pool = self._pools.get(credential.provider)
        if pool is not None:
            try:
                selected = query.reserve(pool, self.route.endpoint, self.route.model)
            except (OSError, ValueError):
                pool = None
            else:
                if selected is not None:
                    self._use(selected[1])
                    return
        if pool is None or credential.row_id is None:
            # Main can run with a read-only store or an unpooled login. Check
            # the live source, including any new suppression or sign-out.
            current = query.credential_for(self.store, credential.provider, self.route.endpoint, self.environ,
                                           now=self.wall(), model=self.route.model, table=self.table)
            if current == credential:
                return
        raise ModelError(Classified(R.auth, message="The selected credential is no longer available.",
                                    fallback=False))

    def _pool(self) -> tuple[Pool, PoolRow] | None:
        """The pool of the route's provider and the row the last request carried, when the route is
        still the provider's own (a fallback's error never benches the primary's keys). The pool is
        loaded as `main` loads it before a turn: each source (environment keys, the provider's own
        login) has its row, so a bench lands on the row the next conversation reads."""
        route, credential = self.route, self.route.credential
        if credential is not None and credential.kind is CredentialKind.WELCOME:
            return
        if self.store is None or credential is None or route.provider in ("", "custom") \
                or route.provider != credential.provider:
            return None
        pool = self._pools.get(route.provider)
        if pool is None:
            if route.provider == "nous" and credential.grant == GrantRef("nous"):
                nous.prepare_inference(self.store, credential.secret, self.environ, units.epoch_seconds(self.wall()))
            self._load(route.provider)
            pool = Pool(self.store, route.provider, self.environ, binding=Binding.of(route.quirks, self.environ),
                        strategy=Strategy.from_config(self.config, route.provider), clock=self.wall, rng=self.rng)
            self._pools[route.provider] = pool
        else:
            pool.reload()
        spec = SPECS.get(route.provider)
        source = spec.mirror if credential.kind is CredentialKind.OAUTH and spec is not None else credential.source
        row = next((r for r in pool.rows if (credential.row_id and r.id == credential.row_id)
                    or (not credential.row_id and r.source == source)), None)
        return (pool, row) if row is not None else None

    def _load(self, provider: str) -> None:
        """Bring the provider's rows in line with their sources (`main`'s `load_pool`): a new source
        gets its row, a login signed out loses its mirror row."""
        assert self.store is not None
        account = self.environ.get("HOME")
        seed.load(self.store, provider, seed.Sources(
            self.environ, self.config, self.store.path.parent, Path(account) if account else None), now=self.wall())

    def _rotate(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]) -> bool:
        reason = found.reason
        entitlement_403 = found.status == 403 and reason in AUTH_REASONS and "entitle" in found.message.lower()
        if reason not in (R.billing, R.rate_limit, R.model_entitlement, *AUTH_REASONS) or entitlement_403:
            return False
        held = self._pool()
        if held is None:
            return False
        pool, row = held
        if reason is R.rate_limit and row.status is not RowStatus.EXHAUSTED and not attempt.retried_429 \
                and not self._leave_at_once(found, pool, row):
            attempt.retried_429 = True
            return False
        if reason in AUTH_REASONS and row.is_oauth:
            if self._refresh(attempt):
                # `main` resolves the route again for the resend, and its `load_pool` seeds the mirror row
                # from the login the refresh just settled (its `tls` block among the rest).
                self._load(row.provider)
                pool.reload()
                pool.revive(row.id)
                notify(Refreshed(self.route.provider, found.status))
                return True
            spec = SPECS.get(row.provider)
            if spec is not None and row.source == spec.mirror:
                # The login itself was refused for good: its mirror row goes with it, as `main`'s next
                # load drops it, rather than staying behind benched.
                self._load(row.provider)
                pool.reload()
                return False
        # The provider refused the key on the request. Another process may already
        # have replaced that key under the same id while the turn was in flight.
        if row.secret == self.route.api_key:
            text = f"{found.code} {found.message}"
            scope = "usage_window" if found.usage_window else reason.value
            failure = Failure(found.status or (402 if reason is R.billing else 429), found.code, found.message,
                              scope, found.resets_at, quota=spends_allowance(text))
            pool.mark(row.id, failure, model="" if found.account_window else self.route.model)
        following = query.reserve(pool, self.route.endpoint, self.route.model, exclude=self.route.api_key)
        if following is None:
            attempt.retried_429 = True
            return False
        self._use(following[1])
        notify(Rotated(self.route.provider, following[0].label, reason))
        return True

    def _leave_at_once(self, found: Classified, pool: Pool, row: PoolRow) -> bool:
        """A first 429 that is not worth one more try on the same key (`main`'s `first_429_rotates`):
        the allowance is spent, or the provider's reset is further out than a live wait while another
        key sits idle. A sole key keeps its one retry."""
        if found.plan_window or spends_allowance(f"{found.code} {found.message}", strict=True):
            return True
        if found.resets_at is None or found.resets_at - self.wall() <= LIVE_WAIT_CAP:
            return False
        return any(r.id != row.id and r.secret != row.secret and r.status not in (RowStatus.EXHAUSTED, RowStatus.DEAD)
                   for r in pool.available(self.route.endpoint, model=self.route.model))

    def _use(self, credential: Credential) -> None:
        self.route = dataclasses.replace(self.route, api_key=credential.secret, credential=credential)
        if self.route.provider == self.primary.provider and self.route.endpoint == self.primary.endpoint:
            self.primary = dataclasses.replace(self.primary, api_key=credential.secret, credential=credential)

    def _ensure_nous(self, credential: Credential, attempt: _Attempt) -> None:
        """Reserve enough time for inference, only when a paid JWT is about to be sent.

        Read-only listings and login status keep their own expiry margins. A short-lived
        replacement is usable in this call even if the requested margin exceeds its lifetime.
        """
        ref = credential.grant
        if self.store is None or ref is None or ref.provider != "nous":
            return
        # The pool's minimum TTL cannot make a JWT inside the invoke skew usable.
        margin = max(nous.SKEW, _int(self.environ.get("HERMES_NOUS_MIN_KEY_TTL_SECONDS"), 1800))
        held = grant(self.store.read(), ref)
        if not held or Secret(held.access_token) != credential.secret:
            attempt.refreshed.add(ref)
            raise ModelError(Classified(R.auth, message="The Nous login changed. Try again.", fallback=False))
        now = self.wall()
        if ref in attempt.refreshed or held.state(now, margin) is GrantState.LIVE:
            return
        # Only a still usable key can already be in the pool. An expired login is
        # refreshed first and starts with a new, untested row.
        with self.store.lock():
            if grant(self.store.read(), ref) != held:
                attempt.refreshed.add(ref)
                raise ModelError(Classified(R.auth, message="The Nous login changed. Try again.", fallback=False))
            previous = self._pool() if held.state(now, nous.SKEW) is GrantState.LIVE else None
            if not self._refresh(attempt):
                raise ModelError(Classified(R.auth, message="The Nous login could not be refreshed."))
            self._load(ref.provider)
            if previous:
                pool, row = previous
                pool.reload()
                pool.revive(row.id)

    def _refresh(self, attempt: _Attempt) -> bool:
        """Spend the grant's refresh token for a new access token (once per call per grant)."""
        credential = self.route.credential
        if credential is not None and credential.kind is CredentialKind.WELCOME:
            marker = GrantRef(credential.provider)
            if marker in attempt.refreshed:
                return False
            attempt.refreshed.add(marker)
            self._welcome(credential, rejected=self.route.api_key.reveal())
            return True
        ref = credential.grant if credential is not None else None
        if self.store is None or ref is None or ref in attempt.refreshed:
            return False
        attempt.refreshed.add(ref)
        try:
            renewed = refresh(self.store, ref, self.post, force=True, clock=self.wall,
                              failed_access_token=self.route.api_key.reveal(), reason=POOL_REFRESH_FAILURE)
        except RefreshError:
            return False
        if ref.provider == "nous" and renewed.state(self.wall(), nous.SKEW) is not GrantState.LIVE:
            # The rotated pair must stay saved even if the new JWT cannot serve inference.
            return False
        assert credential is not None
        fresh = dataclasses.replace(credential, secret=Secret(renewed.access_token), refresh_due=False)
        self.route = dataclasses.replace(self.route, api_key=fresh.secret, credential=fresh)
        if self.primary.credential == credential:
            self.primary = dataclasses.replace(self.primary, api_key=fresh.secret, credential=fresh)
        return True

    # Fallback -------------------------------------------------------------------------------------

    def _eager_fallback(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]
                        ) -> float | None:
        """Leave the route before spending the backoff budget: a rate limit or spent credit the pool
        cannot absorb, a transport failure on its second attempt, a refused login (once per call)."""
        if self._index >= len(self.chain) or not found.fallback:
            return None
        eager = found.reason in RATE_LIMIT_REASONS or (found.reason in TRANSPORT_REASONS and attempt.retries >= 2)
        if eager and (found.reason is R.upstream_rate_limit or not self._pool_may_recover()):
            return 0.0 if self._fall_back(found, attempt, notify) else None
        if found.reason in AUTH_REASONS and not attempt.auth_fallback:
            attempt.auth_fallback = True
            return 0.0 if self._fall_back(found, attempt, notify) else None
        return None

    def _pool_may_recover(self) -> bool:
        held = self._pool()
        return held is not None and any(r.id != held[1].id for r in held[0].available(
            self.route.endpoint, model=self.route.model))

    def _fall_back(self, found: Classified, attempt: _Attempt, notify: Callable[[Notice], None]) -> bool:
        if not found.fallback:
            return False
        cooldown = self._arm_cooldown(found)
        snapshot = self.store.read() if self.store is not None else None
        while self._index < len(self.chain):
            entry = self.chain[self._index]
            self._index += 1
            key = (entry.provider, entry.model or "", entry.base_url or "")
            if key in self._unavailable:
                continue
            try:
                route = resolve(entry, self.environ, auth=snapshot, table=self.table)
            except RouteError:
                self._unavailable.add(key)
                continue
            if _identity(route) == _identity(self.route) or not fallback_ready(route):
                self._unavailable.add(key)
                continue
            previous, self.route = self.route, route
            self._start()
            self._pick_due = True
            attempt.retries, attempt.retried_429, attempt.cycles = 0, False, 0
            notify(FellBack(previous, route, found.reason, _summary(found), cooldown))
            return True
        if self.chain and found.reason not in RATE_LIMIT_REASONS:
            self._rate_limited_until = max(self._rate_limited_until, self.clock() + CHAIN_EXHAUSTED_COOLDOWN)
        return False

    def _arm_cooldown(self, found: Classified) -> int | None:
        """Leaving the primary for a rate limit: the provider's reset, else 1 min, 2, 4 ... 4 h."""
        if found.reason not in RATE_LIMIT_REASONS or self.on_fallback:
            return None
        level, self._backoff_level = self._backoff_level, self._backoff_level + 1
        seconds = math.ceil(found.retry_after) if found.retry_after else int(doubling(60, level, 14400))
        self._rate_limited_until = self.clock() + seconds
        return seconds


def _identity(route: Route) -> tuple[str, str, str]:
    """What names a route for a switch: provider, model and endpoint (two `custom` endpoints differ)."""
    return route.provider, route.model, route.endpoint.url


def _summary(found: Classified) -> str:
    """The provider's words as `main` quotes them: `HTTP <status>: <message>`."""
    message = found.message.strip() or found.reason.value
    return f"HTTP {found.status}: {message}" if found.status else message
