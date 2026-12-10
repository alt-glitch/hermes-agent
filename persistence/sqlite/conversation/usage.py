"""``SQLiteUsageRepository`` on SQLite: token and cost accounting through the usage store functions, with deltas queued on the store holder's accounting queue, which applies each through ``update_token_counts``."""

from __future__ import annotations

from typing import Any, Mapping, Optional

from persistence import SessionId
from persistence.conversation.usage import (
    AuxiliaryTaskUsage, BillingRoute, PromptCacheClockRecord, RouteUsage, TokenCounts, UsageDelta, UsageTotals,
    UsageTotalsQuery,
)

from .._backend import SQLiteStore, register_repository
from .._holder import StoreHolder, set_token_delta_applier
from ._store.sessions import get_recent_session_model_route
from ._store.usage import (
    auxiliary_usage_by_task, get_prompt_cache_clock, prompt_cache_generation, record_auxiliary_usage,
    update_session_billing_route, update_token_counts, usage_totals,
)
from ._errors import refusals

__all__ = ["SQLiteUsageRepository"]


def _apply_usage_delta(holder: StoreHolder, session_id: str, kwargs: dict[str, Any]) -> None:
    """Write one queued delta: ``update_token_counts``."""
    update_token_counts(holder, session_id, **kwargs)


def _delta_kwargs(delta: UsageDelta) -> dict[str, Any]:
    """``update_token_counts`` keywords for one delta."""
    route = delta.route
    tokens = delta.tokens
    return {
        "source": delta.source,
        "input_tokens": tokens.input_tokens,
        "output_tokens": tokens.output_tokens,
        "cache_read_tokens": tokens.cache_read_tokens,
        "cache_write_tokens": tokens.cache_write_tokens,
        "reasoning_tokens": tokens.reasoning_tokens,
        "estimated_cost_usd": delta.estimated_cost_usd,
        "actual_cost_usd": delta.actual_cost_usd,
        "cost_status": delta.cost_status,
        "cost_source": delta.cost_source,
        "pricing_version": delta.pricing_version,
        "billing_provider": route.billing_provider if route is not None else None,
        "billing_base_url": route.billing_base_url if route is not None else None,
        "billing_mode": route.billing_mode if route is not None else None,
        "model": route.model if route is not None else None,
        "api_call_count": delta.api_call_count,
        "task": delta.task,
        "prompt_cache_clock": delta.prompt_cache_clock,
    }


class SQLiteUsageRepository:
    """Token and cost accounting of the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    # ── writes ────────────────────────────────────────────────────────────────

    def record_auxiliary_usage(
        self, session_id: SessionId, task: str, *, model: Optional[str] = None, billing_provider: Optional[str] = None,
        billing_base_url: Optional[str] = None, tokens: TokenCounts = TokenCounts(),
        estimated_cost_usd: Optional[float] = None, api_call_count: int = 1,
    ) -> None:
        """Record an auxiliary call's usage (vision, compression, title generation, background review) under ``task``.

        No-op for an empty id or task. One write: a missing session row is inserted as the ``unknown`` placeholder
        with the store owner's profile (a deleted session is refused), an existing row with no profile takes the
        owner's; then the attribution row keyed by (model or ``unknown``, provider or empty, base URL or empty, empty
        mode, task) adds the counters, ``api_call_count`` (None counts 1) and the estimate. The session counters,
        cost fields and recent route are untouched."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            record_auxiliary_usage(holder,
                session_id, task, model=model, billing_provider=billing_provider, billing_base_url=billing_base_url,
                input_tokens=tokens.input_tokens, output_tokens=tokens.output_tokens,
                cache_read_tokens=tokens.cache_read_tokens, cache_write_tokens=tokens.cache_write_tokens,
                reasoning_tokens=tokens.reasoning_tokens, estimated_cost_usd=estimated_cost_usd,
                api_call_count=api_call_count)

    def set_billing_route(self, session_id: SessionId, *, provider: str, base_url: str,
                          billing_mode: Optional[str] = None) -> None:
        """Drain the usage queue, then replace the session row's billing provider and base URL unconditionally;
        ``billing_mode=None`` keeps the stored mode.

        The model, ``model_config`` and the stored prompt are untouched; an unknown session is left unknown. Later
        deltas fill the route only while unset, so a set route stays once usage is accounted; before any accounted
        usage the first accounted delta's route replaces it."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            update_session_billing_route(holder, session_id, provider=provider, base_url=base_url, billing_mode=billing_mode)

    # ── reads ─────────────────────────────────────────────────────────────────

    def recent_route(self, session_id: SessionId) -> Optional[RouteUsage]:
        """Drain the usage queue (not waiting on a thread running an event loop), then the most recently recorded
        main-loop attribution row: no task, model not ``unknown``, provider not empty, newest ``last_seen`` with ties
        to the row created later. ``None`` when there is none."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            row = get_recent_session_model_route(holder, session_id)
        if row is None:
            return None
        route = BillingRoute(
            model=row["model"], billing_provider=row["billing_provider"] or None,
            billing_base_url=row["billing_base_url"] or None, billing_mode=row["billing_mode"] or None)
        return RouteUsage(route=route, api_call_count=int(row["api_call_count"] or 0))

    def usage_totals(self, query: UsageTotalsQuery = UsageTotalsQuery()) -> UsageTotals:
        """One read over root sessions with at least ``min_message_count`` messages, archived ones only with
        ``include_archived``. The usage queue is not drained first."""
        holder = self._store.holder()
        with refusals(holder):
            totals = usage_totals(holder, min_message_count=query.min_message_count, include_archived=query.include_archived)
        return UsageTotals(tokens=int(totals["tokens"]), cost_usd=float(totals["cost_usd"]))

    def auxiliary_usage_by_task(self, session_id: SessionId) -> Mapping[str, AuxiliaryTaskUsage]:
        """Attribution rows with a task summed per task over the session's lineage chain.

        The chain is the session and its ancestors over ``parent_session_id`` (at most 100, cycle-safe), cut at the
        explicit branch nearest the session, inclusive. Main-loop rows never count; an empty id reads as empty. The
        usage queue is not drained first."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            rows = auxiliary_usage_by_task(holder, session_id)
        return {
            task: AuxiliaryTaskUsage(
                task=task, api_call_count=int(row["api_calls"]),
                tokens=TokenCounts(
                    input_tokens=int(row["input_tokens"]), output_tokens=int(row["output_tokens"]),
                    cache_read_tokens=int(row["cache_read_tokens"]), cache_write_tokens=int(row["cache_write_tokens"]),
                    reasoning_tokens=int(row["reasoning_tokens"])),
                estimated_cost_usd=float(row["estimated_cost_usd"]))
            for task, row in rows.items()
        }

    def prompt_cache_clock(self, session_id: SessionId) -> Optional[PromptCacheClockRecord]:
        """Drain the usage queue (not waiting on a thread running an event loop), then one read of the session's clock:
        the stored clock, ``last_assistant_at`` and the generation. ``None`` for an unknown session.

        ``last_assistant_at`` is the resume fallback for sessions stored before the clock existed: the time of the
        newest active ``assistant`` row, and only while the session's cache read plus cache write tokens are above
        zero; ``None`` otherwise. The read is advisory for its callers: a store failure raises as any read does, and
        the clock's reader reports it as ``storage_unavailable`` rather than failing the turn."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            row = get_prompt_cache_clock(holder, session_id)
        if not row:
            return None
        return PromptCacheClockRecord(
            clock=row["clock"], last_assistant_at=row["last_assistant_at"], generation=row["generation"])

    def prompt_cache_generation(self, session_id: SessionId) -> int:
        """The session's durable context generation for the prompt-cache clock: how many of its transcript rows a
        compaction, micro-compaction or tool-result prune archived (inactive and compacted; a rewound row does not
        count). Every committed in-place rewrite of what the model sees archives at least one row and none is
        un-archived, so it only grows and survives restarts; a rotating compaction moves to a new session id instead.
        0 for an unknown session. The usage queue is not drained first."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return prompt_cache_generation(holder, session_id)

    # ── queue and barrier ─────────────────────────────────────────────────────

    def queue_usage(self, session_id: SessionId, delta: UsageDelta) -> None:
        """Enqueue ``delta`` on the store holder's usage writer, which applies queued deltas in order (module
        docstring). After the writer was stopped by close, the delta applies synchronously and may raise."""
        with refusals(session_id=session_id):
            self._store.holder().queue_token_counts(session_id, **_delta_kwargs(delta))

    def flush_usage(self, timeout: float = 5.0) -> bool:
        """Block until every delta queued before the call is applied; ``False`` when ``timeout`` seconds pass first.
        Never raises; with no live writer the caller applies the leftovers itself."""
        with refusals():
            return self._store.holder().flush_token_counts(timeout)


set_token_delta_applier(_apply_usage_delta)
register_repository("usage", SQLiteUsageRepository)
