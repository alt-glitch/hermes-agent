"""``SQLiteLineageRepository`` on SQLite: the compression chain walks, the compression write side and the durable compressor
counters, through the compression and message store functions."""

from __future__ import annotations

import sqlite3
from typing import Mapping, Optional, Sequence

from persistence import CompressionPublishRefused, Conflict, MessageId, SessionId
from persistence.conversation.lineage import CompressionChild
from persistence.conversation.messages import ConversationMessage, NewMessage, RowStamp
from persistence.conversation.sessions import SessionRecord

from .._backend import SQLiteStore, register_repository
from ._store.compression import (
    get_compression_chain, get_compression_fallback_streak,
    get_compression_ineffective_count, get_compression_lineage, get_compression_overload_streak,
    get_compression_recovery_deadline, get_compression_tip, get_tool_rotation_root, increment_compression_overload_streak,
    publish_compression_child, reopen_orphaned_compression_session, set_compression_fallback_streak,
    set_compression_ineffective_count, set_compression_overload_streak, set_compression_recovery_deadline,
    stamp_legacy_compression_chains,
)
from ._store.messages import (
    _resume_lineage_ids, get_ancestor_display_prefix, get_conversation_root, is_explicit_fork_child,
    resolve_resume_session_id,
)
from ._store.sessions import delegate_descendant_ids
from ._store.stored_reads import session_current_segments, transcript_lineage_ids
from ._errors import refusals
from .messages import _message_dict, _stamp

__all__ = ["SQLiteLineageRepository"]


class SQLiteLineageRepository:
    """Lineage walks and the compression write side over the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    # ── writes ────────────────────────────────────────────────────────────────

    def publish_compression_child(
        self, parent_session_id: SessionId, child: CompressionChild, handoff: Sequence[NewMessage], *,
        compression_lock_holder: Optional[str] = None, require_compression_lease: bool = True,
        require_lease_refresh: bool = False, lease_ttl_seconds: float = 300.0, watermark: Optional[MessageId] = None,
        watermark_ceiling: Optional[MessageId] = None,
    ) -> tuple[RowStamp, ...]:
        """End the parent by compression and publish ``child`` carrying ``handoff`` as its transcript, plus the parent's
        active rows in ``(watermark, watermark_ceiling]`` cloned after it, in one transaction; returns one
        ``RowStamp`` per handoff row. A lease not held by ``compression_lock_holder`` (refreshed first with
        ``require_lease_refresh``) raises ``CompressionBusy``; a missing parent, a parent ended deliberately (an
        automatic end stamp is cleared instead), an empty handoff or a parent closed concurrently raises
        ``CompressionPublishRefused``; a child id that already exists raises ``Conflict`` on the session."""
        holder = self._store.holder()
        messages = [_message_dict(message) for message in handoff]
        with refusals(holder, parent_session_id):
            try:
                publish_compression_child(holder,
                    parent_session_id=parent_session_id, child_session_id=child.session_id, source=child.source,
                    messages=messages, model=child.model,
                    model_config=dict(child.model_config) if child.model_config is not None else None,
                    system_prompt=child.system_prompt, cwd=child.cwd, profile_name=child.profile_name,
                    compression_lock_holder=compression_lock_holder,
                    require_compression_lease=require_compression_lease, require_lease_refresh=require_lease_refresh,
                    lease_ttl_seconds=lease_ttl_seconds,
                    watermark=int(watermark) if watermark is not None else None,
                    watermark_ceiling=int(watermark_ceiling) if watermark_ceiling is not None else None)
            except sqlite3.IntegrityError as exc:
                if "sessions.id" not in str(exc):
                    raise
                raise Conflict("session", str(child.session_id)) from exc
            except RuntimeError as exc:
                # The store's precondition refusals are plain RuntimeErrors; its typed refusals subclass it.
                if type(exc) is not RuntimeError:
                    raise
                raise CompressionPublishRefused(parent_session_id, str(exc)) from exc
        return tuple(_stamp(message, {}) for message in messages)

    def reopen_orphaned_compression(self, session_id: SessionId) -> bool:
        """Clear the compression end stamp of a parent that has no continuation child and no live compression lease (an
        expired lease row is deleted), in one transaction; False with nothing written otherwise."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return reopen_orphaned_compression_session(holder, session_id)

    def stamp_legacy_compression_chains(self) -> int:
        """Stamp the unset creation surface of compression-chain ancestors from their stamped continuations, in one
        idempotent transaction; returns the rows stamped."""
        holder = self._store.holder()
        with refusals(holder):
            return stamp_legacy_compression_chains(holder)

    def set_compression_fallback_streak(self, session_id: SessionId, value: int) -> None:
        """Store the deterministic-fallback streak, clamped at 0."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            set_compression_fallback_streak(holder, session_id, value)

    def set_compression_ineffective_count(self, session_id: SessionId, value: int) -> None:
        """Store the ineffective-compaction strike count, clamped at 0."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            set_compression_ineffective_count(holder, session_id, value)

    def set_compression_overload_streak(self, session_id: SessionId, value: int) -> None:
        """Store the sustained-overload abort streak, clamped at 0."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            set_compression_overload_streak(holder, session_id, value)

    def increment_compression_overload_streak(self, session_id: SessionId) -> Optional[int]:
        """Add one to the overload streak in one statement and return the new value; ``None`` when the session has no
        row."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return increment_compression_overload_streak(holder, session_id)

    def set_compression_recovery_deadline(self, session_id: SessionId, deadline: Optional[float]) -> None:
        """Arm the anti-thrash recovery clock at ``deadline``; 0, ``None`` or an unparsable value disarms it."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            set_compression_recovery_deadline(holder, session_id, deadline)

    # ── reads ─────────────────────────────────────────────────────────────────

    def tip(self, session_id: SessionId) -> SessionId:
        """The live end of the session's compression chain, preferring at each step a continuation that compressed
        again, then an open one, then the most recently active; the input when nothing continued it."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return SessionId(get_compression_tip(holder, session_id) or session_id)

    def lineage(self, session_id: SessionId) -> tuple[SessionId, ...]:
        """The compression lineage holding the session, root first through its oldest continuations; ``()`` for an
        unknown id, ``(session_id,)`` for a fork child or when the session is off the walked chain."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return tuple(SessionId(sid) for sid in get_compression_lineage(holder, session_id))

    def chain(self, session_id: SessionId) -> tuple[SessionId, ...]:
        """The compression chain walked forward from the session to its tip (``tip`` is the last element), without
        ancestors."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return tuple(SessionId(sid) for sid in get_compression_chain(holder, session_id))

    def conversation_root(self, session_id: SessionId) -> SessionId:
        """The root of the session's whole parent chain across every edge kind; the input when it has no recorded
        parent."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return SessionId(get_conversation_root(holder, session_id))

    def tool_rotation_root(self, session_id: SessionId) -> SessionId:
        """The root of a ``tool``-sourced run's compression chain: climb from the session while it and its parent are
        both ``tool``-sourced and it would be the parent's compression continuation were it not ``tool``-sourced (no
        branch, delegate or reset marker naming the parent, parent ended by compression). The input for any other
        session and for an unknown id."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return SessionId(get_tool_rotation_root(holder, session_id))

    def is_fork_child(self, session_id: SessionId) -> bool:
        """Whether the session is a branch or delegate child of its parent (its config marker names the parent) or
        ``tool``-sourced; False for a missing row."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return is_explicit_fork_child(holder, session_id)

    def is_compression_child(self, child: SessionRecord) -> bool:
        """Whether ``child``, a row the caller already read, continues its parent: it has a parent, is neither
        ``tool``-sourced nor a branch, delegate or reset child of it (a config marker naming the parent), and the
        parent row ended by compression. Reads only the parent row; a missing parent is False."""
        holder = self._store.holder()
        with refusals(holder, child.session_id):
            # The stored edge to the parent the record names: a parent the store does not hold is no compression parent.
            row = holder._read_one(
                "SELECT c.lineage_root_id != c.id FROM sessions c JOIN sessions p ON p.id = c.parent_session_id"
                " WHERE c.id = ? AND p.id = ?", (str(child.session_id), str(child.parent_session_id)))
        return bool(row and row[0])

    def resolve_resume_target(self, session_id: SessionId) -> SessionId:
        """The session a resume loads: the tip, then the deepest session below it through non-fork children that holds
        rows. Never raises: a failure returns the id resolved so far."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return SessionId(resolve_resume_session_id(holder, session_id))

    def resume_lineage_ids(self, session_id: SessionId) -> tuple[SessionId, ...]:
        """The segments a display resume of the session reads, root first: its verified compression lineage (each hop a
        compression continuation of a parent ended by compression), or the session alone for a fork, reset or tool
        child, a plain session and an unknown id."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return tuple(SessionId(sid) for sid in _resume_lineage_ids(holder, session_id))

    def delegated_child_lineage_ids(self, session_id: SessionId) -> tuple[SessionId, ...]:
        """The segments a delegated child's transcript reads: ``resume_lineage_ids``, or the session alone while its row
        carries no ``_delegate_from`` marker (a queued child's row is reserved before its first turn writes the
        marker, and a delegator that rotated meanwhile would read as the child's own earlier segment)."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return tuple(SessionId(sid) for sid in transcript_lineage_ids(holder, session_id))

    def delegate_descendant_ids(self, session_id: SessionId) -> tuple[SessionId, ...]:
        """The marked delegate subagents the session owns, in no defined order: walking up its parent chain from the
        session (stopping before a row with a ``_delegate_from`` marker and after one with ``_branched_from``), every
        delegate below a walked session (a ``_delegate_from`` marker naming it, or such a marker on a child of it,
        walked recursively), each with its compression chain, and the delegates below those segments in turn. ``()``
        for a delegate session itself."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return tuple(SessionId(sid) for sid in delegate_descendant_ids(holder, session_id))

    def current_segments(self, session_ids: Sequence[SessionId]) -> Mapping[SessionId, SessionId]:
        """``{session id: its current physical segment}`` in one read: the segment a local receipt's entry names, else
        the compression tip of a session ended by compression, else the session itself. Ids with no session row are
        absent."""
        holder = self._store.holder()
        with refusals(holder):
            found = session_current_segments(holder, [str(sid) for sid in session_ids])
        return {SessionId(sid): SessionId(segment) for sid, segment in found.items()}

    def ancestor_display_prefix(self, session_id: SessionId) -> tuple[ConversationMessage, ...]:
        """The deduped display messages of the session's resume lineage that live in ancestors, without row ids; ``()``
        when the lineage is the session alone."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            messages = get_ancestor_display_prefix(holder, session_id)
        return tuple(ConversationMessage.from_openai_message(message) for message in messages)

    def compression_fallback_streak(self, session_id: SessionId) -> int:
        """The stored deterministic-fallback streak; 0 for a missing row or unreadable value."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return get_compression_fallback_streak(holder, session_id)

    def compression_ineffective_count(self, session_id: SessionId) -> int:
        """The stored ineffective-compaction strike count; 0 for a missing row or unreadable value."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return get_compression_ineffective_count(holder, session_id)

    def compression_overload_streak(self, session_id: SessionId) -> int:
        """The stored sustained-overload abort streak; 0 for a missing row or unreadable value."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return get_compression_overload_streak(holder, session_id)

    def compression_recovery_deadline(self, session_id: SessionId) -> float:
        """The stored recovery deadline; 0.0 when not armed, for a missing row and for an unreadable or negative value."""
        holder = self._store.holder()
        with refusals(holder, session_id):
            return get_compression_recovery_deadline(holder, session_id)


register_repository("lineage", SQLiteLineageRepository)
