"""``SQLiteSessionBindingRepository`` on SQLite: local creation receipts, API bindings and the local lineage reads.

Each verb converts its typed parameters to its body's arguments, runs one body (one transaction) inside
``refused`` and converts the result to the contract record. The bodies live in ``_local``, ``_local_migration``,
``_binding_api`` and ``_binding_history``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Optional

from persistence.authority.runtime import HistoryActor
from persistence.authority.admissions import AdmissionGate
from persistence.authority.bindings import (
    ApiBinding,
    BindingMarks,
    LegacyAdoptionScan,
    LocalLineage,
    NewApiBinding,
    NewSessionBinding,
    ReservedBinding,
    SessionBinding,
)
from persistence.authority.vocabulary import OwnerRule
from persistence.core.identity import JsonValue, SessionId
from session_rules.legacy_local import login_label

from .._backend import SQLiteStore, register_repository
from . import _binding_api, _binding_history, _local
from ._runtime import refused

__all__ = ["SQLiteSessionBindingRepository"]


def _new_receipt(binding: NewSessionBinding) -> dict:
    """The receipt dict the reservation stores (``lineage`` and ``legacy_session_id`` only when set)."""
    receipt = {"profile_id": binding.profile_id, "principal_id": binding.principal_id, "request_id": binding.request_id,
               "session_id": binding.session_id, "route": binding.route, "entry": dict(binding.entry),
               "policy": dict(binding.policy)}
    if binding.legacy_session_id is not None:
        receipt["legacy_session_id"] = binding.legacy_session_id
    if binding.lineage is not None:
        receipt["lineage"] = list(binding.lineage)
    return receipt


class SQLiteSessionBindingRepository:
    """Local creation receipts, API bindings and the lineage reads of the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    # Writes

    def reserve(self, *, epoch: int, binding: NewSessionBinding, client_request: Mapping[str, JsonValue] | None = None,
                owner: OwnerRule | None) -> ReservedBinding:
        """Reserve the row, the route and the receipt in one write.

        Before the write: ``client_request`` None while ``policy['client_env_json']`` is set is ``invalid_params``;
        the receipt is encoded (an unencodable one is ``invalid_params``). In the write, in order: epoch; a stored
        receipt replays when profile, principal, request, session and route are equal and the request is the same
        create retry (``request_json`` as the client sent it and ``client_request``'s ``client_env`` under the frozen
        rules), else ``invalid_params`` (an undecodable stored receipt is ``storage_unavailable``); a retired id is
        ``not_found``; an existing row is ``storage_unavailable`` (not on the legacy arm); the route held in the
        routing index is ``admission_conflict``; the legacy arm binds the old row (``legacy_session_id`` must equal
        the id, the row must be unrouted legacy history of this profile (a local surface's, or a client app's under
        ``owner``) whose stamp the principal owns under ``owner``, not imported by another owner, without a
        compression child, idle, without a live turn lease, not yet bound; a client app's row is relabelled
        ``desktop``); then the row (inserted if absent, ``created_source`` stamped), the routing entry and the
        receipt. ``created`` is True only when this call inserted the receipt."""
        with refused():
            receipt, created = _local.commit_local_session(
                self._store.holder(), epoch=epoch, receipt=_new_receipt(binding),
                client_request=None if client_request is None else dict(client_request),
                created_source=binding.created_source, owner=owner)
            return ReservedBinding(binding=_local.binding_record(receipt), created=created)

    def adopt_untracked_compression(self, *, epoch: int, session_id: SessionId, expected: SessionBinding) -> None:
        """Append compression steps an older writer published past the receipt's tip, once: one write; nothing happens
        when the stored receipt is no longer ``expected`` or nothing is adoptable (every step must carry the
        receipt's route, owner and principal, and the route must still target the tip); otherwise the receipt, its
        routing entry and the logical revision move to the last step, validated first."""
        with refused():
            _local.adopt_untracked_compression(self._store.holder(), epoch=epoch, session_id=session_id, expected=expected)

    def reset_target(self, *, epoch: int, parent_session_id: SessionId, entry: Mapping[str, JsonValue]) -> None:
        """A local ``/new``: one write. A missing parent or one ended by compression is ``admission_conflict``; no
        receipt for its owner is ``storage_unavailable``; a receipt whose tip is not the parent is
        ``admission_conflict``; running or unknown work on the owner or parent refuses (``session_busy``,
        ``unknown_execution``). Then the child row ``entry['session_id']`` (``_reset_from`` the parent, the policy's
        source, model and cwd), the parent ended ``session_reset`` with the conversation generation advanced, the
        receipt advanced to the child and the owner's runtime generation bumped."""
        with refused():
            _local.reset_local_target(self._store.holder(), epoch=epoch, parent_session_id=parent_session_id, entry=dict(entry))

    def end_idle(self, *, epoch: int, session_id: SessionId, target_id: SessionId, reason: str) -> int:
        """Stamp ``ended_at`` and ``reason`` on the open ``target_id`` only while ``session_id`` has no queued, started
        or unknown admission and neither id a live worker; returns the rows stamped."""
        with refused():
            return _local.end_idle_local_session(self._store.holder(), epoch=epoch, session_id=session_id,
                                                 target_id=target_id, reason=reason)

    def bind_api(self, *, epoch: int, binding: NewApiBinding, gate: AdmissionGate = None, walked_from: SessionId | None = None) -> None:
        """Bind an API route in one write, in order: epoch; ``gate`` (a callable answered here) raised as
        ``AuthorityRefusal``; a retired id is ``not_found``; with ``walked_from`` every generation of
        ``api_generation_id(walked_from, n)`` before the id must still be retired (its sweep expiry is dropped), else
        ``chain_moved``; a stored binding of another storage source is ``permission_denied``, one with another
        declared key ``admission_conflict``, else nothing is written; the declared key held by another session is
        ``admission_conflict``, else reserved; a row of another source is ``permission_denied``; a ``bot_room`` title
        that differs or another session holds is ``admission_conflict``; a row on another session key adopts only the
        caller's declared or legacy key (registered, stamped into the receipt), else ``admission_conflict``; the
        route held by another session that has its own binding is ``admission_conflict``. Then the row (inserted if
        absent, hidden for ``bot_room``), its route columns, the routing entry and the receipt."""
        with refused():
            _binding_api.bind_api(
                self._store.holder(), epoch=epoch, session_id=binding.session_id, route=binding.route,
                storage_source=binding.storage_source, title=binding.title, declared_key=binding.declared_key,
                caller_key=binding.caller_key, source=dict(binding.origin), entry=dict(binding.entry),
                receipt=dict(binding.receipt), now=binding.started_at, gate=gate, walked_from=walked_from)

    def release_handed_off_receipts(self, *, epoch: int, lanes: frozenset[str]) -> dict[str, tuple[str, str]]:
        """One write: epoch, then every receipt whose current target row now carries another route and a source in
        ``lanes`` is handed off: its earlier segments take the lane's identity, the conversation's title follows its
        head, and the receipt and its legacy binding are deleted. Returns owner to (row, source) for the receipts
        handed off."""
        with refused():
            return _local.release_handed_off_receipts(self._store.holder(), epoch=epoch, lanes=lanes)

    # Reads

    def target_has_history(self, session_id: str) -> bool:
        """Whether ``session_id`` has a message, an admission, a worker execution or a child session."""
        with refused():
            return _local.target_has_history(self._store.holder(), session_id)

    def receipt(self, session_id: SessionId) -> SessionBinding:
        """The stored creation receipt; no receipt, an undecodable one or one that is not an object is
        ``storage_unavailable``. The identity is not checked against the addressed id."""
        with refused():
            return _local.binding_record(_local.local_receipt(self._store.holder(), session_id))

    def local_session_ids(self) -> list[SessionId]:
        """Every id holding a creation receipt, in store order."""
        with refused():
            return [SessionId(sid) for sid in _local.local_session_ids(self._store.holder())]

    def list_lineages(self) -> list[LocalLineage]:
        """Every receipt's owner and lineage; undecodable receipts, non-string owners and non-list lineages are skipped
        and non-string members dropped."""
        with refused():
            found = _local.local_lineages(self._store.holder())
        return [LocalLineage(owner=SessionId(owner), lineage=tuple(SessionId(sid) for sid in lineage)) for owner, lineage in found]

    def binding_marks(self, session_id: SessionId, *, lineage_of: SessionId | None = None) -> BindingMarks:
        """Whether a creation receipt and a legacy binding exist for ``session_id``; with ``lineage_of`` and either
        present, also ``lineage_owner(lineage_of)``, in one read."""
        with refused():
            policy, legacy, owner = _local.binding_marks(self._store.holder(), session_id, lineage_of)
        return BindingMarks(policy=policy, legacy=legacy, lineage_owner=None if owner is None else SessionId(owner))

    def lineage_owner(self, session_id: SessionId) -> SessionId:
        """The creation id whose receipt lineage holds the segment ``session_id`` (named by the row's ``chat_id``), else
        ``session_id``."""
        with refused():
            return SessionId(_local.lineage_owner(self._store.holder(), session_id))

    def conversation_ids(self, session_id: SessionId) -> list[SessionId]:
        """Every row of the local conversation ``session_id`` belongs to: its creation id first, then each lineage
        segment, deduplicated; ``[session_id]`` without a receipt lineage."""
        with refused():
            return [SessionId(sid) for sid in _local.conversation_ids(self._store.holder(), session_id)]

    def validate_lineage(self, receipt: SessionBinding) -> SessionId:
        """Validate the passed receipt against the rows and return its tip: the id must be the local identity (or the
        legacy binding must match), the lineage non-empty, duplicate-free, from the root to ``entry['session_id']``,
        each hop a reset continuation or the compression chain step, and the tip without a chain step; anything else
        is ``storage_unavailable``."""
        with refused():
            return SessionId(_local.validate_lineage(self._store.holder(), _local.receipt_of(receipt)))

    def compression_adoptable(self, receipt: SessionBinding) -> bool:
        """Whether ``adopt_untracked_compression`` would adopt steps for this receipt."""
        with refused():
            return _local.compression_adoptable(self._store.holder(), _local.receipt_of(receipt))

    def restorable(self, receipt: SessionBinding) -> SessionBinding:
        """The passed receipt as a restore would commit it, in one read that writes nothing: the compression steps
        ``adopt_untracked_compression`` would adopt appended to its lineage and its target moved to the last (the
        receipt unchanged when there are none), then validated as ``validate_lineage`` does, refusing as it does."""
        with refused():
            return _local.binding_record(_local.restorable(self._store.holder(), _local.receipt_of(receipt)))

    def authorize_history(self, *, session_id: SessionId, profile_id: str, subject: str, may_create: bool, native_transport: bool | None = None,
                          owner: OwnerRule | None) -> bool:
        """One read. ``native_transport`` None skips the claim check (the listing); a boolean runs the claim check (row
        missing or routed, record present, own-profile owner match under ``owner``, then the registry answer) with
        the gateway's answer, then the authorization: a missing or routed row is False; a history-control record
        names ``subject`` under ``owner`` (True) or refuses ``permission_denied`` (its profile half is the home path
        that wrote it into this store and is not compared, so a store that moved with its home keeps its records); a
        row that is neither legacy history (a local surface's, or a client app's under ``owner``) nor an import is
        False; a stored owner the subject does not own under ``owner`` refuses; no ``may_create`` refuses; else True."""
        actor = HistoryActor(profile_id, subject, login_label(subject), may_create)
        with refused():
            return _binding_history.authorize_history_read(self._store.holder(), actor, session_id, native_transport, owner)

    def api_binding(self, session_id: SessionId) -> Optional[ApiBinding]:
        """The stored API binding receipt, parsed, or None."""
        with refused():
            receipt = _binding_api.api_binding_receipt(self._store.holder(), session_id)
        if receipt is None:
            return None
        identity = receipt.get("room_identity")
        return ApiBinding(
            profile_id=receipt["profile_id"], session_id=SessionId(receipt["session_id"]), route=receipt["route"],
            entry=receipt["entry"], declared_key=receipt.get("declared_key"),
            storage_source=receipt.get("storage_source", "api_server"),
            room_identity=tuple(identity) if identity is not None else None,
            room_generation=int(receipt.get("room_generation", 0)))

    def declared_session(self, declared_key: str) -> Optional[SessionId]:
        """The session a declared conversation key is registered to, or None (the registry read only)."""
        with refused():
            holder = _binding_api.declared_session(self._store.holder(), declared_key)
        return None if holder is None else SessionId(holder)

    def legacy_adoption_scan(self, owner: OwnerRule) -> LegacyAdoptionScan:
        """The adoption candidates and the ids already bound, in one read: the rows of a legacy local source, and every
        routeless row whose label ``not_client_labels(owner)`` does not refuse, by start time then id; the caller
        walks each candidate's tip and judges it itself."""
        with refused():
            ids, marked = _local.legacy_adoption_scan(self._store.holder(), owner)
        return LegacyAdoptionScan(session_ids=tuple(SessionId(sid) for sid in ids), marked=frozenset(marked))

    def history_binding(self, session_id: SessionId) -> Optional[str]:
        """The stored import-binding text of ``session_id`` exactly as written (compact JSON ``[profile_id, subject]``),
        or None."""
        holder = self._store.holder()
        with refused(), holder._read_ctx() as conn:
            return _binding_history.history_binding(conn, session_id)

    def history_bindings(self, session_ids: Sequence[SessionId]) -> dict[SessionId, Optional[str]]:
        """``history_binding`` of every id in ``session_ids`` in one read: each id is a key, None when unbound."""
        holder = self._store.holder()
        with refused(), holder._read_ctx() as conn:
            return _binding_history.history_bindings(conn, session_ids)

    def handoff_head(self, session_id: SessionId) -> tuple[Optional[SessionId], SessionId]:
        """``(local owner or None, head row)`` a ``/handoff`` of ``session_id`` moves: the lineage owner and its receipt
        in one read; when the receipt names a current target, the owner and that target's compression tip; otherwise
        None and the tip of ``session_id``. A malformed receipt names no target; a missing row answers ``(None,
        session_id)``."""
        with refused():
            owner, head = _local.handoff_head(self._store.holder(), session_id)
        return (None if owner is None else SessionId(owner)), SessionId(head)

    def boot_session_ids(self) -> list[SessionId]:
        """The receipt ids boot restores, in one read (gateway/session_local_recovery.py:366-371, :412-417): the
        receipt's target row is open, missing or ended by compression, or the receipt's id has a queued, started or
        unknown admission, or a stored viewer close. A receipt that does not decode names no target row, so it is
        kept. Order unspecified."""
        with refused():
            return [SessionId(sid) for sid in _local.local_receipt_ids(self._store.holder())]


register_repository("bindings", SQLiteSessionBindingRepository, {"receipted_writes": True})
