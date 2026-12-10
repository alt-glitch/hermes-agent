"""Backend-neutral usage accounting contract.

``SQLiteUsageRepository`` is the token and cost accounting of one profile's store: per-call deltas queued onto the session row and its per-route attribution rows, auxiliary usage kept off the session counters, the stored billing route, and the reads the status, dashboard and one-shot callers use. Every verb acts on the handle's bound profile.

Main-loop accounting: callers queue one :class:`UsageDelta` per API call (``queue_usage``; callers ``agent/turn_usage.py``, ``agent/codex_runtime.py``) and drain the queue with ``flush_usage`` (callers the CLI shutdown, ``agent/session_persistence.py`` at finalize, ``agent/managed_worker.py``, ``agent/insights.py``). The queue and its writer belong to the backend's shared store holder, not to the caller: deltas apply in queue order, a backend may merge adjacent deltas whose merge equals applying them in sequence (same session, route, cost fields, source, task and prompt-cache clock; deltas carrying different clocks are applied one after the other, never merged, so the last applied clock is the stored one), and an apply error is logged and the delta dropped, never raised into a turn. The exact readers (``SQLiteSessionRepository.get``, ``get_model_config_value``, ``update_model``, ``replace_session_config``, ``set_billing_route``, ``recent_route``) drain the queue first, except that ``SQLiteSessionRepository.get``, ``recent_route`` and the session listings, called on a thread running an asyncio event loop, read the committed totals without waiting for the writer; ``usage_totals`` and ``auxiliary_usage_by_task`` do not drain.

Applying one delta:

1. Row guard, its own write: a missing session row is inserted with the delta's ``source`` (``unknown`` without one) and the store owner's profile; an ``unknown`` placeholder takes a real source; a deleted session is not recreated (the apply fails and the delta is dropped).
2. One write: the counters and ``api_call_count`` add; ``estimated_cost_usd`` adds with None as 0; ``actual_cost_usd`` adds only when the delta carries one; ``cost_status``, ``cost_source`` and ``pricing_version`` take the delta's value when it carries one. When the delta accounts usage (a counter, a call or a truthy estimated or actual cost), the row's billing provider, base URL, mode and model fill only while unset; but the first accounted main-loop delta (stored call count 0, no ``task``, model and provider set, either differing from the row) replaces the row's model and route. A delta carrying a ``prompt_cache_clock`` replaces the stored clock with it; one without leaves it. When the delta has usage (a counter, a call or a truthy estimate; an actual cost alone is not usage), the attribution row keyed by (model, provider, base URL, mode, task) adds the same counters, calls and costs and stamps ``last_seen``; missing main-loop route fields come from the session row, ``model`` ``unknown`` and the others empty when the row has none.

``task`` on a delta names a per-turn route (``voice_chat``): its calls count in the session counters and land in their own attribution row, which never becomes the recent route and is summed by ``auxiliary_usage_by_task``.

``SQLiteUsageAnalytics`` is the read-only analytics surface over the same store: the dashboard's usage and model reads and the insights reads, one verb per read. Each returns fresh mutable dicts keyed by the names its docstring lists. Aggregates follow SQL: a sum over no rows or only unset cells is ``None`` (a sum documented as 0 when unset is 0 then), a count is 0, an average over no rows ``None``, and a distinct count counts sessions once. The dashboard reads take sessions started strictly after ``started_after``; the insights reads take sessions started at or after ``started_since`` and, with a non-empty ``source``, only sessions of that source plus ``local`` sessions whose creating surface is that source. Per-call usage rows are the attribution rows, with an unset provider, base URL or mode as ``''``. No analytics read drains the usage queue.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional, Protocol, runtime_checkable

from ..core.identity import JsonValue, SessionId

__all__ = [
    "AuxiliaryTaskUsage",
    "BillingRoute",
    "PromptCacheClockRecord",
    "RouteUsage",
    "TokenCounts",
    "UsageDelta",
    "UsageTotals",
    "UsageTotalsQuery",
]


@dataclass(frozen=True, slots=True)
class BillingRoute:
    """The billing identity of one serving route; with the task, the key of an attribution row. Unset and empty base URL or mode name the same row. A delta's route may name a provider with no model (``None``) or an empty model: its billing fields still fill the session row, an empty model fills an unset session model with ``''``, and its attribution row takes the session's model (``unknown`` without one); a route read back always has a model."""

    model: Optional[str]
    billing_provider: Optional[str] = None
    billing_base_url: Optional[str] = None
    billing_mode: Optional[str] = None


@dataclass(frozen=True, slots=True)
class TokenCounts:
    """One bundle of token counters; non-negative, all defaulting to zero."""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0

    def __post_init__(self) -> None:
        for name in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"):
            if getattr(self, name) < 0:
                raise ValueError(f"TokenCounts.{name} must be >= 0")


@dataclass(frozen=True, slots=True)
class UsageDelta:
    """One API call's accounting: counters and costs to add, the route that served the call, the session's real ``source`` for the row guard, the per-turn route ``task`` (empty for the main loop), and ``prompt_cache_clock``, the JSON text of the call's prompt-cache event that replaces the session's stored clock (``None`` keeps it)."""

    tokens: TokenCounts = field(default_factory=TokenCounts)
    api_call_count: int = 0
    estimated_cost_usd: Optional[float] = None
    actual_cost_usd: Optional[float] = None
    cost_status: Optional[str] = None
    cost_source: Optional[str] = None
    pricing_version: Optional[str] = None
    route: Optional[BillingRoute] = None
    source: Optional[str] = None
    task: str = ""
    prompt_cache_clock: Optional[str] = None

    def __post_init__(self) -> None:
        if self.api_call_count < 0:
            raise ValueError("UsageDelta.api_call_count must be >= 0")
        if self.source is not None and not self.source:
            raise ValueError("UsageDelta.source must be None or non-empty")


@dataclass(frozen=True, slots=True)
class RouteUsage:
    """One attribution row as read back: the billing tuple and the calls it accumulated."""

    route: BillingRoute
    api_call_count: int


@dataclass(frozen=True, slots=True)
class UsageTotalsQuery:
    """The totals filter: a message-count floor (default 1) and the archived toggle; child sessions are always excluded."""

    min_message_count: int = 1
    include_archived: bool = False

    def __post_init__(self) -> None:
        if self.min_message_count < 0:
            raise ValueError("UsageTotalsQuery.min_message_count must be >= 0")


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """Store-wide sums: input plus output tokens, and per session the billed cost when present, else the estimate."""

    tokens: int
    cost_usd: float


@dataclass(frozen=True, slots=True)
class AuxiliaryTaskUsage:
    """Auxiliary usage summed for one task over a session's lineage chain: calls, counters and the estimated spend."""

    task: str
    api_call_count: int
    tokens: TokenCounts
    estimated_cost_usd: float


@dataclass(frozen=True, slots=True)
class PromptCacheClockRecord:
    """The session's prompt-cache clock as one read serves it: the stored ``clock`` JSON text (``None`` when none was ever stored), the resume fallback ``last_assistant_at`` and the durable context ``generation`` (see ``SQLiteUsageRepository.prompt_cache_generation``)."""

    clock: Optional[str]
    last_assistant_at: Optional[float]
    generation: int


