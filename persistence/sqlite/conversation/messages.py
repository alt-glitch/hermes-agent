"""The SQLite message repository: the transcript verbs over the conversation store functions."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, ContextManager, Generator, Iterator, Literal, Mapping, Optional, Sequence

from persistence.sqlite._state.errors import classify_persistence_error
from persistence import (
    CooldownRestoreRefused, PersistenceError, RewindRefused, RowVisibility, SessionRowMissing,
)
from persistence.conversation.messages import (
    AnchoredView, AnchoredWindow, BatchAppendProgress, BatchAppendResult, CompactionResult, CompressionCooldown, ConversationMessage,
    ConversationPeer, ConversationRequest, ConversationRevision, CooldownSnapshot, DelegationDelivery,
    HeldCoverage, HeldMessage, MarkerPurgeReport, MessageRecord, MessageStorageState, NewMessage, PagedMessage, PromptPage,
    PrUrlHit, PrunedRowChange, PruneRewriteResult, Reaction, ReadCheck, ReplaceMode, ReplaceResult, ResumeConversations,
    RewindPlan, RowDisposition, RowOutcome, RowStamp, RowUids, SegmentPage, SessionTimeline, TimelineEntry,
    TranscriptPage, TranscriptRead, TranscriptRow, TranscriptView,
    UnseenReaction, UserTurnRewind, Watermark,
)
from persistence.core.identity import JsonValue, MessageId, SessionId
from session_rules.turns import (
    _DB_PERSISTED_MARKER, MERGED_DURABLE_ROWS, OWN_ROW, RETIRED_DURABLE_ROWS, RETIRED_ROW, UNNAMED_DURABLE_ROWS, message_uid_or_none,
)

from .._backend import SQLiteStore, register_repository
from .._holder import StoreHolder
from ._store.api_content import set_latest_user_api_content, set_message_api_content
from ._store.compression import (
    clear_compression_failure_cooldown, get_compression_failure_cooldown_row, record_compression_failure_cooldown,
    restore_compression_failure_cooldown_row,
)
from ._store.detached_results import append_completion_note, append_delegation_delivery
from ._store.identity import _restore_row_identity
from ._store.messages import (
    _append_messages_in_transaction, _ensure_display_order, _execute_transcript_write,
    _row_to_message_dict, _stamp_tool_call_uids, append_message, append_messages_batch, archive_and_compact, assert_resume_safe,
    conversation_revision, deactivate_message, deactivate_messages_by_display_kind, display_message_count,
    find_pr_url_messages, get_active_message_ids, get_active_message_watermark, get_message_role, get_messages,
    get_messages_around, get_messages_as_conversation, get_resume_conversations, gateway_input_owner_row, has_gateway_input_owner,
    has_platform_message_id, latest_conversation_boundary, latest_conversation_role, latest_message_row_id,
    message_count, purge_stale_tool_call_markers, replace_messages, resolve_active_row_id,
    set_latest_matching_message_display_kind, set_message_reaction, set_user_message_content, take_unseen_reactions,
)
from ._store.messages_sql import _parse_tool_calls
from ._store.prune_rewrite import rewrite_pruned_rows, rewritten_held_row_ids
from ._store.rewind import plan_user_turn_rewind, retain_refused_turn_for_display, rewind_user_turn
from ._store.rules import DB_ROW_SNAPSHOT, RESTORED_FROM_STORE, SPILLOVER_SQL_FILTER
from ._store.search import SUPERSEDED_ORIGINAL_SQL, get_anchored_view
from ._store.todo import get_latest_todo_result
from ._store.tool_preview import get_display_message
from ._store.transcript_paging import get_messages_page
from ._store.transcript_repair import _active_logical_message_row, transcript_row_snapshot
from ._errors import refusals
from ._store import stored_reads, timeline

__all__ = ["SQLiteMessageRepository"]

# The legacy store's rewind refusal texts, by the contract reason each one is.
_REWIND_REFUSALS: dict[
    str, Literal["history_changed", "target_unidentified", "target_changed", "handoff_lost"]
] = {
    "session history changed before the rewind could be persisted": "history_changed",
    "active transcript changed before the rewind could be persisted": "history_changed",
    "rewind target has no durable row identity": "target_unidentified",
    "rewind target changed before it could be persisted": "target_changed",
    "rewind did not retain its compaction handoff": "handoff_lost",
}

# ``NewMessage`` fields that travel under their own name when set.
_MESSAGE_OPTIONALS = (
    "tool_name", "tool_call_id", "display_kind", "api_content", "platform_message_id", "effect_disposition",
    "finish_reason", "reasoning", "reasoning_content", "reasoning_details", "codex_reasoning_items",
    "codex_message_items",    "token_count", "message_uid",
)
_SIDECARS = ("reasoning_details", "codex_reasoning_items", "codex_message_items")


@contextmanager
def _refusals(holder: StoreHolder, session_id: Optional[str] = None) -> Generator[None, None, None]:
    """``refusals`` plus the transcript writes' own: a rejected session-row foreign key is ``SessionRowMissing``
    and a rewind's ``RuntimeError`` is ``RewindRefused`` with its reason."""
    try:
        with refusals(holder, session_id):
            yield
    except PersistenceError as exc:
        if session_id is not None and classify_persistence_error(exc.__cause__) == "session_row_missing":
            raise SessionRowMissing(SessionId(session_id)) from exc.__cause__
        raise
    except RuntimeError as exc:
        reason = _REWIND_REFUSALS.get(str(exc))
        if reason is None or session_id is None:
            raise
        raise RewindRefused(SessionId(session_id), reason, str(exc)) from exc


def _visibility(active: Any, compacted: Any) -> RowVisibility:
    if active:
        return RowVisibility.ACTIVE
    return RowVisibility.COMPACTION_ARCHIVED if compacted else RowVisibility.REWOUND


def _message_dict(message: NewMessage) -> dict[str, Any]:
    """One ``NewMessage`` as the message dict the legacy store's writers take."""
    msg: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.timestamp is not None:
        msg["timestamp"] = message.timestamp
    if message.tool_calls:
        msg["tool_calls"] = list(message.tool_calls)
    for name in _MESSAGE_OPTIONALS:
        value = getattr(message, name)
        if value is not None:
            msg[name] = value
    if message.display_metadata is not None:
        msg["display_metadata"] = dict(message.display_metadata)
    if message.compressed_summary:
        msg["_compressed_summary"] = True
    if message.observed:
        msg["observed"] = True
    if message.repair_target is not None:
        msg["_row_id"] = int(message.repair_target)
    if message.db_row_snapshot is not None:
        msg[DB_ROW_SNAPSHOT] = message.db_row_snapshot
    if message.absorbed_message_uids:
        msg["_absorbed_message_uids"] = list(message.absorbed_message_uids)
    if message.tool_call_uids is not None:
        msg["_tool_call_uids"] = dict(message.tool_call_uids)
    if message.tool_call_uid is not None:
        msg["_tool_call_uid"] = message.tool_call_uid
    if message.data_use:
        msg["data_use"] = list(message.data_use)
    if message.merged_durable_rows:
        msg[MERGED_DURABLE_ROWS] = message.merged_durable_rows
    if message.unnamed_durable_rows:
        msg[UNNAMED_DURABLE_ROWS] = message.unnamed_durable_rows
    if message.absorbed_row_ids:
        msg["_absorbed_row_ids"] = [int(i) for i in message.absorbed_row_ids]
    if message.restored_from_store:
        msg[RESTORED_FROM_STORE] = True
    return msg


def _held_dict(held: HeldMessage) -> dict[str, Any]:
    """One ``HeldMessage`` as the held message dict the legacy store compares."""
    msg: dict[str, Any] = {"role": held.role, "content": held.content}
    if held.tool_call_id is not None:
        msg["tool_call_id"] = held.tool_call_id
    if held.tool_calls:
        msg["tool_calls"] = list(held.tool_calls)
    if held.timestamp is not None:
        msg["timestamp"] = held.timestamp
    if held.row_id is not None:
        msg["_row_id"] = int(held.row_id)
    if held.persisted:
        msg["_db_persisted"] = True
    if held.db_row_snapshot is not None:
        msg[DB_ROW_SNAPSHOT] = held.db_row_snapshot
    if held.message_uid is not None:
        msg["message_uid"] = held.message_uid
    if held.absorbed_row_ids:
        msg["_absorbed_row_ids"] = [int(i) for i in held.absorbed_row_ids]
    if held.merged_durable_rows:
        msg[MERGED_DURABLE_ROWS] = held.merged_durable_rows
    if held.retired_durable_rows:
        msg[RETIRED_DURABLE_ROWS] = [_held_dict(row) for row in held.retired_durable_rows]
    if held.tool_call_ids:
        msg["tool_call_ids"] = list(held.tool_call_ids)
    if held.own_row:
        msg[OWN_ROW] = True
    if held.retired_row:
        msg[RETIRED_ROW] = True
    return msg


def _pruned_original(change: PrunedRowChange) -> dict[str, Any]:
    """The message dict the legacy rewrite names, compares and diffs: ``before`` as written, with the held original's
    fields over it, so the row id and ownership version come from the original alone."""
    before = {key: value for key, value in _message_dict(change.before).items() if key not in ("_row_id", DB_ROW_SNAPSHOT)}
    return {**before, **_held_dict(change.original)}


def _transcript_row(row: Mapping[str, Any]) -> TranscriptRow:
    """A stored row dict (``_row_to_message_dict``) as its record."""
    return TranscriptRow(
        id=MessageId(int(row["id"])),
        session_id=SessionId(row["session_id"]),
        role=row["role"],
        content=row.get("content"),
        timestamp=row["timestamp"],
        visibility=_visibility(row.get("active"), row.get("compacted")),
        tool_call_id=row.get("tool_call_id"),
        tool_calls=row.get("tool_calls"),
        tool_name=row.get("tool_name"),
        effect_disposition=row.get("effect_disposition"),
        token_count=row.get("token_count"),
        finish_reason=row.get("finish_reason"),
        reasoning=row.get("reasoning"),
        reasoning_content=row.get("reasoning_content"),
        reasoning_details=row.get("reasoning_details"),
        codex_reasoning_items=row.get("codex_reasoning_items"),
        codex_message_items=row.get("codex_message_items"),
        platform_message_id=row.get("platform_message_id"),
        observed=bool(row.get("observed")),
        compressed_summary=row.get("_compressed_summary") is True,
        api_content=row.get("api_content"),
        display_kind=row.get("display_kind"),
        display_metadata=row.get("display_metadata"),
        message_uid=row.get("message_uid"),
        absorbed_message_uids=row.get("absorbed_message_uids"),
        tool_call_uids=row.get("tool_call_uids"),
        tool_call_uid=row.get("tool_call_uid"),
        content_truncated=bool(row.get("content_truncated")),
        content_bytes=row.get("content_bytes"),
        content_chars=row.get("content_chars"),
    )


def _sidecar(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def _message_record(row: Mapping[str, Any]) -> MessageRecord:
    """A stored row dict as its typed record (reactions are not part of the record's metadata)."""
    metadata = row.get("display_metadata")
    if isinstance(metadata, dict):
        metadata = {key: value for key, value in metadata.items() if key != "reactions"} or None
    return MessageRecord(
        id=MessageId(int(row["id"])), role=row["role"], content=row.get("content"), timestamp=float(row["timestamp"]),
        tool_calls=tuple(row.get("tool_calls") or ()), tool_name=row.get("tool_name"),
        tool_call_id=row.get("tool_call_id"), display_kind=row.get("display_kind"),
        compressed_summary=bool(row.get("_compressed_summary")),
        visibility=_visibility(row.get("active"), row.get("compacted")), api_content=row.get("api_content"),
        display_metadata=metadata, platform_message_id=row.get("platform_message_id"),
        observed=bool(row.get("observed")), effect_disposition=row.get("effect_disposition"),
        finish_reason=row.get("finish_reason"), reasoning=row.get("reasoning"),
        reasoning_content=row.get("reasoning_content"),
        **{name: _sidecar(row.get(name)) for name in _SIDECARS}, message_uid=row.get("message_uid"))


def _conversation(messages: Sequence[Mapping[str, Any]]) -> tuple[ConversationMessage, ...]:
    return tuple(ConversationMessage.from_openai_message(m) for m in messages)


def _stamp(msg: Mapping[str, Any], stored: Mapping[int, Mapping[str, Any]]) -> RowStamp:
    """The row state a write left on one message dict; a kept row the write did not restamp takes its stored
    timestamp."""
    row_id = int(msg["_row_id"])
    timestamp = msg.get("timestamp")
    if timestamp is None:
        timestamp = stored[row_id]["timestamp"]
    return RowStamp(id=MessageId(row_id), timestamp=float(timestamp), db_row_snapshot=msg.get(DB_ROW_SNAPSHOT),
                    message_uid=msg.get("message_uid") or stored.get(row_id, {}).get("message_uid") or "",
                    tool_call_uids=msg.get("_tool_call_uids"), tool_call_uid=msg.get("_tool_call_uid"))


def _append_chunk(holder: StoreHolder, session_id: SessionId, messages: list[dict[str, Any]], **guards: Any) -> int:
    """One batch write transaction; returns the fresh-row count. A restored dict the repair left unwritten (stamped
    persisted, no ``_row_id``) takes, in the same transaction, the row state of the newest active row of its role
    carrying its uid, as a row repaired in place does."""
    if not messages:
        return 0

    def _do(conn) -> int:
        inserted = _append_messages_in_transaction(holder, conn, session_id, messages, **guards)
        for msg in messages:
            if msg.get(RESTORED_FROM_STORE) and msg.get(_DB_PERSISTED_MARKER) and "_row_id" not in msg:
                row = _active_logical_message_row(conn, session_id, msg["role"], message_uid_or_none(msg))
                if row is not None:
                    msg.update({"_row_id": int(row["id"]), "timestamp": row["timestamp"], DB_ROW_SNAPSHOT: transcript_row_snapshot(row)})
                    _restore_row_identity(row, msg)
        return inserted
    return _execute_transcript_write(holder, _do, messages, patience_s=holder._TRANSCRIPT_WRITE_PATIENCE_S)


def _row_outcomes(rows: Sequence[Mapping[str, Any]], count: int) -> tuple[RowOutcome, ...]:
    """The batch's outcomes from the row state the write stamped on each dict and its fresh-row ``count``. Fresh ids
    are minted inside the write, so they are the ``count`` largest; any other row resolved to an existing target:
    ADOPTED when it took a canonical row other than lent metadata, REPAIRED otherwise."""
    fresh = set(sorted({int(row["_row_id"]) for row in rows}, reverse=True)[:count])
    outcomes = []
    for row in rows:
        row_id, canonical = int(row["_row_id"]), row.get("_canonical_row")
        if row_id in fresh:
            disposition = RowDisposition.APPENDED
        elif canonical is not None and not canonical.get("_metadata_only"):
            disposition = RowDisposition.ADOPTED
        else:
            disposition = RowDisposition.REPAIRED
        outcomes.append(RowOutcome(id=MessageId(row_id), disposition=disposition, timestamp=float(row["timestamp"]),
                                   db_row_snapshot=str(row.get(DB_ROW_SNAPSHOT) or ""), canonical_row=canonical,
                                   message_uid=row.get("message_uid"), tool_call_uids=row.get("_tool_call_uids"),
                                   tool_call_uid=row.get("_tool_call_uid")))
    return tuple(outcomes)


class SQLiteMessageRepository:
    """See the ``persistence.conversation.messages`` protocol for the contract each method implements."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    # ── writes ──

    def append(self, session_id: SessionId, message: NewMessage, *,
               turn_lease_holder: Optional[str] = None, turn_lease_ttl_seconds: float = 300.0) -> MessageId:
        """Append one row and bump the session counters in one transaction; returns its id. With ``turn_lease_holder``
        the turn lease on the session's conversation must still name that holder (an expired row that still names it
        is renewed for ``turn_lease_ttl_seconds``), else ``TurnLeaseLost``; ``None`` or an empty holder appends
        unfenced. A live compression lock never blocks an append. A session ended by compression raises
        ``CompressionClosed`` and a missing session row ``SessionRowMissing``."""
        holder = self._store.holder()
        msg = _message_dict(message)
        with _refusals(holder, session_id):
            return MessageId(append_message(holder,
                session_id, message.role, content=message.content, tool_name=message.tool_name,
                tool_calls=msg.get("tool_calls"), tool_call_id=message.tool_call_id, token_count=message.token_count,
                finish_reason=message.finish_reason, reasoning=message.reasoning,
                reasoning_content=message.reasoning_content, reasoning_details=message.reasoning_details,
                codex_reasoning_items=message.codex_reasoning_items, codex_message_items=message.codex_message_items,
                platform_message_id=message.platform_message_id, observed=message.observed,
                effect_disposition=message.effect_disposition, _compressed_summary=message.compressed_summary,
                timestamp=message.timestamp, api_content=message.api_content, display_kind=message.display_kind,
                display_metadata=msg.get("display_metadata"),
                turn_lease_holder=turn_lease_holder, turn_lease_ttl_seconds=turn_lease_ttl_seconds,
                message_uid=message.message_uid))

    def append_batch(self, session_id: SessionId, messages: Sequence[NewMessage], *,
                     turn_lease_holder: Optional[str] = None,
                     chunk_rows: Optional[int] = None, turn_lease_ttl_seconds: float = 300.0) -> BatchAppendResult:
        """Append the batch in one transaction (one per ``chunk_rows`` rows when given) with the same guards as
        ``append``, resolving each row that names a stored row to a repair or adoption instead of a duplicate insert.
        Returns one ``RowOutcome`` per row; an empty batch writes nothing. A chunked batch stamps its tool-call uids
        over the whole batch first, so a result pairs with its call across a chunk boundary.

        On a failure the error raised carries a :class:`BatchAppendProgress` (:func:`batch_progress`): the outcomes
        of the chunks that committed before it and every row's uids, so a caller stamps the committed rows and a
        retry of the batch repairs them instead of appending them again."""
        holder = self._store.holder()
        dicts = [_message_dict(m) for m in messages]
        chunks = [dicts]
        if chunk_rows is not None and len(dicts) > chunk_rows:
            tool_uid_index: dict[str, str] = {}
            for msg in dicts:  # each chunk indexes only its own rows: pair results across chunk boundaries
                _stamp_tool_call_uids(msg, _parse_tool_calls(msg.get("tool_calls")), tool_uid_index)
            chunks = [dicts[start:start + chunk_rows] for start in range(0, len(dicts), chunk_rows)]
        committed: list[RowOutcome] = []
        try:
            with _refusals(holder, session_id):
                for chunk in chunks:  # one write transaction each
                    inserted = _append_chunk(holder,
                        session_id, chunk,
                        turn_lease_holder=turn_lease_holder, turn_lease_ttl_seconds=turn_lease_ttl_seconds)
                    committed.extend(_row_outcomes(chunk, inserted))
        except BaseException as exc:
            exc.batch_progress = BatchAppendProgress(  # ty: ignore[missing-attribute]  # dynamic attachment read by batch_progress()
                outcomes=tuple(committed),
                uids=tuple(
                    RowUids(message_uid=msg.get("message_uid") or None, tool_call_uids=msg.get("_tool_call_uids"),
                            tool_call_uid=msg.get("_tool_call_uid")) for msg in dicts
                ),
            )
            raise
        return BatchAppendResult(outcomes=tuple(committed))

    def append_delegation_delivery(self, session_id: SessionId, delivery: DelegationDelivery) -> MessageId:
        """Record a detached delegation result once as a ``user`` row (display kind ``hidden`` when
        ``presentation_suppressed`` is set, else ``async_delegation_complete``): a row with the same identity in the
        session or its compression ancestors is returned instead. A new insert refuses under a live turn lease
        (``TurnLeaseLost``) or on a session ended by compression (``CompressionClosed``)."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return MessageId(append_delegation_delivery(holder, session_id, delivery.content, dict(delivery.metadata)))

    def append_completion_note(self, session_id: SessionId, admission_id: str, content: str, display_kind: str,
                               metadata: Mapping[str, JsonValue]) -> MessageId:
        """Record an unviewed completion's note once as a ``user`` row, keyed by ``admission_id`` (stored as
        ``metadata.completion_admission``) over the compression lineage, with the guards of
        ``append_delegation_delivery``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return MessageId(append_completion_note(holder, session_id, admission_id, content, display_kind,
                                                       dict(metadata)))

    def replace_transcript(self, session_id: SessionId, messages: Sequence[NewMessage], mode: ReplaceMode, *,
                           reject_active_turn_lease: bool = False) -> ReplaceResult:
        """Replace the live transcript with ``messages`` per ``mode`` in one transaction, counters reset to the
        replacement. With ``reject_active_turn_lease`` a live compression lock (``CompressionInProgress``) or live
        turn lease (``TurnLeaseLost``) refuses and a stale one is removed; a session ended by compression raises
        ``CompressionClosed``."""
        holder = self._store.holder()
        dicts = [_message_dict(m) for m in messages]
        for msg in dicts:  # a replace stamps no ownership version on a row it keeps
            msg.pop(DB_ROW_SNAPSHOT, None)
        with _refusals(holder, session_id):
            replace_messages(holder,
                session_id, dicts, active_only=mode is ReplaceMode.PRESERVE_EXISTING_ARCHIVE,
                archive_dropped=mode is ReplaceMode.ARCHIVE_DROPPED,
                reject_active_turn_lease=reject_active_turn_lease)
            kept = any(m.get("timestamp") is None or not m.get("message_uid") for m in dicts)
            stored = {int(r["id"]): r for r in get_messages(holder, session_id)} if kept else {}
        return ReplaceResult(rows=tuple(_stamp(m, stored) for m in dicts))

    def rewind_user_turn(self, session_id: SessionId, user_ordinal: int, *,
                         warm_history: Optional[Sequence[Mapping[str, Any]]] = None, require_retryable: bool = False,
                         require_composite: bool = False, adopt_row_ids: bool = False) -> UserTurnRewind:
        """Deactivate the ``user_ordinal``-th user-originated turn of the active transcript and every later active row
        (negative ordinals count from the newest), keeping a composite carrier's handoff scaffold as the new head.
        Runs the ``plan_user_turn_rewind`` checks, then one write that pins the planned active ids and target content
        (``RewindRefused`` on a change) under the transcript write guards."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            outcome = rewind_user_turn(holder,
                session_id, user_ordinal, warm_history=None if warm_history is None else [dict(m) for m in warm_history],
                require_retryable=require_retryable, require_composite=require_composite, adopt_row_ids=adopt_row_ids)
        return UserTurnRewind(prefix=tuple(outcome.prefix), live_view=outcome.live_view, live_text=outcome.live_text,
                              rewound_count=outcome.rewound_count, turns_undone=outcome.turns_undone)

    def retain_refused_turn_for_display(self, session_id: SessionId, *, notice: str,
                                        boundary_row_id: Optional[MessageId] = None) -> bool:
        """Take a safety-refused turn out of the model context while its user row stays in the display projection. The
        target is ``boundary_row_id`` when it is an active ``user`` row of the session, else the newest
        user-originated turn (``False`` when there is none). In one write, under the transcript write guards of
        ``rewind_user_turn`` and pinned to the active ids read before it (``RewindRefused`` on a change), the target
        and every later active row are rewound (a composite carrier's handoff scaffold becomes the new head,
        ``rewind_count`` and the counters move as a rewind's), and the target row is shown again as compacted history
        with display kind ``CONTENT_REFUSED_DISPLAY_KIND`` and ``{"notice": notice}`` under
        ``CONTENT_REFUSED_METADATA_KEY`` in its display metadata. Returns True when a turn was retained."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return retain_refused_turn_for_display(holder, session_id, notice=notice, boundary_row_id=boundary_row_id)

    def compact(self, session_id: SessionId, replacement: Sequence[NewMessage], *,
                watermark: Optional[Watermark] = None, carried_tail_count: int = 0,
                lock_holder: Optional[str] = None, model_config_patch: Optional[Mapping[str, JsonValue]] = None,
                carried: Sequence[HeldMessage] = (), coverage: Optional[HeldCoverage] = None,
                held_for_cas: Optional[Sequence[HeldMessage]] = None) -> CompactionResult:
        """Archive the active rows and insert ``replacement`` as the live transcript in one transaction, cloning rows
        newer than ``watermark`` (or outside a ``coverage`` proof that holds) after it and merging
        ``model_config_patch``. With ``lock_holder`` the compression lock on the session must be live and name that
        holder (an expired lock is lost, never renewed), else ``CompressionInProgress``; ``None`` compacts unfenced.
        A rewritten ``held_for_cas`` row raises ``HeldRowRewritten``; both refusals come before any row moves.

        A row that would be cloned but that a replacement message already carries is not cloned. The replacement must
        name the row (``repair_target``, else ``message_uid``, with the row's role, content, tool call id and tool
        calls) and replay as it (its ``api_content`` and reasoning sidecars); that row is rewound, and the positional
        rewind of the carried tail's originals takes one row fewer for each of the last ``carried_tail_count``
        replacement messages that carries a row. A replacement still unclaimed that names the row (``repair_target``
        with the row's uid, else the uid alone, the uid on no other row of the tail and no active row outside it)
        claims it weakly when the compressor's rewrite explains the difference: image parts replaced by text parts,
        or, for a copy carrying the row's current ``db_row_snapshot``, the row's text kept as whole lines inside a
        longer text. A weakly claimed row is archived as compacted history instead of rewound. Each replacement
        claims at most one row; anything unproven is cloned."""
        holder = self._store.holder()
        dicts = [_message_dict(m) for m in replacement]
        with _refusals(holder, session_id):
            active = archive_and_compact(holder,
                session_id, dicts, model_config_patch=None if model_config_patch is None else dict(model_config_patch),
                watermark=None if watermark is None else int(watermark.last_active or 0),
                lock_holder=lock_holder, tail_count=carried_tail_count,
                carried_messages=[_held_dict(m) for m in carried] or None,
                covered_ids=None if coverage is None else [int(i) for i in coverage.covered_ids],
                unresolved_held=None if coverage is None else [_held_dict(m) for m in coverage.unresolved],
                held_for_cas=None if held_for_cas is None else [_held_dict(m) for m in held_for_cas])
        return CompactionResult(active_count=active, rows=tuple(_stamp(m, {}) for m in dicts))

    def rewrite_pruned_rows(self, session_id: SessionId, changes: Sequence[PrunedRowChange], *,
                            model_config_patch: Optional[Mapping[str, JsonValue]] = None,
                            turn_lease_holder: Optional[str] = None,
                            turn_lease_ttl_seconds: float = 300.0) -> PruneRewriteResult:
        """Rewrite each pruned row in place (an archived twin keeps its old body) and merge ``model_config_patch``, in
        one transaction. With ``turn_lease_holder`` the turn lease on the session's conversation must still name that
        holder (an expired lease that still names it is renewed for ``max(0.1, turn_lease_ttl_seconds)``), else
        ``TurnLeaseLost`` before any other check; ``None`` or an empty holder rewrites unfenced. Only the columns
        where ``replacement`` differs from ``before`` are written (a column ``replacement`` drops is written empty),
        and a change with none rewrites nothing. A row that cannot be named exactly raises ``PruneRowUnresolved`` and
        one another writer changed ``PruneRowStale``, before any write; a refused rewrite renews no lease."""
        holder = self._store.holder()
        pairs = [(_pruned_original(c), _message_dict(c.replacement)) for c in changes]
        for _, replacement in pairs:
            replacement.pop(DB_ROW_SNAPSHOT, None)
        with _refusals(holder, session_id):
            rewritten = rewrite_pruned_rows(holder,
                session_id, pairs, model_config_patch=None if model_config_patch is None else dict(model_config_patch),
                turn_lease_holder=turn_lease_holder, turn_lease_ttl_seconds=turn_lease_ttl_seconds)
        return PruneRewriteResult(rewritten=rewritten,
                                  snapshots=tuple(replacement.get(DB_ROW_SNAPSHOT) for _, replacement in pairs))

    def purge_stale_tool_call_markers(self, *, dry_run: bool = False, backup: bool = True) -> MarkerPurgeReport:
        """Clear the content of every assistant row in the scope that has tool calls and whose stripped content is a
        bare tool-call marker. ``dry_run`` only reports; ``backup`` takes a physical snapshot first when the backend
        has one and a row will change."""
        holder = self._store.holder()
        with _refusals(holder):
            report = purge_stale_tool_call_markers(holder, dry_run=dry_run, backup=backup)
        return MarkerPurgeReport(dry_run=report["dry_run"], rows_affected=report["rows_affected"],
                                 row_ids=tuple(MessageId(i) for i in report["row_ids"]),
                                 backup_path=report["backup_path"])

    def set_user_message_content(self, session_id: SessionId, message_id: MessageId, content: JsonValue, display_metadata: Optional[Mapping[str, JsonValue]] = None) -> bool:
        """Rewrite the content of one active ``user`` row of the session; False when no such row. With
        ``display_metadata`` the same write also merge-patches it into the row's display metadata (its keys win, a
        ``None`` value removes the key, keys another writer added such as reactions stay) and clears its
        ``api_content`` sidecar, so the replay sends the new content."""
        holder = self._store.holder()
        metadata = dict(display_metadata) if display_metadata is not None else None
        with _refusals(holder, session_id):
            return bool(set_user_message_content(holder, session_id, message_id, content, metadata))

    def deactivate_message(self, session_id: SessionId, message_id: MessageId) -> bool:
        """Mark one row of the session rewound (an inactive row stays as it is); False for a row outside the session."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return bool(deactivate_message(holder, session_id, message_id))

    def deactivate_messages_by_display_kind(self, session_id: SessionId, display_kind: str) -> int:
        """Mark every active row of the session with ``display_kind`` rewound; returns the rows changed."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return deactivate_messages_by_display_kind(holder, session_id, display_kind)

    def set_latest_matching_message_display_kind(self, session_id: SessionId, *, role: str, content: str,
                                                 display_kind: str,
                                                 display_metadata: Optional[Mapping[str, JsonValue]] = None) -> bool:
        """Stamp ``display_kind`` and replace ``display_metadata`` on the newest active row with this role and content;
        False when none matches or an argument is empty."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return set_latest_matching_message_display_kind(holder,
                session_id, role=role, content=content, display_kind=display_kind,
                display_metadata=None if display_metadata is None else dict(display_metadata))

    def set_latest_user_api_content(self, session_id: SessionId, content: JsonValue, api_content: str) -> bool:
        """Stamp ``api_content`` on the newest active ``user`` row when its content equals ``content``; False otherwise.
        Only safe when the caller knows that row is the message it sent; ``set_message_api_content`` addresses a row
        by id."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return bool(set_latest_user_api_content(holder, session_id, content, api_content))

    def set_message_api_content(self, session_id: SessionId, message_id: MessageId, content: JsonValue,
                                api_content: str) -> bool:
        """Stamp ``api_content`` on one active ``user`` row of the session whose content equals ``content``; False
        otherwise."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return bool(set_message_api_content(holder, session_id, message_id, content, api_content))

    def record_compression_cooldown(self, session_id: SessionId, until: float, error: Optional[str] = None) -> None:
        """Record a compression-failure cooldown: the deadline keeps the later of the stored and given one, the error
        takes the latest. Store failures are logged, never raised."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            record_compression_failure_cooldown(holder, session_id, until, error)

    def clear_compression_cooldown(self, session_id: SessionId) -> None:
        """Clear the cooldown deadline and error. Store failures are logged, never raised."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            clear_compression_failure_cooldown(holder, session_id)

    def restore_compression_cooldown(self, session_id: SessionId, snapshot: CooldownSnapshot) -> None:
        """Write an exact snapshot back and verify it; an absent snapshot over an existing row, or a failed
        verification, raises ``CooldownRestoreRefused``. A session row that vanished is not an error."""
        holder = self._store.holder()
        row = {"session_exists": snapshot.present, "cooldown_until": snapshot.until, "error": snapshot.error}
        try:
            with _refusals(holder, session_id):
                restore_compression_failure_cooldown_row(holder, session_id, row)
        except RuntimeError as exc:
            if isinstance(exc, PersistenceError):
                raise
            raise CooldownRestoreRefused(session_id, str(exc)) from exc

    def set_reaction(self, session_id: SessionId, message_id: MessageId, emoji: Optional[str], *,
                     author: str) -> Optional[tuple[Reaction, ...]]:
        """Set, replace or clear (same emoji again, or ``None``) ``author``'s one reaction on a row the session's
        display resume shows, and return the row's reactions after the write; ``None`` for any other row, with
        nothing written."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            reactions = set_message_reaction(holder, session_id, message_id, emoji, author=author)
        if reactions is None:
            return None
        return tuple(Reaction(emoji=str(r.get("emoji") or ""), author=str(r.get("author") or ""), at=float(r.get("at") or 0.0),
                              seen=bool(r.get("seen")))
                     for r in reactions)

    def take_unseen_reactions(self, session_id: SessionId, *, author: str = "user") -> tuple[UnseenReaction, ...]:
        """Return ``author``'s not yet announced reactions on the active and compaction-archived rows of the session's
        resume lineage, in row order, and mark them seen in the same transaction."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            pending = take_unseen_reactions(holder, session_id, author=author)
        return tuple(UnseenReaction(row_id=MessageId(p["row_id"]), role=p["role"], emoji=p["emoji"], text=p["text"])
                     for p in pending)

    # ── reads ──

    def read_transcript(self, session_id: SessionId, request: TranscriptRead = TranscriptRead()) -> tuple[TranscriptRow, ...]:
        """The stored rows ``request`` selects, chronological; ``DISPLAY`` pages logical messages (one per display
        identity, the live row preferred, then the newest)."""
        return self.read_transcript_page(session_id, request).rows

    def read_transcript_page(self, session_id: SessionId, request: TranscriptRead = TranscriptRead()) -> TranscriptPage:
        """One chronological page selected by ``request``, plus ``has_more`` and (for ``latest`` reads with older rows
        remaining) a backward ``next_cursor``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            rows, has_more, next_cursor = get_messages_page(
                holder,
                session_id,
                view=request.view,
                limit=request.limit,
                offset=request.offset,
                latest=request.latest,
                after_id=None if request.after_id is None else int(request.after_id),
                before_cursor=request.before_cursor,
                include_ancestors=request.include_lineage,
                tool_preview_chars=request.tool_preview_chars,
                extra_whole_tool_names=request.extra_whole_tool_names,
            )
        return TranscriptPage(
            rows=tuple(_transcript_row(row) for row in rows),
            has_more=has_more,
            next_cursor=next_cursor,
        )

    def active_message_ids(self, session_id: SessionId) -> tuple[MessageId, ...]:
        """The session's active row ids in order."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return tuple(MessageId(i) for i in get_active_message_ids(holder, session_id))

    def active_watermark(self, session_id: SessionId) -> Watermark:
        """The newest active row id, ``Watermark(None)`` when the session has no active row."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            last = get_active_message_watermark(holder, session_id)
        return Watermark(MessageId(last) if last else None)

    def count_all(self) -> int:
        """Every stored transcript row in the scope, of every session and visibility."""
        holder = self._store.holder()
        with _refusals(holder):
            return message_count(holder)

    def display_count(self, session_id: SessionId) -> int:
        """How many logical messages a display read of this session shows."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return display_message_count(holder, session_id)

    def conversation_revision(self, session_id: SessionId, *, include_lineage: bool = False) -> ConversationRevision:
        """The fingerprint of the session's live rows (with ``include_lineage``, of its resume lineage); any append,
        rewind, compaction or in-place rewrite changes it."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            ids, count, max_id, revision = conversation_revision(holder, session_id, include_ancestors=include_lineage)
        return ConversationRevision(lineage_ids=tuple(SessionId(i) for i in ids), active_count=count,
                                    max_active_id=max_id, transcript_revision=revision)

    def read_conversation(self, session_id: SessionId,
                          request: ConversationRequest = ConversationRequest()) -> tuple[ConversationMessage, ...]:
        """The replay projection of the session shaped by ``request``, after the shared projection policy; the stored
        rows are never changed by the read."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            messages = get_messages_as_conversation(holder,
                session_id, include_ancestors=request.include_lineage,
                include_inactive=request.view is TranscriptView.ALL, repair_alternation=request.repair_alternation,
                include_row_ids=request.include_row_ids, include_compacted=request.view is TranscriptView.DISPLAY)
        return _conversation(messages)

    def read_resume_conversations(self, session_id: SessionId) -> ResumeConversations:
        """Both resume projections from one read, each equal to its separate ``read_conversation``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            model, display = get_resume_conversations(holder, session_id)
        return ResumeConversations(model=_conversation(model), display=_conversation(display))

    def assert_resume_safe(self, session_id: SessionId, *, max_messages: int, tip_only: bool = False) -> int:
        """Count the rows a resume would load (the lineage display set, or with ``tip_only`` the tip's active rows) up
        to ``max_messages + 1`` and raise ``ResumeTooLarge`` above the limit. ``max_messages`` 0 returns 0 without
        counting; a negative limit is a ``ValueError``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return assert_resume_safe(holder, session_id, max_messages, tip_only=tip_only)

    def read_around(self, session_id: SessionId, anchor: MessageId, *, window: int = 5) -> AnchoredWindow:
        """Up to ``window`` rows of every visibility either side of ``anchor``; an anchor outside the session reads an
        empty window."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            around = get_messages_around(holder, session_id, anchor, window=window)
        return AnchoredWindow(window=tuple(_message_record(r) for r in around["window"]),
                              before=around["messages_before"], after=around["messages_after"])

    def read_anchored_view(self, session_id: SessionId, anchor: MessageId, *, window: int = 5, bookend: int = 3,
                           keep_roles: Optional[tuple[str, ...]] = ("user", "assistant")) -> AnchoredView:
        """``read_around`` filtered to ``keep_roles`` (``None`` keeps every role) plus the session bookends outside the
        window."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            view = get_anchored_view(holder, session_id, anchor, window=window, bookend=bookend, keep_roles=keep_roles)
        return AnchoredView(
            window=tuple(_message_record(r) for r in view["window"]), before=view["messages_before"],
            after=view["messages_after"], bookend_start=tuple(_message_record(r) for r in view["bookend_start"]),
            bookend_end=tuple(_message_record(r) for r in view["bookend_end"]))

    def find_pr_url_hits(self, session_ids: Sequence[SessionId]) -> tuple[PrUrlHit, ...]:
        """Tool rows of the named sessions whose content contains ``/pull/``, oldest first."""
        holder = self._store.holder()
        with _refusals(holder):
            hits = find_pr_url_messages(holder, list(session_ids))
        return tuple(PrUrlHit(session_id=SessionId(h["session_id"]), content=h["content"]) for h in hits)

    def latest_todo_result(self, session_id: SessionId, *, max_chars: int) -> Optional[str]:
        """The newest valid paired todo tool result of at most ``max_chars`` characters in the session's visible
        lineage, or ``None``. A result one of whose copies (same display identity or uid) was removed later in the
        lineage is skipped, as display reads hide it: an undo in a compression child keeps the parent's copy of that
        plan from coming back."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return get_latest_todo_result(holder, session_id, max_chars=max_chars)

    def read_session_timeline(self, session_id: SessionId, *, limit: int = 500,
                              after_row_id: int = 0) -> SessionTimeline:
        """The session's human prompts in display order after the ``after_row_id`` cursor, at most ``limit``, from one
        snapshot."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            result = timeline.get_session_timeline(holder, session_id, limit=limit, after_row_id=after_row_id)
        page = result["pagination"]
        return SessionTimeline(
            entries=tuple(TimelineEntry(row_id=MessageId(e["row_id"]), preview=e["preview"], timestamp=e["timestamp"])
                          for e in result["entries"]),
            limit=page["limit"], after_row_id=page["after_row_id"], returned=page["returned"], total=page["total"],
            has_more=page["has_more"], next_cursor=page["next_cursor"])

    def read_prompt_page(
        self,
        session_id: SessionId,
        row_id: MessageId,
        *,
        limit: int = 120,
        tool_preview_chars: Optional[int] = None,
        extra_whole_tool_names: frozenset[str] = frozenset(),
    ) -> Optional[PromptPage]:
        """At most ``limit`` display rows starting at the human prompt ``row_id``; ``None`` when that row is not a
        displayed prompt."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            result = timeline.get_session_messages_around(
                holder, session_id, row_id, limit=limit,
                tool_preview_chars=tool_preview_chars, extra_whole_tool_names=extra_whole_tool_names)
        if result is None:
            return None
        page = result["pagination"]
        return PromptPage(messages=tuple(_transcript_row(r) for r in result["messages"]), row_id=MessageId(page["row_id"]),
                          limit=page["limit"], returned=page["returned"], offset=page["offset"], total=page["total"],
                          has_older=page["has_older"], has_newer=page["has_newer"])

    def read_display_message(
        self,
        session_id: SessionId,
        message_id: MessageId,
        *,
        include_lineage: bool = True,
    ) -> Optional[TranscriptRow]:
        """One display-visible stored row of ``session_id`` (or its resume lineage when ``include_lineage``) with its
        full, untruncated content; ``None`` when absent, rewound, model-only, or owned by another session."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            row = get_display_message(holder, session_id, int(message_id), include_ancestors=include_lineage)
        return None if row is None else _transcript_row(row)

    def latest_conversation_role(self, session_id: SessionId) -> Optional[str]:
        """The role of the newest active row that is not ``session_meta`` or ``system``, or ``None``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return latest_conversation_role(holder, session_id)

    def latest_dialogue_message(self, session_id: SessionId) -> Optional[str]:
        # Read with the writer connection's 1 s lock wait.
        """The content of the newest active ``user`` or ``assistant`` row whose content is not empty after trimming
        spaces, or ``None``: the stored cell unchanged."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            with holder._read_ctx_with_timeout(1.0) as conn:
                row = conn.execute(
                    "SELECT content FROM messages"
                    " WHERE session_id = ? AND role IN ('user', 'assistant')"
                    " AND active = 1 AND content IS NOT NULL AND TRIM(content) != ''"
                    " ORDER BY id DESC LIMIT 1",
                    (session_id,)).fetchone()
        return row[0] if row else None

    def message_storage_state(self, message_id: MessageId) -> Optional[MessageStorageState]:
        """The owning session, visibility and ``superseded`` flag of the row ``message_id`` names in the scope, or
        ``None``."""
        if not message_id:
            return None
        # Read with the writer connection's 1 s lock wait.
        holder = self._store.holder()
        with _refusals(holder):
            with holder._read_ctx_with_timeout(1.0) as conn:
                row = conn.execute(
                    f"SELECT m.session_id, m.active, m.compacted, {SUPERSEDED_ORIGINAL_SQL} AS superseded"
                    " FROM messages m WHERE m.id = ?", (message_id,)).fetchone()
        if row is None:
            return None
        return MessageStorageState(session_id=SessionId(row["session_id"]),
                                   visibility=_visibility(row["active"], row["compacted"]), superseded=bool(row["superseded"]))

    def latest_row_id(self, session_id: SessionId, *, role: str = "user", offset: int = 0,
                      require_text: bool = True) -> Optional[MessageId]:
        """The id of the newest active row of ``role``, ``offset`` rows back, skipping rows without text when
        ``require_text``; ``None`` when there is none or ``role`` is not ``user``/``assistant`` or ``offset`` is
        negative."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            row_id = latest_message_row_id(holder, session_id, role=role, offset=offset, require_text=require_text)
        return None if row_id is None else MessageId(row_id)

    def message_role(self, session_id: SessionId, message_id: MessageId) -> Optional[str]:
        """The role of the active row ``message_id`` in the session, or ``None``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return get_message_role(holder, session_id, message_id)

    def resolve_active_row_id(self, session_id: SessionId, message_id: MessageId) -> Optional[MessageId]:
        """The row itself while it is active, else the single active clone a compaction made of it, else ``None``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            row_id = resolve_active_row_id(holder, session_id, message_id)
        return None if row_id is None else MessageId(row_id)

    def rewritten_held_row_ids(self, session_id: SessionId, held: Sequence[HeldMessage]) -> tuple[MessageId, ...]:
        """Ids of held messages whose active row no longer holds what the message holds (the compare
        ``compact(held_for_cas=)`` runs in its transaction); absent and inactive rows are not reported."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return tuple(MessageId(i) for i in rewritten_held_row_ids(holder, session_id, [_held_dict(m) for m in held]))

    def plan_user_turn_rewind(self, session_id: SessionId, user_ordinal: int, *,
                              warm_history: Optional[Sequence[Mapping[str, Any]]] = None,
                              require_retryable: bool = False, require_composite: bool = False) -> RewindPlan:
        """Every read and check of ``rewind_user_turn`` without the write: ``RewindTargetUnavailable`` when no
        rewindable turn is at the ordinal, ``RewindRefused`` when the warm history disagrees with the durable one or
        the target has no row identity, ``ValueError`` when ``require_retryable`` and the turn cannot be re-sent."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            plan = plan_user_turn_rewind(holder,
                session_id, user_ordinal, warm_history=None if warm_history is None else [dict(m) for m in warm_history],
                require_retryable=require_retryable, require_composite=require_composite)
        return RewindPlan(
            target_row_id=MessageId(plan.target_row_id),
            expected_active_ids=tuple(MessageId(i) for i in plan.expected_active_ids),
            expected_target_content=plan.expected_target_content, scaffold=plan.scaffold, prefix=tuple(plan.prefix),
            durable_prefix=tuple(plan.durable_prefix), live_view=plan.live_view, live_text=plan.live_text,
            durable_user=tuple(plan.durable_user), user_ordinal=plan.user_ordinal)

    def has_platform_message_id(self, session_id: SessionId, platform_message_id: str) -> bool:
        """Whether any row of the session, of any visibility, carries the platform message id."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return has_platform_message_id(holder, session_id, platform_message_id)

    def has_gateway_input_owner(self, session_id: SessionId, owner: str) -> bool:
        """Whether an unobserved active or compaction-archived ``user`` row of the session carries
        ``display_metadata.gateway_input_owner == owner``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return has_gateway_input_owner(holder, session_id, owner)

    def gateway_input_owner_row(self, session_id: SessionId, owner: str) -> Optional[MessageId]:
        """The id of the newest unobserved active ``user`` row of the session carrying
        ``display_metadata.gateway_input_owner == owner``, or ``None``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            row_id = gateway_input_owner_row(holder, session_id, owner)
        return None if row_id is None else MessageId(row_id)

    def latest_conversation_boundary(self, peer: ConversationPeer) -> Optional[int]:
        """The peer's conversation generation (reset boundaries crossed by its sessions), or ``None`` when never reset
        or a peer component is empty."""
        holder = self._store.holder()
        with _refusals(holder):
            return latest_conversation_boundary(holder, peer.session_key, peer.source)

    def read_compression_cooldown(self, session_id: SessionId, at: float) -> Optional[CompressionCooldown]:
        """The cooldown still running at ``at``, or ``None``."""
        snapshot = self.read_compression_cooldown_snapshot(session_id)
        if snapshot.until is None or float(snapshot.until) <= at:
            return None
        return CompressionCooldown(until=float(snapshot.until), error=snapshot.error)

    def read_compression_cooldown_snapshot(self, session_id: SessionId) -> CooldownSnapshot:
        """The stored cooldown columns without expiry filtering; an absent session reads an absent snapshot."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            row = get_compression_failure_cooldown_row(holder, session_id)
        if not row["session_exists"]:
            return CooldownSnapshot(present=False)
        return CooldownSnapshot(present=True, until=row["cooldown_until"], error=row["error"])

    def terminal_tool_call_payloads(self, *, since_ts: float) -> Iterator[tuple[str, str]]:
        """``(session_id, tool_calls)``: the stored ``tool_calls`` JSON of assistant rows since ``since_ts`` whose
        payload holds ``terminal`` in any ASCII case, with the row's session, streamed in batches inside one read
        that ends when the iterator is exhausted or closed; the caller picks the ``terminal`` calls out of each
        payload."""
        holder = self._store.holder()
        with _refusals(holder):
            with holder._read_ctx() as conn:
                cur = conn.execute(
                    "SELECT session_id, tool_calls FROM messages WHERE role='assistant' AND tool_calls IS NOT NULL "
                    "AND tool_calls LIKE '%terminal%' AND timestamp >= ?",
                    (since_ts,),
                )
                while rows := cur.fetchmany(2000):
                    yield from ((session_id, raw) for session_id, raw in rows)

    def blocked_tool_result_payloads(self, *, since_ts: float) -> Iterator[tuple[str, str, Optional[str], Optional[str]]]:
        """``(session_id, tool_call_id, tool_name, content)`` of the tool rows with a call id since ``since_ts`` whose
        stored text content holds ``BLOCKED`` or ``approval`` in any ASCII case, in no defined order, streamed in
        batches inside one read that ends when the iterator is exhausted or closed."""
        holder = self._store.holder()
        with _refusals(holder):
            with holder._read_ctx() as conn:
                cur = conn.execute(
                    "SELECT session_id, tool_call_id, tool_name, content FROM messages "
                    "WHERE role='tool' AND tool_call_id IS NOT NULL AND timestamp >= ? "
                    "AND (content LIKE '%BLOCKED%' OR content LIKE '%approval%')",
                    (since_ts,),
                )
                while rows := cur.fetchmany(2000):
                    yield from (tuple(row) for row in rows)

    def has_any_message(self) -> bool:
        """Whether the scope holds any transcript row (False when the store has no transcript table yet)."""
        holder = self._store.holder()
        with _refusals(holder):
            with holder._read_ctx() as conn:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone() is None:
                    return False
                return conn.execute("SELECT 1 FROM messages LIMIT 1").fetchone() is not None

    def spillover_reference_rows(self) -> Iterator[tuple[Optional[str], Optional[str]]]:
        # No row cap: a capped read answered "unknown" past it and the sweep then kept every file for good.
        """``(content, api_content)`` of every row that references spilled-over tool results or proactive-prune
        originals (``session_rules.media.ARCHIVE_POINTER_MARKERS``), in no defined order, streamed in batches inside
        one read that ends when the iterator is exhausted or closed: no row cap, so memory is bounded by what the
        caller keeps."""
        holder = self._store.holder()
        with _refusals(holder):
            with holder._read_ctx() as conn:
                cur = conn.execute(f"SELECT content, api_content FROM messages WHERE {SPILLOVER_SQL_FILTER}")
                while rows := cur.fetchmany(2000):
                    yield from ((content, api_content) for content, api_content in rows)

    def read_snapshot(self) -> ContextManager[ReadCheck]:
        """Every read this thread makes through this store inside the block sees one generation of the scope: one read
        transaction where the backend has one to give (``ReadCheck.pinned``), whose ``consistent()`` turns false when
        it ended early, so the caller reads again. Without one each read is its own and ``consistent()`` is false
        once any write landed since the block began, so the reads saw one generation exactly when it is true. No lock
        is held across the block, and a write from inside it never waits on the block. Re-entrant."""
        return self._store.holder().transcript_read_snapshot()

    def display_index_complete(self, session_id: SessionId) -> bool:
        """Whether every displayed row of the segment has its display slot, so a segment page skips none: a rewrite of a
        row's content or display kind clears its slot until ``ensure_display_index`` runs. A store without a display
        index reads False."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return stored_reads.transcript_display_index_complete(holder, session_id)

    def ensure_display_index(self, session_id: SessionId) -> bool:
        """Give every displayed row of the segment its display slot (a write when one is missing); False when the store
        cannot (a read-only store missing slots)."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return _ensure_display_order(holder, session_id)

    def display_generations(self, session_id: SessionId, lineage_ids: Sequence[SessionId]) -> tuple[PagedMessage, ...]:
        """The display set of the lineage ``lineage_ids`` (root first) for ``session_id``, its tip: the deduped display
        read across every segment (each logical message once, a message whose newest copy was removed not at all), as
        a resume shows it, row ids included, the stored rows and the removed rows' identities read as one generation;
        ``position`` is each message's ``durable_id``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            found = stored_reads.display_generations(holder, session_id, [str(sid) for sid in lineage_ids])
        return tuple(PagedMessage(message=ConversationMessage.from_openai_message(message), position=int(durable),
                                  durable_id=MessageId(int(durable))) for message, durable in found)

    def transcript_segment_page(self, session_id: SessionId, *, latest: bool, after: Optional[tuple[int, int]], count: int,
                                inclusive: bool = False) -> SegmentPage:
        """One keyset page of the segment's display index in one read transaction. ``after``: ``(position, durable_id)``
        of the cursor's message; the page starts at that message's current slot (its newest shown copy, else the live
        summary carrier that wraps it, else the row itself while shown), else at ``position`` when it was rewound or
        deleted, and holds ``count`` slots past it in reading order (newest first when ``latest``), from it when
        ``inclusive``."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            found, full, edge, start = stored_reads.segment_page_messages(
                holder, session_id, latest=latest, after=None if after is None else (int(after[0]), int(after[1])),
                count=count, inclusive=inclusive)
        return SegmentPage(messages=tuple(PagedMessage(message=ConversationMessage.from_openai_message(message),
                                                       position=int(position), durable_id=MessageId(int(durable)))
                                          for message, (position, durable) in found),
                           full=full, edge=None if edge is None else (int(edge[0]), int(edge[1])), start=start)

    def transcript_handoff_rows(self, shown_ids: Sequence[MessageId], segment_ids: Sequence[SessionId]) -> Mapping[MessageId, tuple[TranscriptRow, ...]]:
        """For each display row of ``shown_ids`` (rows of the lineage ``segment_ids``), in id order, the stored rows
        that can hold a compaction handoff: the row itself when it can, and every earlier stored copy of its message
        (same ``message_uid``) that can. A row can hold one when it is a user or assistant row flagged as a summary
        or whose text holds a compaction marker; the caller confirms each. Rows without candidates are absent."""
        holder = self._store.holder()
        with _refusals(holder):
            found = stored_reads.transcript_handoff_rows(holder, [int(i) for i in shown_ids], [str(s) for s in segment_ids])
        return {MessageId(shown): tuple(_transcript_row(row) for row in rows) for shown, rows in found.items()}

    def transcript_handoffs_shown_before(self, session_id: SessionId, before: int, handoffs: Sequence[tuple[Optional[str], JsonValue]]) -> tuple[TranscriptRow, ...]:
        """The stored copies of ``handoffs`` (``(message_uid or None, content)``; a uid-less one matched by its stored
        content) that a row of the segment's display set at a slot below ``before`` holds, as
        ``transcript_handoff_rows`` finds them: the row itself or an earlier copy of its message, the row being its
        slot's chosen display row. In id order."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            rows = stored_reads.transcript_handoffs_shown_before(holder, session_id, before, handoffs)
        return tuple(_transcript_row(row) for row in rows)

    def transcript_tool_calls_before(self, segment_ids: Sequence[SessionId], before_id: MessageId, *, limit: int = 16) -> tuple[tuple[Optional[str], Optional[str]], ...]:
        """``(tool_calls, tool_call_uids)`` as stored (JSON text) of the ``limit`` newest assistant rows with tool calls
        among ``segment_ids`` below row id ``before_id``, of every visibility, nearest first."""
        holder = self._store.holder()
        with _refusals(holder):
            return tuple(stored_reads.transcript_tool_calls_before(holder, [str(s) for s in segment_ids], int(before_id), limit))

    def transcript_cursor_state(self, session_id: SessionId, through_id: MessageId, lineage_ids: Sequence[SessionId]) -> tuple[int, int, int]:
        """``(live rows, inactive rows, transcript revision)`` over ``lineage_ids``: the session's own live rows with id
        at most ``through_id`` plus every live row of the other segments, every inactive row, and the summed
        per-session revision. An append to the session moves none of them; a compaction or rewind moves the second, a
        deletion of a counted row the first, an in-place rewrite of a displayed row (a reaction, a display kind) the
        third."""
        holder = self._store.holder()
        with _refusals(holder, session_id):
            return stored_reads.transcript_cursor_state(holder, session_id, int(through_id), [str(s) for s in lineage_ids])


register_repository("messages", SQLiteMessageRepository)
