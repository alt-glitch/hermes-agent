"""``SQLiteSessionRuntimeRepository`` on SQLite: the store-wide epoch, the receipted mutations, the deferred and chat picks,
the frozen-policy refresh, the viewer closes, the retirement reads and the ledger-gated ends.

Each verb converts its typed parameters to its body's arguments, runs one body (one transaction) inside
``refused`` and converts the result to the contract record. The bodies live in ``_mutation``, ``_runtime_ends``,
``_runtime_guards``, ``_runtime_picks`` and ``_runtime_retirement``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from persistence.authority.admissions import GateRefusal
from persistence.authority.bindings import api_generation_id, generation_request_id, local_session_id, room_session_id
from persistence.authority.runtime import (
    ApiGenerations,
    ChatPickParams,
    DeferredPick,
    DeleteFootprint,
    GenerationChain,
    GenerationPick,
    GenerationRow,
    HistoryWrite,
    LocalSnapshot,
    MutationCommand,
    MutationOutcome,
    PinnedIdentity,
    PreparedMutation,
    RoomGenerations,
    SessionRuntimeState,
    StoredDeferredPick,
)
from persistence.authority.vocabulary import OwnerRule
from persistence.core.identity import SessionId

from .._backend import SQLiteStore, register_repository
from . import _mutation, _runtime_ends, _runtime_guards, _runtime_picks, _runtime_retirement
from ._runtime import refused

__all__ = ["SQLiteSessionRuntimeRepository"]


def _derive(chain: GenerationChain):
    """The id of each generation of ``chain`` (the contract package's pure derivations)."""
    if isinstance(chain, ApiGenerations):
        return lambda n: str(api_generation_id(chain.session_id, n))
    if isinstance(chain, RoomGenerations):
        return lambda n: str(room_session_id(chain.identity, n))
    return lambda n: str(local_session_id(chain.profile_id, chain.principal_id, generation_request_id(chain.base_request_id, n)))


def _mutation_call(command: MutationCommand) -> dict[str, Any]:
    """The ``operation`` and ``payload`` of ``command`` as the mutation body takes them; anything else is left for the
    payload check to refuse."""
    payload = getattr(command, "payload", None)
    return {"operation": getattr(command, "operation", None), "payload": payload() if callable(payload) else None}


def _legacy_prepared(prepared: PreparedMutation | None) -> dict[str, Any] | None:
    """The prepared commit as the mutation body takes it: the snapshot under ``snapshot`` beside the prepared values."""
    if prepared is None:
        return None
    snapshot = prepared.snapshot
    return {"snapshot": {"receipt": snapshot.receipt, "target": snapshot.target, "target_revision": snapshot.target_revision},
            **prepared.values}


def _chat_params(params: ChatPickParams) -> dict[str, Any]:
    return {"request_id": params.request_id, "operation": params.operation, "payload": dict(params.payload),
            "expected_revision": params.expected_revision, "expected_generation": params.expected_generation}


class SQLiteSessionRuntimeRepository:
    """The runtime authority of the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    # Writes

    def begin_epoch(self, *, instance_id: str) -> int:
        """Advance the store's authority epoch (1 on first acquisition), record ``instance_id`` as holder, return it.
        The bump is a takeover and an owner captures the epoch once at boot, so the caller must own the profile:
        while another process holds the profile's gateway ownership the bump raises
        ``AuthorityRefusal('ownership_conflict', field='runtime_epoch')`` and the epoch is unchanged; a reservation
        this process holds is granted. A store with no profile directory (the reference backend) has no owner to
        fence out and never refuses."""
        with refused():
            return _runtime_ends.begin_runtime_epoch(self._store.holder(), instance_id=instance_id)

    def prepare_mutation(self, epoch: int, *, principal_id: str, session_id: str, request_id: str, expected_revision: int,
                         command: MutationCommand, expected_generation: int | None = None,
                         live_guard: GateRefusal | None = None) -> LocalSnapshot | MutationOutcome:
        """``mutate``'s checks up to ``live_guard``, then the local snapshot (``runtime_coordination_required`` without
        a policy receipt; ``require_target_advanceable`` on the session and its target); a ``Branch`` also requires
        both idle. An exact retry returns its stored ``MutationOutcome``."""
        holder = self._store.holder()
        with refused(holder, session_id):
            result, _gone, replayed = _mutation.mutate_runtime_session(
                holder, epoch=epoch, principal_id=principal_id, session_id=session_id, request_id=request_id,
                expected_revision=expected_revision, expected_generation=expected_generation, live_guard=live_guard,
                prepare_only=True, **_mutation_call(command))
        if replayed:
            return MutationOutcome(result=result, replayed=True, gone=None)
        snapshot = result["snapshot"]
        return LocalSnapshot(receipt=snapshot["receipt"], target=snapshot["target"], target_revision=snapshot["target_revision"])

    def mutate(self, epoch: int, *, principal_id: str, session_id: str, request_id: str, expected_revision: int,
               command: MutationCommand, expected_generation: int | None = None, live_guard: GateRefusal | None = None,
               history: HistoryWrite | None = None, prepared: PreparedMutation | None = None,
               media_root: str | None = None, owner: OwnerRule | None) -> MutationOutcome:
        """Commit one closed mutation and its retry receipt.

        Before the write: identity texts, ``expected_revision``, the command (``parse_mutation`` of its payload),
        ``expected_generation`` (required for delete, rewind, reset, branch, model and compress), all
        ``invalid_params``. In the write: epoch; the receipt (another digest ``admission_conflict``; an exact retry
        returns it, ``replayed``); the session (``not_found``, except an import); revision (``revision_conflict``);
        generation (``stale_generation``); ``live_guard``; ``history``; the operation; every affected row's revision
        bumps; the receipt is stored. ``gone`` names the deleted ids, or the archived ones on a first archive. A
        ``Delete`` with ``keep_pinned`` refuses ``session_pinned`` when any row of its target walk is pinned, after
        the walk and before the idle check. ``media_root`` is read only by ``Delete``: the folder whose hosted
        documents the retirement of the deleted sessions' admissions records, as ``SQLiteSessionRepository.delete`` takes
        it; it is in no command's payload, so it never enters the receipt digest. ``owner`` is the owner rule
        ``history`` and the ``Delete`` walk read stored owners by (as ``SQLiteSessionBindingRepository.authorize_history``
        takes it); it is in no payload either."""
        holder = self._store.holder()
        with refused(holder, session_id):
            result, gone, replayed = _mutation.mutate_runtime_session(
                holder, epoch=epoch, principal_id=principal_id, session_id=session_id, request_id=request_id,
                expected_revision=expected_revision, expected_generation=expected_generation, live_guard=live_guard,
                history=history, prepared=_legacy_prepared(prepared), media_root=media_root, owner=owner,
                profile_dir=self._store.scope.profile_dir, **_mutation_call(command))
        return MutationOutcome(result=result, replayed=replayed, gone=gone)

    def defer_model_pick(self, epoch: int, *, key: str, digest: str, session_id: str, pick: DeferredPick) -> dict[str, Any]:
        """Keep ``pick`` in the session's deferred slot with its receipt: epoch; an exact retry returns its receipt; the
        session (``not_found``); the slot merge (a reasoning pick drops the slot model pick's own level; a model pick
        keeps an older level only when it carries none); the receipt ``{session_id, operation, status: deferred,
        <picked>, revision, execution_generation}``, where a model pick's ``model`` is ``pick.shown`` when given,
        else the payload's."""
        with refused():
            return _runtime_picks.defer_pick(
                self._store.holder(), epoch=epoch, key=key, digest=digest, session_id=session_id,
                operation=pick.operation, principal_id=pick.principal_id, request_id=pick.request_id,
                payload=dict(pick.payload), shown=pick.shown)

    def forget_deferred_pick(self, session_id: str, *, stored: str) -> None:
        """Delete the deferred slot while it still holds exactly ``stored``; no epoch fence."""
        with refused():
            _runtime_picks.forget_deferred_pick(self._store.holder(), session_id, stored)

    def mark_deferred_pick_asked(self, session_id: str, *, stored: str, confirm: str) -> None:
        """Store the slot with ``awaiting_confirm = confirm`` while it still holds exactly ``stored``; no epoch fence."""
        with refused():
            _runtime_picks.mark_deferred_pick_asked(self._store.holder(), session_id, stored, confirm)

    def replace_deferred_pick(self, session_id: str, *, stored: str, pick: Mapping[str, Any]) -> str:
        """Store ``pick`` in canonical JSON as the slot while it still holds exactly ``stored``, and return that text
        whether or not it was stored: the caller's next compare token (gateway/session_deferred_pick.py:119-125). No
        epoch fence; an unencodable pick is ``invalid_params``."""
        with refused():
            return _runtime_picks.replace_deferred_pick(self._store.holder(), session_id, stored, dict(pick))

    def commit_chat_pick(self, epoch: int, *, key: str, digest: str, session_id: str, params: ChatPickParams, result: Mapping[str, Any]) -> dict[str, Any]:
        """Bump the mount's revision and store ``result`` plus that revision as the receipt, re-checking the fences; an
        exact retry returns its receipt."""
        with refused():
            return _runtime_picks.commit_chat_pick(self._store.holder(), epoch=epoch, key=key, digest=digest,
                                                   session_id=session_id, params=_chat_params(params), result=dict(result))

    def commit_refreshed_policy(self, epoch: int, *, session_id: str, old: Mapping[str, Any], new: Mapping[str, Any], generation: int) -> int:
        """The owner's config refresh of an idle session: epoch, the local snapshot, ``require_idle``; the stored policy
        must be ``old`` and ``runtime_generation`` ``generation`` (``revision_conflict``); ``new`` is written and the
        generation bumps; returns it."""
        with refused():
            return _runtime_picks.commit_refreshed_policy(self._store.holder(), epoch=epoch, session_id=session_id,
                                                          old=dict(old), new=dict(new), generation=generation)

    def store_viewer_close(self, epoch: int, *, session_id: str, record: str) -> None:
        """Store the pending viewer close under the epoch fence."""
        with refused():
            _runtime_ends._persist_close(self._store.holder(), epoch=epoch, session_id=session_id, record=record)

    def forget_viewer_close(self, epoch: int, *, session_id: str, record: str) -> bool:
        """Delete the stored close while it is exactly ``record``, under the epoch fence."""
        with refused():
            return _runtime_ends.forget_persisted_close(self._store.holder(), epoch=epoch, session_id=session_id, record=record)

    def forget_finished_viewer_closes(self, epoch: int) -> int:
        """Under the epoch fence, in one write, delete every stored close whose session's local receipt decodes and
        names a row that is ended (not by compression), while the session has no queued, started or unknown admission
        and neither it nor that row a live worker (gateway/session_viewer_close.py::_requeue_if_busy forgets exactly
        those); returns how many went."""
        with refused():
            return _runtime_ends.forget_finished_closes(self._store.holder(), epoch=epoch)

    def end_unless_ledger_busy(self, session_id: str, *, session_key: str | None, end_reason: str) -> bool:
        """End the row unless the ledger holds work for the session, its key, its ``local-`` chat id or its lineage
        owner; True when ended now or already ended. No epoch fence."""
        with refused():
            return _runtime_ends._end_unless_ledger_busy(self._store.holder(), session_id, session_key, end_reason)

    def end_after_settlement(self, epoch: int, *, session_id: str, admission_id: str, generation: int, admission_epoch: int, reason: str) -> bool:
        """One conditional end: the epoch is current, ``runtime_generation`` is ``generation``, the admission is
        terminal on this session at ``(generation, admission_epoch)``, nothing on the session is pending, the row is
        open. Every miss is False."""
        with refused():
            return _runtime_ends.finalize_webhook(self._store.holder(), epoch=epoch, session_id=session_id,
                                                  admission_id=admission_id, generation=generation,
                                                  admission_epoch=admission_epoch, reason=reason)

    # Reads

    def current_epoch(self) -> int | None:
        """The stored epoch, ``None`` before the first ``begin_epoch``."""
        with refused():
            return _runtime_ends.current_epoch(self._store.holder())

    def has_mutation_receipt(self, principal_id: str, session_id: str, request_id: str) -> bool:
        """Whether a mutation receipt exists for the identity, whatever its digest."""
        with refused():
            return _runtime_retirement.has_mutation_receipt(self._store.holder(), principal_id, session_id, request_id)

    def deferred_pick(self, session_id: str) -> StoredDeferredPick | None:
        """The session's deferred slot."""
        with refused():
            stored = _runtime_picks.deferred_pick(self._store.holder(), session_id)
        return None if stored is None else StoredDeferredPick(pick=json.loads(stored), stored=stored)

    def prepare_chat_pick(self, epoch: int, *, key: str, digest: str, session_id: str, params: ChatPickParams) -> dict[str, Any] | SessionRuntimeState:
        """The stored receipt of an exact retry, else the fenced mount's counters: epoch, receipt
        (``admission_conflict``), session (``not_found``), revision (``revision_conflict``), generation
        (``stale_generation``)."""
        with refused():
            prepared = _runtime_picks.prepare_chat_pick(self._store.holder(), epoch=epoch, key=key, digest=digest,
                                                        session_id=session_id, params=_chat_params(params))
        if "receipt" in prepared:
            return prepared["receipt"]
        row = prepared["row"]
        return SessionRuntimeState(revision=row["runtime_revision"], generation=row["runtime_generation"])

    def policy_picks(self, session_id: str) -> set[str]:
        """The policy operations (``model``, ``reasoning``, ``workspace``) the session's non-deferred receipts
        committed, its receipt's ``picks``, or its branch parent's picks below the branch's revision."""
        with refused():
            return _runtime_picks.policy_picks(self._store.holder(), session_id)

    def retired_session(self, session_id: str) -> bool:
        """Whether the id carries a retirement marker."""
        with refused():
            return _runtime_retirement.retired_session(self._store.holder(), session_id)

    def first_generation(self, chain: GenerationChain, *, pinned: PinnedIdentity | None = None, start: int = 0) -> GenerationPick:
        """From ``start``, the first generation whose id is not retired, or is retired and holds the ``pinned``
        identity's tombstone, with its row's title, source and archived flag."""
        with refused():
            generation, sid, row = _runtime_retirement.first_generation(
                self._store.holder(), _derive(chain),
                pinned=None if pinned is None else (pinned.principal_id, pinned.request_id), start=start)
        return GenerationPick(generation=generation, session_id=sid,
                              row=None if row is None else GenerationRow(title=row[0], source=row[1], archived=bool(row[2])))

    def expiring_retirements(self, session_ids: Sequence[str]) -> set[str]:
        """The ids whose own marker is a sweep's (it ages out)."""
        with refused():
            return _runtime_retirement.expiring_retirements(self._store.holder(), session_ids)

    def viewer_close(self, session_id: str) -> str | None:
        """The stored close record."""
        with refused():
            return _runtime_ends.stored_close(self._store.holder(), session_id)

    def viewer_closes(self) -> list[tuple[str, str]]:
        """``(session_id, record)`` of every stored close."""
        with refused():
            return sorted(_runtime_ends.stored_closes(self._store.holder()))

    def pending_ledger_status(self, session_key: str) -> str | None:
        """The status of a non-terminal admission targeted at ``session_key``, else of a non-terminal worker execution
        on it, else None, in one read (tui_gateway/session_lifecycle.py:142-143, :193-200). Which row answers when
        several of one kind match is unspecified."""
        with refused():
            return _runtime_ends.pending_ledger_status(self._store.holder(), session_key)

    def delete_footprint(self, session_id: SessionId, owner: OwnerRule | None) -> DeleteFootprint:
        """In one read, the target walk ``mutate`` with ``Delete`` runs under ``owner`` (the id, its local
        conversation's segments, its compression chain in both directions within one history owner, delegate
        subtrees) and every row whose parent is one of the targets (gateway/session_history_mount.py:59-66). A
        missing row's targets are the id alone. Refuses ``AuthorityRefusal('storage_unavailable')`` when the walk's
        local receipt lineage does not validate."""
        with refused():
            targets, children = _runtime_guards.delete_footprint(self._store.holder(), session_id, owner)
        return DeleteFootprint(targets=tuple(SessionId(sid) for sid in targets),
                               children=tuple(SessionId(sid) for sid in children))


register_repository("runtime", SQLiteSessionRuntimeRepository, {"authority_fences": True})
