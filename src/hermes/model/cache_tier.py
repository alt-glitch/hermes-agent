"""How long a prompt-cache entry should live, and when to keep it warm. Pure: the session owns the clock.

`prompt_caching.cache_ttl` (`auto`, `5m`, `1h`, or off) picks the tier. Under `auto` a chat a person
paces starts on five-minute markers and moves to one-hour markers, for the rest of the session, at its
first pause past five minutes since the cache was last touched; a machine-paced session (cron, a
subagent, a one-shot, an API caller) stays on five minutes. `marker_ttl` clamps the tier to what the
route keeps. The keep-alive plan re-sends the last request, capped to one token, at 5/6 of the
window, at most three times per user message while idle, until misses say the route does not keep it.
"""
from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.units import EpochSeconds
from hermes.model.types import ApiMode, ChatRequest, Route

FIVE_MINUTES, ONE_HOUR = "5m", "1h"
SECONDS = {FIVE_MINUTES: 300.0, ONE_HOUR: 3600.0}
UPGRADE_AFTER = 300.0   # a pause this long since the last touch means the 5m entry has expired
MACHINE_PACED = frozenset({"subagent", "cron", "oneshot", "webhook", "kanban", "api", "api_server", "tool", "batch",
                           "curator", "a2a", "msgraph_webhook", "gateway_hygiene"})
OFF_WORDS = frozenset({"off", "false", "disabled", "no", "none"})
# Routes that keep less (or more) than asked, measured: the tier they get regardless of the request.
ALIBABA_FAMILY = frozenset({"opencode", "opencode-go", "opencode-zen", "alibaba"})
MEASURED_1H = frozenset({"opencode-go"})
NO_1H_MODELS = frozenset({"minimax-m2.5"})
CATALOG_MARKERS = frozenset({"nous"})            # the route's catalog decides; its own ceiling applies
CEILINGS: Mapping[str, str] = {"nous": ONE_HOUR}  # provider -> the longest tier it keeps
WARM_BUDGET = 3          # idle keep-alives per user message
MIN_CACHED_TOKENS = 1024
REAL_MISSES_TO_STOP, ANY_MISSES_TO_STOP = 2, 3


@dataclass(frozen=True, slots=True)
class CacheTier:
    """The session's tier. `ttl` None: caching off. `adaptive`: an `auto` chat still waiting for its
    first long pause to move to 1h."""

    ttl: str | None
    auto: bool = False
    adaptive: bool = False


def start_tier(setting: Any, source: str | None, *, finite: bool = False, side: bool = False) -> CacheTier:
    """The tier a session opens on. *finite*: a turn that must end (a gateway one-shot admission);
    *side*: a side agent (background review, a delegated child), which never leaves 5m."""
    if setting is None or setting is False or str(setting).strip().lower() in OFF_WORDS:
        return CacheTier(None)
    value = str(setting).strip().lower()
    if value in (FIVE_MINUTES, ONE_HOUR):
        return CacheTier(value)
    if value != "auto":
        return CacheTier(FIVE_MINUTES)  # an unknown value keeps caching on at the short tier
    if side:
        return CacheTier(FIVE_MINUTES, auto=True)
    human = not finite and (source or "").strip().lower() not in MACHINE_PACED
    return CacheTier(FIVE_MINUTES, auto=True, adaptive=human)


def touched(read_tokens: int, write_tokens: int) -> bool:
    """Whether a reply refreshed the cache entry (read from it or wrote it)."""
    return read_tokens > 0 or write_tokens > 0


def next_tier(tier: CacheTier, *, now: EpochSeconds, touched_at: EpochSeconds | None,
              keepalive_sent_at: EpochSeconds | None = None, remembered: bool = False) -> CacheTier:
    """The tier for the user message arriving at *now*. *touched_at*: when the last request whose reply
    touched the cache was sent; *keepalive_sent_at*: a keep-alive still awaiting its reply (a touch);
    *remembered*: this session (or the one it was compacted from) already moved to 1h. Never moves down."""
    if not (tier.auto and tier.adaptive) or tier.ttl == ONE_HOUR:
        return tier
    if remembered:
        return dataclasses.replace(tier, ttl=ONE_HOUR)
    if touched_at is None:
        return tier  # a chat that never touched a cache has not paused
    if now - max(touched_at, keepalive_sent_at or 0.0) >= UPGRADE_AFTER:
        return dataclasses.replace(tier, ttl=ONE_HOUR)
    return tier


def marker_ttl(tier: CacheTier, route: Route, ceilings: Mapping[str, str] | None = None) -> str:
    """The marker lifetime this route is sent (`ChatRequest.cache_ttl`). *ceilings*: config
    `prompt_caching.route_ttl_ceilings`, over the providers' own."""
    if tier.ttl != ONE_HOUR:
        return tier.ttl or FIVE_MINUTES
    provider, model = route.provider.lower(), route.model.strip().lower()
    if tier.auto and provider == "bedrock":
        return FIVE_MINUTES
    if provider in MEASURED_1H:
        ttl = FIVE_MINUTES if model.rsplit("/", 1)[-1] in NO_1H_MODELS else ONE_HOUR
    elif provider in CATALOG_MARKERS:
        ttl = ONE_HOUR
    else:
        ttl = FIVE_MINUTES if "qwen" in model or provider in ALIBABA_FAMILY else ONE_HOUR
    ceiling = {**CEILINGS, **(ceilings or {})}.get(provider)
    return FIVE_MINUTES if ttl == FIVE_MINUTES or ceiling == FIVE_MINUTES else ONE_HOUR


# Keep-alive --------------------------------------------------------------------------------------


def keepalive_delay(ttl: str) -> float | None:
    """Seconds after a request's send time to re-send it: 5/6 of the window, at least 10 s before its
    end; None for a window too short to refresh."""
    seconds = SECONDS.get(ttl, 0.0)
    return None if seconds <= 10 else max(1.0, min(seconds * 5 / 6, seconds - 10))


@dataclass(frozen=True, slots=True)
class KeepAlive:
    """The warmer's state for one session. `turn`: the user message the idle budget belongs to."""

    turn: int = 0
    sent: int = 0
    real_misses: int = 0
    any_misses: int = 0
    stopped: bool = False

    def for_turn(self, turn: int) -> KeepAlive:
        return self if turn == self.turn else dataclasses.replace(self, turn=turn, sent=0)

    def may_send(self, *, idle: bool, cached_tokens: int) -> bool:
        """Idle keep-alives spend the turn's budget of three; one sent while a tool runs or a reply
        streams does not. Too small a prefix is not worth a request."""
        if self.stopped or cached_tokens < MIN_CACHED_TOKENS:
            return False
        return not idle or self.sent < WARM_BUDGET

    def after(self, *, idle: bool, read: int, write: int, prefix: int, same_upstream: bool = True) -> KeepAlive:
        """Fold one keep-alive's reply in. A miss read nothing or wrote more than it read; it is a real
        miss unless another upstream answered or it still read half the stable prefix. The second
        real miss in a row, or the third miss of any kind, ends warming for the session."""
        sent = self.sent + (1 if idle else 0)
        if read > 0 and write <= read:
            return dataclasses.replace(self, sent=sent, real_misses=0, any_misses=0)
        real = same_upstream and read * 2 < prefix
        real_misses = self.real_misses + 1 if real else 0
        any_misses = self.any_misses + 1
        stopped = real_misses >= REAL_MISSES_TO_STOP or any_misses >= ANY_MISSES_TO_STOP
        return dataclasses.replace(self, sent=sent, real_misses=real_misses, any_misses=any_misses, stopped=stopped)


def keepalive_request(route: Route, request: ChatRequest) -> tuple[Route, ChatRequest] | None:
    """The keep-alive for the request that wrote the entry: the same request, not streamed (the caller
    builds it with `stream=False`), its output capped to one token (16 for OpenAI reasoning families
    on chat completions), and OpenRouter's response cache bypassed. None where `main` never warms:
    wires other than Messages and chat completions, or a Claude request with a thinking budget."""
    if route.api_mode not in (ApiMode.ANTHROPIC, ApiMode.CHAT):
        return None
    reasoning = route.reasoning
    if route.api_mode is ApiMode.ANTHROPIC and reasoning is not None and reasoning.enabled:
        from hermes.model.wire.anthropic import adaptive

        if not adaptive(route.model):
            return None
    cap = 1
    if route.api_mode is ApiMode.CHAT:
        flat = route.model.strip().lower().rsplit("/", 1)[-1]
        cap = 16 if flat.startswith(("gpt-5", "o1", "o3", "o4")) else 1
        headers = tuple((n, v) for n, v in route.headers if n.lower() != "x-openrouter-cache")
        route = dataclasses.replace(route, headers=(*headers, ("X-OpenRouter-Cache", "false")))
    return route, dataclasses.replace(request, max_tokens=cap)
