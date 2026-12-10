"""``SQLiteAdmissionRepository`` on SQLite: the bound profile's admission ledger in ``session_admissions`` and its
``state_meta`` keys. Each verb converts its typed parameters to the transaction function's arguments, runs it under
:func:`refused` and converts the row to the contract record.
"""

from __future__ import annotations

import builtins
from dataclasses import fields
from typing import TYPE_CHECKING, Any, Iterable, Literal, Mapping, Sequence, overload

from persistence.authority.admissions import (
    ANY_HEAD,
    AdmissionRecord,
    AdmissionResult,
    AnyHead,
    ApiTargetClaim,
    CapturedResult,
    AdmissionGate,
    ClaimedAdmission,
    QueuedFold,
    QueuedReplacement,
    TranscriptRewrite,
    TurnBoundary,
    UnheldMedia,
)
from persistence.core.errors import PermanentStoreError

from .._backend import SQLiteStore, register_repository
from . import _admission_media as media
from . import _admission_owner as owner
from . import _admission_store as store
from ._runtime import refused, retry_terminal_admission

if TYPE_CHECKING:
    from persistence.gateway.hosted_rooms import HostedMemberGuard

__all__ = ["SQLiteAdmissionRepository"]

_RECORD_FIELDS = tuple(f.name for f in fields(AdmissionRecord))


@overload
def _record(row: Mapping[str, Any]) -> AdmissionRecord: ...


@overload
def _record(row: None) -> None: ...


@overload
def _record(row: Mapping[str, Any] | None) -> AdmissionRecord | None: ...


def _record(row: Mapping[str, Any] | None) -> AdmissionRecord | None:
    if row is None:
        return None
    return AdmissionRecord(**{name: row[name] for name in _RECORD_FIELDS})


def _claimed(row: Mapping[str, Any]) -> ClaimedAdmission:
    return ClaimedAdmission(**{name: row[name] for name in _RECORD_FIELDS}, transcript_mark=row["transcript_mark"],
                            queued_owner_epoch=row["queued_owner_epoch"])


class SQLiteAdmissionRepository:
    """The admission ledger of the bound profile's ``state.db``."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    # Writes

    def admit(self, *, epoch: int, principal_id: str, session_id: str, request_id: str, payload: Mapping[str, Any],
              intent: Literal["queue", "steer", "redirect"] = "queue", gate: AdmissionGate = None,
              replaces: QueuedReplacement | None = None, supersedes: str | None = None,
              api_target: ApiTargetClaim | None = None, rewrite: TranscriptRewrite | None = None,
              hosted: HostedMemberGuard | None = None, fold: QueuedFold | None = None) -> tuple[AdmissionRecord, bool]:
        """Admit one input; the bool is ``created``.

        The digest covers the target, the payload without the owner's ``surface_v1.client`` stamp
        (``vocabulary.retry_input``) and the intent; the stored payload keeps the stamp.

        Order: identity texts, intent and payload encoding (``invalid_params``); the tombstone read on a retired
        target (epoch fence; an exact retry replays its tombstone with ``created`` False, an unseen identity is
        ``not_found``, another digest ``admission_conflict`` with :data:`ADMITTED_REQUEST_CONFLICT`); then one write:
        epoch, session (``not_found``), the (principal, target, request) row (another digest ``admission_conflict``
        with :data:`ADMITTED_REQUEST_CONFLICT`; an exact live replay runs only the ``replaces`` check and returns
        ``created`` False), the queue cap (``queue_full`` at :data:`ADMISSION_QUEUE_MAX` queued rows), ``gate`` (its
        refusal is raised when given; a callable is answered here, on every attempt), then the typed extras:
        ``replaces`` (the replaced row must still be queued, else ``admission_started``; it is cancelled and bound to
        this identity), ``supersedes`` (that queued row on this target is cancelled, else ``stale_generation``),
        ``api_target`` (another target holds this API request id, live or, for a client key, tombstoned:
        ``admission_conflict``; the settings are stored), ``rewrite`` (the ``/retry`` rewrite; a failure other than a
        refusal is ``RetryRewriteRefused``), ``hosted`` (the hosted member check, ``permission_denied``), ``fold``
        (the folded row must still be queued on this target with no later queued row outside ``skip_ids``, else
        ``stale_generation``; it is cancelled and its payload becomes ``session_rules.automation.folded_payload`` of
        it); then the queued insert."""
        with refused():
            row, created = store.admit_session_input(
                self._store.holder(), epoch=epoch, principal_id=principal_id, session_id=session_id,
                request_id=request_id, payload=payload, intent=intent, gate=gate, replaces=replaces,
                supersedes=supersedes, api_target=api_target, rewrite=rewrite, hosted=hosted, fold=fold)
        return _record(row), created

    def claim(self, *, epoch: int, session_id: str, gate: AdmissionGate = None,
              head: str | None | AnyHead = ANY_HEAD) -> ClaimedAdmission | Literal[False] | None:
        """Start the FIFO head under the next execution generation.

        Order: epoch, ``gate`` (its refusal is raised when given; a callable is answered here, on every attempt),
        session (``not_found``); an ``unknown`` admission or worker on the session is ``unknown_execution``; a
        started admission or a live worker is ``None``; ``head`` other than :data:`ANY_HEAD` must name the current
        head (``None``: none queued) else ``False``; an empty queue is ``None``. The claim bumps
        ``runtime_generation`` and starts the row under ``epoch``."""
        with refused():
            row = store.claim_session_input(self._store.holder(), epoch=epoch, session_id=session_id, gate=gate,
                                            head=store._ANY_HEAD if head is ANY_HEAD else head)
        return row if row is None or row is False else _claimed(row)

    def return_claim(self, *, epoch: int, admission_id: str, generation: int,
                     queued_owner_epoch: int | None) -> AdmissionRecord:
        """Undo a claim whose turn never started (the claim's two updates reversed).

        Order: epoch (``stale_epoch``); the row (``not_found``); a row already ``queued`` with no generation is
        returned unchanged; otherwise the row must be ``started`` with ``owner_epoch == epoch`` and this
        ``generation``, the session's ``runtime_generation`` must equal ``generation``, and no worker execution and
        no steering transfer may be bound to ``(epoch, generation)``, else ``stale_generation``. The row goes back to
        ``queued`` with ``owner_epoch = queued_owner_epoch`` and no generation (its ``seq`` unchanged) and
        ``runtime_generation`` back to ``generation - 1``; no revision bump."""
        with refused():
            return _record(store.return_session_claim(self._store.holder(), epoch=epoch, admission_id=admission_id,
                                                      generation=generation, queued_owner_epoch=queued_owner_epoch))

    def settle(self, *, epoch: int, admission_id: str, generation: int,
               outcome: Literal["completed", "interrupted", "rejected", "failed"],
               result: Mapping[str, Any] | None = None, transfers: Mapping[str, bool] | None = None,
               boundary: TurnBoundary | None = None) -> AdmissionRecord:
        """Settle a started admission.

        Order: outcome (``invalid_params``); epoch; the row (``not_found``); its session (``not_found``); the
        composite fence (started, owned by ``epoch``, at ``generation``, the session at ``generation``; else
        ``stale_generation``); then: its workers retire, ``boundary`` closes the turn on the current physical
        transcript, ``result`` is stored compacted and encoded, the row goes terminal, the steering ``transfers``
        settle (delivered ones ``steered`` on ``completed`` else ``interrupted``, undelivered ones queued again), the
        session revision bumps."""
        with refused():
            return _record(store.settle_session_input(
                self._store.holder(), epoch=epoch, admission_id=admission_id, generation=generation, outcome=outcome,
                result=result, _transfers=transfers, boundary=boundary))

    def cancel(self, *, epoch: int, admission_id: str) -> AdmissionRecord:
        """Cancel a queued admission: ``unknown`` refuses ``unknown_execution``; ``started`` or an in-flight steer
        refuses ``stale_generation``; a queued row goes terminal ``cancelled``; a terminal row is returned unchanged."""
        with refused():
            return _record(store.cancel_session_input(self._store.holder(), epoch=epoch, admission_id=admission_id))

    def steer(self, *, epoch: int, admission_id: str, generation: int) -> tuple[AdmissionRecord, bool]:
        """Hand a queued admission to its FIFO's running claim: an already committed transfer replays ``(row, False)``;
        a row not queued refuses ``admission_started``; no started claim at ``(epoch, generation)`` on its target
        refuses ``session_idle``; else the row is terminal ``steering`` bound to the claim, ``(row, True)``."""
        with refused():
            row, created = store.steer_session_input(self._store.holder(), epoch=epoch, admission_id=admission_id,
                                                     generation=generation)
        return _record(row), created

    def revert_steer(self, *, epoch: int, admission_id: str, generation: int) -> bool:
        """Queue a transfer whose text never reached the claim's agent again at its original ``seq``; False when the
        claim's settlement already decided it."""
        with refused():
            return store.revert_steer_input(self._store.holder(), epoch=epoch, admission_id=admission_id,
                                            generation=generation)

    def mark_unknown(self, *, epoch: int, admission_id: str, generation: int,
                     transfers: Mapping[str, bool] | None = None) -> Literal["unknown", "terminal"]:
        """Mark this owner's started admission ``unknown`` after its settlement failed: another owner or generation
        refuses ``stale_generation``; a terminal or unknown row answers its status; a queued row refuses
        ``stale_generation``; else the row goes ``unknown``, its transfers settle (delivered ones ``interrupted``,
        others queued again) and the session revision bumps."""
        with refused():
            return owner._mark_unknown(self._store.holder(), epoch=epoch, admission_id=admission_id,
                                       generation=generation, transfers=transfers)

    def rehome_queued(self, *, epoch: int, old_session_id: str, new_session_id: str, principal_prefix: str) -> builtins.list[str]:
        """Move the old owner's queued ``principal_prefix*`` admissions to ``new_session_id``, keeping ids, request ids
        and ``seq``, re-keying their digests; nothing moves behind an ``unknown`` row; both revisions bump when any
        moved. Returns the moved ids in FIFO order."""
        with refused():
            return store.rehome_queued_inputs(self._store.holder(), epoch=epoch, old_session_id=old_session_id,
                                              new_session_id=new_session_id, principal_prefix=principal_prefix)

    def retarget_local_automation(self, *, epoch: int, session_id: str, principal_id: str, old_targets: Iterable[str],
                                  new_target: str) -> builtins.list[str]:
        """Point the queued ``principal_id`` automation rows whose ``local_automation_v1.target`` is in ``old_targets``
        at ``new_target``, re-keying their digests; nothing moves behind an ``unknown`` row; the revision bumps when
        any moved."""
        with refused():
            return store.retarget_local_automation(self._store.holder(), epoch=epoch, session_id=session_id,
                                                   principal_id=principal_id, old_targets=list(old_targets),
                                                   new_target=new_target)

    def recover(self, *, epoch: int) -> int:
        """Boot recovery: stale child workers retire, foreign-epoch live workers go ``unknown``, foreign-epoch in-flight
        steers settle ``interrupted``, and foreign-epoch started admissions go ``unknown``; returns how many
        admissions it marked."""
        with refused():
            return store.recover_session_inputs(self._store.holder(), epoch=epoch)

    def resolve_unknown(self, *, epoch: int, admission_id: str, generation: int, notice: str | None = None,
                        captured: CapturedResult | None = None) -> AdmissionRecord:
        """The operator's resolution of an ``unknown`` admission.

        A row already terminal at ``generation`` (``interrupted``, or with a stored result) replays; a row not
        ``unknown`` at ``generation`` refuses ``stale_generation``. ``captured`` commits (outcome and stored result)
        when the row's ``owner_epoch`` is ``epoch``; then the discarded-turn closer runs, with ``notice`` unless
        ``captured`` committed; the workers retire, the row goes terminal and the revision bumps."""
        with refused():
            return _record(store.resolve_unknown_session_input(
                self._store.holder(), epoch=epoch, admission_id=admission_id, generation=generation, notice=notice,
                _captured=None if captured is None else (captured.outcome, dict(captured.result))))

    def compact_api_payloads(self, *, admission_ids: Sequence[str]) -> int:
        """One write: each given row re-read under the candidate predicate and, when
        ``session_rules.api_payloads.compacted_api_payload`` changes its payload, rewritten with it;
        ``payload_digest`` is untouched. Returns the rows written."""
        with refused():
            return owner.compact_api_payloads(self._store.holder(), list(admission_ids))

    def unheld_media(self, references: Sequence[Mapping[str, Any]], *, after_id: int, retain_history: bool,
                     media_root: str) -> UnheldMedia:
        """One write transaction that writes nothing: the held paths (live admissions' media, API media of every row,
        live hosted prompts' documents under ``media_root``, and transcript mentions above ``after_id`` when
        ``retain_history``) and the given references not held."""
        try:
            with refused():
                candidates, held = media.unheld_media(self._store.holder(), list(references), after_id=after_id,
                                                      retain_history=retain_history, media_root=media_root)
        except (KeyError, TypeError) as exc:  # a stored media reference without a path
            raise PermanentStoreError(f"admission media reference is corrupt: {exc!r}") from exc
        return UnheldMedia(candidates=tuple(candidates), held=frozenset(held))

    def record_retired_media(self, references: Sequence[Mapping[str, Any]]) -> None:
        """Record durable media retirement candidates, keyed by path digest, first write wins."""
        with refused():
            media.record_retired_media(self._store.holder(), references)

    def drop_retired_candidates(self, keys: Sequence[str]) -> None:
        """Delete collected candidate keys."""
        with refused():
            media.drop_retired_candidates(self._store.holder(), keys)

    # Reads

    def find(self, *, principal_id: str, session_id: str, request_id: str) -> AdmissionRecord | None:
        """The live row at its exact (principal, target, request) identity."""
        with refused():
            return _record(store.find_session_admission(self._store.holder(), principal_id=principal_id,
                                                        session_id=session_id, request_id=request_id))

    def match(self, *, request_id: str | None = None, admission_id: str | None = None, principal_id: str | None = None,
              session_id: str | None = None, include_retired: bool = False) -> builtins.list[AdmissionRecord]:
        """Live rows matching every given filter, in ``seq`` order; ``include_retired`` appends the API tombstones
        carrying ``request_id`` that match the other filters."""
        with refused():
            rows = owner.match_admissions(self._store.holder(), include_retired=include_retired, request_id=request_id,
                                          admission_id=admission_id, principal_id=principal_id, session_id=session_id)
        return [_record(row) for row in rows]

    def list(self, *, session_id: str, pending_only: bool = True) -> builtins.list[AdmissionRecord]:
        """The session's rows in ``seq`` order; pending is ``queued``, ``started`` or ``unknown``."""
        with refused():
            rows = store.list_session_admissions(self._store.holder(), session_id=session_id, pending_only=pending_only)
        return [_record(row) for row in rows]

    def get(self, *, admission_id: str) -> AdmissionRecord | None:
        """The live row, else its terminal tombstone, else ``None``."""
        with refused():
            return _record(store.get_session_admission(self._store.holder(), admission_id=admission_id))

    def latest_admission(self, *, session_id: str, payload_marker: str) -> AdmissionRecord | None:
        """The session's newest row by ``seq``, of any status, whose decoded payload holds the top-level key
        ``payload_marker``; ``None`` when no row does."""
        with refused():
            return _record(store.latest_session_admission(self._store.holder(), session_id=session_id,
                                                          payload_marker=payload_marker))

    def settled_result(self, *, admission_id: str, epoch: int | None = None,
                       generation: int | None = None) -> AdmissionResult | None:
        """The row and its stored result. Without ``epoch``: the row (``not_found``), ``None`` unless it is terminal
        with a stored result. With ``epoch`` and ``generation``: epoch, the row (``not_found``), its owner
        (``stale_generation``); a row not terminal answers with result ``None``; a terminal row without a stored
        result refuses ``storage_unavailable``."""
        if (epoch is None) != (generation is None):
            raise ValueError("settled_result takes epoch and generation together or not at all")
        with refused():
            if epoch is None:
                found = owner.admission_result(self._store.holder(), admission_id)
            else:
                found = owner.finish_result_precheck(self._store.holder(), epoch=epoch, admission_id=admission_id,
                                                     generation=generation)
        return None if found is None else AdmissionResult(record=_record(found[0]), result=found[1])

    def retired_replay(self, *, epoch: int, principal_id: str, session_id: str, request_id: str,
                       payload: Mapping[str, Any],
                       intent: Literal["queue", "steer", "redirect"] = "queue") -> AdmissionRecord | None:
        """``None`` for a live target; on a retired target the tombstone of the exact retry, ``not_found`` for an unseen
        identity, ``admission_conflict`` with :data:`ADMITTED_REQUEST_CONFLICT` for another digest."""
        with refused():
            return _record(retry_terminal_admission(self._store.holder(), epoch=epoch, principal_id=principal_id,
                                                    session_id=session_id, request_id=request_id, payload=payload,
                                                    intent=intent))

    def pending_targets(self, *, statuses: frozenset[str], principal_id: str | None = None) -> frozenset[str]:
        """The distinct targets holding an admission in ``statuses`` (and of ``principal_id`` when given)."""
        with refused():
            return owner.pending_targets(self._store.holder(), statuses=statuses, principal_id=principal_id)

    def list_unknown(self) -> builtins.list[AdmissionRecord]:
        """Every ``unknown`` admission in ``seq`` order."""
        with refused():
            return [_record(row) for row in owner.list_unknown(self._store.holder())]

    def has_pending(self, *, session_ids: Sequence[str] = (), statuses: frozenset[str] | None = None) -> bool:
        """Whether a row targets one of ``session_ids`` (any target when empty) with a status in ``statuses`` (any
        status when ``None``)."""
        with refused():
            return owner.has_pending(self._store.holder(), session_ids=tuple(session_ids), statuses=statuses)

    def ledger_busy(self, session_id: str, target: str) -> bool:
        """A queued, started or unknown admission on ``session_id``, or a live worker on ``session_id`` or ``target``."""
        with refused():
            return owner._busy(self._store.holder(), session_id, target)

    def webhook_ingress_payloads(self, *, chat_id: str) -> builtins.list[Mapping[str, Any]]:
        """Payloads of the signed webhook ingress admissions for ``chat_id``: ``native_text_v1.source`` names the chat
        on platform ``webhook`` and carries no ``automation``."""
        with refused():
            return owner.webhook_ingress_payloads(self._store.holder(), chat_id)

    def unfinalized_webhook_admissions(self) -> builtins.list[str]:
        """Ids of terminal webhook ingress admissions with a generation whose ``webhook`` session has not ended."""
        with refused():
            return owner.unfinalized_webhook_admissions(self._store.holder())

    def terminal_ids(self, admission_ids: Sequence[str]) -> frozenset[str]:
        """The given ids that are terminal, live or tombstoned."""
        with refused():
            return owner.terminal_ids(self._store.holder(), admission_ids)

    def api_compaction_candidates(self) -> builtins.list[str]:
        """Terminal API admissions carrying an inline image beside committed media, or a client history outside
        ``responses:``."""
        with refused():
            return owner.api_compaction_candidates(self._store.holder())

    def history_mentions(self, references: Sequence[Mapping[str, Any]]) -> tuple[int, frozenset[str]]:
        """One read: the highest ``messages.id`` and the reference paths a transcript row mentions by their
        ``<sha256>/<name>`` tail, raw or JSON-escaped."""
        with refused():
            watermark, mentioned = media.history_mentions(self._store.holder(), list(references))
        return watermark, frozenset(mentioned)

    def settled_media(self) -> builtins.list[Sequence[Mapping[str, Any]]]:
        """The ``attachments_v1`` and ``native_text_v1`` media lists of terminal admissions, one list per row."""
        with refused():
            return media.settled_media(self._store.holder())

    def retired_candidates(self, kind: Literal["media", "spillover"]) -> builtins.list[tuple[str, Any]]:
        """``(key, decoded value)`` of the durable retirement candidates of ``kind`` in key order."""
        with refused():
            return media.retired_candidates(self._store.holder(), kind)


register_repository("admissions", SQLiteAdmissionRepository, {"durable_admissions": True})
