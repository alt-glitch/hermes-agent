"""The worker execution repository on SQLite: ``SQLiteWorkerExecutionRepository`` and its six sibling worker protocols on
one object, registered as the store's ``worker_executions``.

Each verb builds the wire payload of its operation from its typed parameters, runs its transaction body
inside :func:`refused`, and converts the stored result to the contract record. Every receipted verb goes through the
one receipt transaction of :mod:`._receipt`; a verb whose payload carries open keyword keys checks that key set before
the store, so a malformed set answers ``invalid_params`` whatever the epoch.
"""

from __future__ import annotations

from typing import Any, Literal, Mapping, Optional, Sequence, Unpack

from persistence.authority.admissions import AdmissionId
from persistence.authority.vocabulary import OwnerRule
from persistence.conversation.messages import ConversationPeer
from persistence.conversation.sessions import SessionLifecycleStatus, TitleSource
from persistence.core.errors import AuthorityRefusal, CompressionPublishRefused
from persistence.core.fences import AuthorityEpoch, ExecutionGeneration
from persistence.core.identity import JsonValue, MessageId, SessionId
from persistence.workers.compaction import (
    WorkerArchiveResult, WorkerCompaction, WorkerCompressionPublication, WorkerPublishResult,
)
from persistence.workers.compression import WorkerCooldown, WorkerCooldownSnapshot
from persistence.workers.compression_reads import WorkerLineageView
from persistence.workers.delegations import (
    WorkerDelegationChild, WorkerDelegationClaim, WorkerDelegationCompletion, WorkerDelegationDispatch,
    WorkerDelegationPayload, WorkerDelegationView, delegation_payload,
)
from persistence.workers.executions import (
    AdmissionWorkerScope, ChildExecution, ChildReservation, WorkerAuxiliaryUsage, WorkerExecutionId,
    WorkerExecutionRecord, WorkerKind, WorkerMainUsage, WorkerStatus, WorkerTurnLease,
)
from persistence.workers.sessions import (
    RowAnnotation, ToolPin, TranscriptAppendOptions, WorkerActivity, WorkerAppendResult, WorkerBillingRoute,
    WorkerMessage, WorkerSessionCreate, WorkerTitleResult,
)

from .._backend import SQLiteStore, register_repository
from ..authority._runtime import _worker_public, refused
from . import _gateway
from ._compression import worker_claim_origin, worker_retry_target
from ._receipt import mutate_worker_execution

__all__ = ["SQLiteWorkerExecutionRepository"]

_AUXILIARY_USAGE_KEYS = WorkerAuxiliaryUsage.__required_keys__ | WorkerAuxiliaryUsage.__optional_keys__
_CREATE_KEYS = WorkerSessionCreate.__required_keys__ | WorkerSessionCreate.__optional_keys__
_APPEND_OPTION_KEYS = TranscriptAppendOptions.__required_keys__ | TranscriptAppendOptions.__optional_keys__


def _key_set(keys: Any, allowed: frozenset[str], required: frozenset[str] = frozenset()) -> None:
    """A keyword payload's key set, checked before the store."""
    if set(keys) - allowed or required - set(keys):
        raise AuthorityRefusal('invalid_params')


def _record(public: Mapping[str, Any]) -> WorkerExecutionRecord:
    return WorkerExecutionRecord(
        execution_id=WorkerExecutionId(public['execution_id']), session_id=SessionId(public['session_id']),
        kind=WorkerKind(public['kind']), owner_epoch=AuthorityEpoch(public['owner_epoch']),
        generation=ExecutionGeneration(public['generation']), status=WorkerStatus(public['status']),
        last_sequence=public['last_sequence'],
    )


def _messages(messages: Sequence[Any]) -> list[Any]:
    return [dict(message) if isinstance(message, Mapping) else message for message in messages]


def _annotations(result: Mapping[str, Any]) -> tuple[RowAnnotation, ...]:
    return tuple(RowAnnotation.from_wire(annotation) for annotation in result['annotations'])


class SQLiteWorkerExecutionRepository:
    """See ``SQLiteWorkerExecutionRepository`` and its six sibling protocols."""

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    def _persist(self, operation: str, payload: Any, *, epoch: Any, execution_id: Any, session_id: Any,
                 generation: Any, sequence: Any) -> Any:
        with refused():
            return mutate_worker_execution(self._store.holder(), epoch=epoch, execution_id=execution_id,
                                           session_id=session_id, generation=generation, sequence=sequence,
                                           operation=operation, payload=payload)

    def _value(self, operation: str, payload: Any, epoch: Any, execution_id: Any, session_id: Any, generation: Any,
               sequence: Any) -> Any:
        return self._persist(operation, payload, epoch=epoch, execution_id=execution_id, session_id=session_id,
                             generation=generation, sequence=sequence)['value']

    def _ledger(self, operation: str, payload: Any, epoch: Any, execution_id: Any, session_id: Any, generation: Any,
                sequence: Any, worker_pid: Any, worker_birth: Any, owner_started_at: int | None = None,
                probe_refused: str | None = None) -> Any:
        with refused():
            return _gateway.persist_worker_delegation(
                self._store.holder(), epoch=epoch, execution_id=execution_id, session_id=session_id,
                generation=generation, sequence=sequence, operation=operation, payload=payload, worker_pid=worker_pid,
                worker_birth=worker_birth, owner_started_at=owner_started_at, probe_refused=probe_refused)['value']

    # ── SQLiteWorkerExecutionRepository ─────────────────────────────────────────────

    def register(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, kind: WorkerKind, adoption_secret: str, require_idle: bool = False) -> WorkerExecutionRecord:
        """Register an execution on ``session_id``.

        Before the store: ``execution_id``, ``session_id`` and ``adoption_secret`` must be non-empty strings of at
        most 1024 characters and ``kind`` a :class:`WorkerKind` value (``invalid_params``). In one write: epoch
        fence; the session (``not_found``); its runtime generation equal to ``generation`` (``stale_generation``); an
        existing row with the same session, generation, kind, owner epoch and secret digest is returned, any other
        existing row is ``admission_conflict``; over the session's runtime lineage (its physical target, its local
        owner when the owner's lineage holds it, and every compression relative), ``require_idle`` refuses a queued,
        started or unknown admission (``stale_generation``), a registered, running or unknown worker refuses
        (``stale_generation``), an unknown admission refuses (``unknown_execution``); a lineage walk past the chain
        cap is ``storage_unavailable``. The new row is ``registered`` under ``epoch`` with ``last_sequence`` 0 and
        the SHA-256 of the secret as its adoption digest."""
        from ._executions import register_worker_execution
        with refused():
            row = register_worker_execution(self._store.holder(), epoch=epoch, execution_id=execution_id,
                                            session_id=session_id, generation=generation,
                                            kind=getattr(kind, 'value', kind), adoption_secret=adoption_secret,
                                            require_idle=require_idle)
        return _record(row)

    def adopt(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, adoption_secret: str) -> WorkerExecutionRecord:
        """Re-own the execution under ``epoch`` on proof of its secret.

        A secret outside the text bound is ``invalid_params`` before the store. In one write: epoch fence; the
        assignment; a terminal execution ``stale_generation``; a digest mismatch (compared in constant time)
        ``permission_denied``; an ``admission-worker:`` execution owned by another epoch ``stale_epoch``; the one
        started or unknown admission linked to the session (target or lineage) at the generation and the row's owner
        epoch moves to ``epoch`` as ``started`` (two linked admissions are ``admission_conflict``); the row becomes
        ``running`` under ``epoch``."""
        from ._executions import adopt_worker_execution
        with refused():
            row = adopt_worker_execution(self._store.holder(), epoch=epoch, execution_id=execution_id,
                                         session_id=session_id, generation=generation, adoption_secret=adoption_secret)
        return _record(row)

    def reserve_for_admission(self, *, epoch: AuthorityEpoch, admission_id: AdmissionId, principal_id: str, profile_id: str, pid: int, birth: float, secret: str,
                              owner: OwnerRule | None, worker_subject: str | None = None) -> AdmissionWorkerScope:
        """Reserve a private compute worker for an admission ``epoch`` started
        (gateway/session_worker_reservation.py:251-293). The caller verifies the process identity (``pid``,
        ``birth``) and mints ``secret`` before the call.

        In one write: epoch fence; the admission (live or tombstone, else ``not_found``); not ``started`` under
        ``epoch`` is ``producer_not_started``; a stored principal that does not belong to ``principal_id`` under
        ``owner`` (``session_rules.legacy_local.same_owner``; without a rule only the equal stamp) is
        ``permission_denied``; the target's runtime generation differing from the admission's is ``stale_generation``
        (a missing target ``not_found``); the physical target is resolved (an invalid binding receipt is
        ``storage_unavailable``); an existing ``admission-worker:<admission_id>`` execution is
        ``admission_conflict``; a non-terminal worker on the physical target ``stale_generation``. Then the physical
        target takes the admission's generation, joins the admission's lineage when it differs from the target, and a
        ``registered`` compute execution is inserted whose digest is the SHA-256 of ``admission_fingerprint`` over
        the scope and the principal the worker authenticates as (``worker_subject``, else ``principal_id``). Returns
        the scope and ``epoch``."""
        with refused():
            scope = _gateway.reserve_admission_worker(self._store.holder(), epoch=epoch, admission_id=admission_id,
                                                      principal_id=principal_id, profile_id=profile_id, pid=pid,
                                                      birth=birth, secret=secret, rule=owner,
                                                      worker_subject=worker_subject)
        return AdmissionWorkerScope(
            profile_id=scope['profile_id'], session_id=SessionId(scope['session_id']),
            execution_id=WorkerExecutionId(scope['execution_id']), generation=ExecutionGeneration(scope['generation']),
            pid=scope['pid'], birth=scope['birth'], secret=scope['secret'], epoch=AuthorityEpoch(scope['epoch']))

    def lose_reservation(self, *, epoch: AuthorityEpoch, admission_id: AdmissionId, execution_id: WorkerExecutionId, generation: ExecutionGeneration) -> None:
        """Revoke a reserved worker whose process was lost (gateway/session_worker_reservation.py:296-317); ``epoch`` is
        the reservation's. In one write: epoch fence; the admission (``not_found``); not ``started`` under ``epoch``
        at ``generation`` is ``stale_generation``; a missing worker or one at another generation or epoch is
        ``stale_generation``. The worker becomes terminal (read receipts compacted, children retired), the admission
        ``unknown``, and the target's runtime revision moves by one."""
        with refused():
            _gateway.lose_admission_worker(self._store.holder(), {'admission_id': admission_id}, {
                'epoch': epoch, 'execution_id': execution_id, 'generation': generation})

    def reserve_child(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, secret: str | WorkerDelegationPayload, profile_id: str, pid: int, birth: float, principal: str, max_concurrent_children: int, max_spawn_depth: int, refused: str | None = None) -> ChildReservation:
        """Operation ``child.reserve`` (``gateway/session_worker_child.py``): the digest covers the payload
        ``{"secret"}`` only; the claim fields, the two limits and ``refused`` (the caller's admission-closed or
        unreadable-policy code) are trusted values read before the call. A caller holding the worker's payload as
        sent passes it as a :class:`WorkerDelegationPayload` in place of ``secret``, so a payload of any other shape
        meets the fences first.

        After the fences and the replay, a payload other than ``{"secret"}`` with a string of 16 to 256 characters is
        ``invalid_params``. A refusal is a committed receipt, not an error: ``refused`` when given, else
        ``delegation_depth_exceeded`` when the execution id already holds ``max_spawn_depth`` child separators, else
        ``delegation_capacity`` when the execution has ``max_concurrent_children`` live direct children. Otherwise a
        ``subagent`` session row is minted (``model_config`` ``{"_delegate_from": session_id}``, the parent's
        profile) and a ``running`` child execution at generation 0 under ``epoch``, whose digest is the SHA-256 of
        ``admission_fingerprint`` over the child's scope and ``principal``."""
        from ..authority._runtime import refused as refusals
        payload = secret.payload if isinstance(secret, WorkerDelegationPayload) else {'secret': secret}
        with refusals():
            result = _gateway.reserve_child(
                self._store.holder(), epoch=epoch, execution_id=execution_id, session_id=session_id,
                generation=generation, sequence=sequence, payload=payload,
                identity={'profile_id': profile_id, 'pid': pid, 'birth': birth}, principal=principal,
                limits=(max_concurrent_children, max_spawn_depth), refused=refused)
        child = result.get('child')
        if child is None:
            return ChildReservation(refused=result['refused'])
        return ChildReservation(child=ChildExecution(
            session_id=SessionId(child['session_id']), execution_id=WorkerExecutionId(child['execution_id']),
            generation=ExecutionGeneration(child['generation'])))

    def persist_operation(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, operation: str, payload: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
        """Apply one worker operation from its payload as sent, as the owner's ``worker.persist`` request carries it
        (``gateway/session_worker.py``): every operation a typed verb of the seven worker protocols names except
        ``child.reserve`` and the ``delegation.*`` ledger, whose verbs take values the caller reads. Returns the
        stored receipt result, the wire shape the typed verbs decode (``{"value": ...}`` for most operations).

        An operation outside that set is ``invalid_params`` before the store, as are the sequence and payload checks
        of the receipt transaction; the fences, the replay and the receipt run as for the typed verb, then the
        operation checks its payload and refuses as the typed verb's operation does, ``compression.publish`` raising
        :class:`persistence.CompressionPublishRefused` as :meth:`publish_compression_child` does. A typed verb's own
        checks before the store (an open keyword key set) do not apply: the payload as sent reaches the fences first,
        and the digest is the producer's."""
        try:
            return self._persist(operation, payload, epoch=epoch, execution_id=execution_id, session_id=session_id,  # type: ignore[no-any-return]
                                 generation=generation, sequence=sequence)
        except RuntimeError as exc:
            # The publication body's precondition refusals are plain RuntimeErrors; its typed refusals subclass it.
            if operation != 'compression.publish' or type(exc) is not RuntimeError:
                raise
            raise CompressionPublishRefused(session_id, str(exc)) from exc

    def finish(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> None:
        """Operation ``execution.finish`` with payload ``{}``: the execution becomes terminal, its read receipts are
        compacted, its live descendants are retired (their rows ended ``agent_close``) and a child's own session row
        is ended."""
        self._persist('execution.finish', {}, epoch=epoch, execution_id=execution_id, session_id=session_id,
                      generation=generation, sequence=sequence)

    def record_auxiliary_usage(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, task: str, **usage: Unpack[WorkerAuxiliaryUsage]) -> None:
        """Operation ``usage.auxiliary`` with payload ``dict(usage, task=task)``: keys within
        :class:`WorkerAuxiliaryUsage` plus a non-empty ``task``, bounded as operation ``usage.main``
        (``invalid_params``). Only the attribution row of ``task`` is written (``api_call_count`` defaults to 1; a
        missing model is ``unknown``, missing billing fields stay unset)."""
        _key_set(usage, _AUXILIARY_USAGE_KEYS)
        self._value('usage.auxiliary', dict(usage, task=task), epoch, execution_id, session_id, generation, sequence)

    def verify_claim(self, *, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, adoption_secret: str) -> WorkerExecutionRecord:
        """The owner's per-request claim check (gateway/session_worker.py:48-62), one read: no such execution
        ``not_found``; assigned to another session than ``session_id`` (the target ``publication_target`` resolved)
        ``permission_denied``; ``generation`` not an int or not the row's generation ``stale_generation`` (no session
        counter, no epoch fence); the secret's digest unequal to the stored one ``permission_denied``. Returns the
        current record, terminal included."""
        with refused():
            row = _gateway.verify_claim(self._store.holder(), {'execution_id': execution_id, 'session_id': session_id,
                                                                'generation': generation}, adoption_secret)
        return _record(_worker_public(row))

    def execution_session(self, *, execution_id: WorkerExecutionId) -> SessionId | None:
        """The session an execution is assigned to, ``None`` when there is no such execution
        (gateway/session_managed_worker.py:492-497, gateway/session_worker_child.py:131-135)."""
        with refused():
            session_id = _gateway.execution_session(self._store.holder(), execution_id)
        return None if session_id is None else SessionId(session_id)

    def has_live_worker(self) -> bool:
        """Whether any execution is not terminal (gateway/run_idle_exit.py:131)."""
        with refused():
            return _gateway.has_live_worker(self._store.holder())

    # ── SQLiteWorkerExecutionRepository ────────────────────────────────────────────────────

    def set_session_title(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, title: str | None, source: TitleSource) -> WorkerTitleResult:
        """``session.title`` with ``{"title", "source"}``: the title store's write under provenance precedence; a
        refusal of the title store is the receipt ``value`` False with ``error`` and ``title_candidate``, not an
        error."""
        result = self._persist('session.title', {'title': title, 'source': getattr(source, 'value', source)}, epoch=epoch,
                               execution_id=execution_id, session_id=session_id, generation=generation, sequence=sequence)
        return WorkerTitleResult(value=bool(result['value']), error=result.get('error'),
                                 title_candidate=result.get('title_candidate'))

    def set_session_title_source(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, source: TitleSource) -> bool:
        """``session.title_source`` with ``{"source"}``: overwrite the provenance of a titled session; False when
        untitled."""
        return bool(self._value('session.title_source', {'source': getattr(source, 'value', source)}, epoch,
                                execution_id, session_id, generation, sequence))

    def next_session_title(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, base_title: str) -> str:
        """``session.next_title`` with ``{"base_title"}``: ``base_title`` must be the session's title or the
        ``title_candidate`` of a receipt of a running execution on the session (``permission_denied``); answers
        ``base`` when no stored title equals it or starts ``"base #"``, else ``"base #N"`` one past the highest
        number (at least 2). No row changes."""
        return str(self._value('session.next_title', {'base_title': base_title}, epoch, execution_id, session_id,
                               generation, sequence))

    def touch_session_activity(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, activity: WorkerActivity) -> None:
        """``session.activity``: stamp and bounded labels move together, only when the stamp moves strictly forward."""
        payload = {'ts': activity.ts, 'description': activity.description, 'provenance': activity.provenance}
        self._value('session.activity', payload, epoch, execution_id, session_id, generation, sequence)

    def clear_session_activity(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> None:
        """``session.activity_clear``: description ``""`` and provenance ``unknown``; the stamp stays."""
        self._value('session.activity_clear', {}, epoch, execution_id, session_id, generation, sequence)

    def set_session_billing_route(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, route: WorkerBillingRoute) -> None:
        """``session.billing_route``: provider and base URL replaced, ``billing_mode`` kept when ``None``. The stored
        system prompt is not touched."""
        payload = {'provider': route.provider, 'base_url': route.base_url, 'billing_mode': route.billing_mode}
        self._value('session.billing_route', payload, epoch, execution_id, session_id, generation, sequence)

    def set_latest_user_api_content(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, content: JsonValue, api_content: str) -> int:
        """``session.api_content``: ``api_content`` (surrogates scrubbed) on the newest active user row when its stored
        content equals ``content`` encoded; the rows changed, 0 or 1."""
        return int(self._value('session.api_content', {'content': content, 'api_content': api_content}, epoch,
                               execution_id, session_id, generation, sequence))

    def set_message_api_content(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, row_id: MessageId, content: JsonValue, api_content: str) -> int:
        """``session.message_api_content``: as ``set_latest_user_api_content`` on the active user row ``row_id`` of this
        session; ``row_id`` a positive int."""
        payload = {'row_id': row_id, 'content': content, 'api_content': api_content}
        return int(self._value('session.message_api_content', payload, epoch, execution_id, session_id, generation,
                               sequence))

    def set_user_message_content(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, row_id: MessageId, content: JsonValue, display_metadata: Optional[Mapping[str, JsonValue]] = None) -> int:
        """``session.user_content``: rewrite the content of the active user row ``row_id`` of this session; the rows
        changed, 0 or 1. With ``display_metadata`` (sent as the payload key ``display_metadata``) it is merge-patched
        into the row's display metadata (its keys win, a ``None`` value removes the key, other keys stay) and its
        ``api_content`` cleared; a payload key other than ``row_id``, ``content`` and ``display_metadata`` is
        ``invalid_params``."""
        payload: dict[str, Any] = {'row_id': row_id, 'content': content}
        if display_metadata is not None:
            payload['display_metadata'] = dict(display_metadata)
        return int(self._value('session.user_content', payload, epoch, execution_id, session_id, generation, sequence))

    def create_session(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, **fields: Unpack[WorkerSessionCreate]) -> SessionId:
        """``session.create``: the row must exist with the same ``source`` and every non-None identity facet equal to
        the stored one (``permission_denied``); text keys must be strings and ``model_config`` keys within the
        constructor set (``invalid_params``). The keep-existing upsert fills unset facets (a retired id is
        ``not_found``); on an owner-reserved child row (``_delegate_from``) the constructor keys merge beside the
        marker. Returns ``session_id``."""
        _key_set(fields, _CREATE_KEYS, frozenset({'source'}))
        return SessionId(self._value('session.create', dict(fields), epoch, execution_id, session_id, generation,
                                     sequence))

    def end_session(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, end_reason: str) -> None:
        """``session.end``: end with a non-empty ``end_reason`` unless already ended."""
        self._value('session.end', {'end_reason': end_reason}, epoch, execution_id, session_id, generation, sequence)

    def session_lifecycle(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> SessionLifecycleStatus:
        """``session.lifecycle``: the status the newest row of any visibility implies, ``empty`` without rows."""
        return SessionLifecycleStatus(self._value('session.lifecycle', {}, epoch, execution_id, session_id, generation,
                                                  sequence))

    def set_session_system_prompt(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, system_prompt: str | None) -> None:
        """``session.prompt``: replace the stored prompt snapshot (``None`` clears)."""
        self._value('session.prompt', {'system_prompt': system_prompt}, epoch, execution_id, session_id, generation,
                    sequence)

    def patch_session_sidecars(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, patch: Mapping[str, JsonValue]) -> None:
        """``session.sidecars``: merge ``patch`` (keys within :data:`persistence.workers.vocabulary.SIDECAR_KEYS`,
        ``None`` deletes) into ``model_config``."""
        payload = {'patch': dict(patch) if isinstance(patch, Mapping) else patch}
        self._value('session.sidecars', payload, epoch, execution_id, session_id, generation, sequence)

    def set_session_tool_pin(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, tool_pin: ToolPin | None) -> None:
        """``session.tools`` with ``{"tool_names"}``: ``None`` clears; a list of 1..256-character names, or a mapping
        with ``version`` (str) and ``tools`` (list) and an optional ``delegation_backend`` (str of at most 64),
        encoding to at most 4 MiB."""
        payload = {'tool_names': dict(tool_pin) if isinstance(tool_pin, Mapping) else tool_pin}
        self._value('session.tools', payload, epoch, execution_id, session_id, generation, sequence)

    def latest_conversation_role(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> str | None:
        """``session.tail_role``: the role of the newest active row that is not ``session_meta`` or ``system``."""
        return self._value('session.tail_role', {}, epoch, execution_id, session_id, generation, sequence)  # type: ignore[no-any-return]

    def message_role(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, row_id: int) -> str | None:
        """``session.row_role``: the role of active row ``row_id`` of this session, else ``None``; ``row_id`` an int."""
        return self._value('session.row_role', {'row_id': row_id}, epoch, execution_id, session_id, generation, sequence)  # type: ignore[no-any-return]

    def append_transcript(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, messages: Sequence[WorkerMessage], **options: Unpack[TranscriptAppendOptions]) -> WorkerAppendResult:
        """``transcript.append`` with ``{"messages"[, "turn_lease_holder"]}``: at most 1000 dicts within
        :data:`persistence.workers.vocabulary.WORKER_MESSAGE_FIELDS` with role user, assistant, system or tool
        (``invalid_params``); a ``_row_id`` outside this transcript is ``permission_denied``; then the transcript
        append with its write guards (``TurnLeaseLost``, ``CompressionInProgress``, ``CompressionClosed``). Backend
        lease reclaim: a stale compression lock or turn lease whose holder process is dead is deleted inside the
        append guard."""
        _key_set(options, _APPEND_OPTION_KEYS)
        result = self._persist('transcript.append', {'messages': _messages(messages), **options}, epoch=epoch,
                               execution_id=execution_id, session_id=session_id, generation=generation, sequence=sequence)
        return WorkerAppendResult(count=result['count'], annotations=_annotations(result))

    # ── SQLiteWorkerExecutionRepository ───────────────────────────────────────────

    def acquire_compression_lock(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, lease: WorkerTurnLease) -> bool:
        """``compression.lock.acquire``: the session's compression lock for ``lease.holder`` until now +
        ``ttl_seconds``; an expired lock or one whose holder this host proves dead is reclaimed; a live lock of the
        same holder answers True unchanged, another holder's False."""
        payload = {'holder': lease.holder, 'ttl_seconds': lease.ttl_seconds}
        return bool(self._value('compression.lock.acquire', payload, epoch, execution_id, session_id, generation, sequence))

    def renew_compression_lock(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, lease: WorkerTurnLease) -> bool:
        """``compression.lock.renew``: move the expiry of ``lease.holder``'s lock to now + ``ttl_seconds``, expired or
        not; True when a row changed."""
        payload = {'holder': lease.holder, 'ttl_seconds': lease.ttl_seconds}
        return bool(self._value('compression.lock.renew', payload, epoch, execution_id, session_id, generation, sequence))

    def compression_lock_holder(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> str | None:
        """``compression.lock.holder`` with ``{}``: the holder of the unexpired lock, else ``None``; a replay answers
        the holder recorded then."""
        return self._value('compression.lock.holder', {}, epoch, execution_id, session_id, generation, sequence)  # type: ignore[no-any-return]

    def cleanup_compression_lock(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, target_session_id: SessionId, holder: str) -> None:
        """``compression.cleanup`` with ``{"target", "holder"}``: the target readable by the worker and on its
        conversation key (``permission_denied``); then ``holder``'s lock on the target is deleted."""
        self._value('compression.cleanup', {'target': target_session_id, 'holder': holder}, epoch, execution_id,
                    session_id, generation, sequence)

    def record_compression_cooldown(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, cooldown: WorkerCooldown) -> None:
        """``compression.cooldown.record``: the stored deadline merge-maxes with ``cooldown_until``; the error is always
        replaced."""
        payload = {'cooldown_until': cooldown.cooldown_until, 'error': cooldown.error}
        self._value('compression.cooldown.record', payload, epoch, execution_id, session_id, generation, sequence)

    def restore_compression_cooldown(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, snapshot: WorkerCooldownSnapshot) -> None:
        """``compression.cooldown.restore`` with ``{"snapshot"}``: deadline and error written as captured; a snapshot
        taken without a session row, or a read-back that differs, is :class:`persistence.CooldownRestoreRefused` and
        commits nothing."""
        payload = {'snapshot': {'session_exists': snapshot.session_exists, 'cooldown_until': snapshot.cooldown_until,
                                'error': snapshot.error}}
        self._value('compression.cooldown.restore', payload, epoch, execution_id, session_id, generation, sequence)

    def clear_compression_cooldown(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> None:
        """``compression.cooldown.clear`` with ``{}``: the restore of ``(True, None, None)``."""
        self._value('compression.cooldown.clear', {}, epoch, execution_id, session_id, generation, sequence)

    def set_compression_fallback_streak(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, streak: int) -> None:
        """``compression.fallback`` with ``{"value"}``: a non-negative int."""
        self._value('compression.fallback', {'value': streak}, epoch, execution_id, session_id, generation, sequence)

    def set_compression_ineffective_count(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, count: int) -> None:
        """``compression.ineffective`` with ``{"value"}``: a non-negative int."""
        self._value('compression.ineffective', {'value': count}, epoch, execution_id, session_id, generation, sequence)

    def set_compression_recovery_deadline(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, deadline: float | None) -> None:
        """``compression.recovery`` with ``{"value"}``: a finite number of epoch seconds, or ``None`` to disarm."""
        self._value('compression.recovery', {'value': deadline}, epoch, execution_id, session_id, generation, sequence)

    def compression_watermark(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> int:
        """``compression.watermark`` with ``{}``: the newest active row id of the session, 0 when none."""
        return int(self._value('compression.watermark', {}, epoch, execution_id, session_id, generation, sequence))

    def reopen_orphaned_compression(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int) -> bool:
        """``compression.reopen`` with ``{}``: clear the compression end stamp of a session with no continuation child
        and no live lock (an expired lock row is deleted); False otherwise."""
        return bool(self._value('compression.reopen', {}, epoch, execution_id, session_id, generation, sequence))

    def compression_boundary(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, peer: ConversationPeer) -> int | None:
        """``compression.boundary`` with ``{"session_key", "source"}``: the peer must be the worker session's own
        (``permission_denied``); the conversation generation ``SQLiteMessageRepository.latest_conversation_boundary``
        reads."""
        payload = {'session_key': peer.session_key, 'source': peer.source}
        return self._value('compression.boundary', payload, epoch, execution_id, session_id, generation, sequence)  # type: ignore[no-any-return]

    # ── SQLiteWorkerExecutionRepository ────────────────────────────────────────────────

    def compression_session_context(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, target_session_id: SessionId) -> Mapping[str, JsonValue]:
        """``compression.context`` with ``{"target"}``: the target's full ``sessions`` row as a row dict (``id``, every
        column, ``model_config`` and ``origin_json`` as stored text, ``system_prompt`` and ``tool_names`` resolved,
        ``_reset_from`` / ``_branched_from`` lifted from the markers)."""
        return self._persist('compression.context', {'target': target_session_id}, epoch=epoch, execution_id=execution_id,  # type: ignore[no-any-return]
                             session_id=session_id, generation=generation, sequence=sequence)['session']

    def compression_lineage_view(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, target_session_id: SessionId) -> WorkerLineageView:
        """``compression.lineage`` with ``{"target"}``: the target's :class:`WorkerLineageView`."""
        view = self._persist('compression.lineage', {'target': target_session_id}, epoch=epoch, execution_id=execution_id,
                             session_id=session_id, generation=generation, sequence=sequence)
        return WorkerLineageView(
            readable_ids=tuple(SessionId(s) for s in view['readable_ids']), lineage=tuple(SessionId(s) for s in view['lineage']),
            root=SessionId(view['root']), tip=SessionId(view['tip']), resume=SessionId(view['resume']),
            identity=(bool(view['identity'][0]), str(view['identity'][1])), tool_root=SessionId(view['tool_root']))

    def compression_history(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, target_session_id: SessionId, include_ancestors: bool, include_inactive: bool, repair_alternation: bool, include_row_ids: bool, include_compacted: bool) -> tuple[Mapping[str, JsonValue], ...]:
        """``compression.history`` with the target and the five flags as sent (each a bool, else ``invalid_params``):
        the target's conversation dicts as ``get_messages_as_conversation`` loads them (the resume lineage with
        ``include_ancestors``, every row with ``include_inactive``, the deduped display generations with
        ``include_compacted``)."""
        payload = {'target': target_session_id, 'include_ancestors': include_ancestors, 'include_inactive': include_inactive,
                   'repair_alternation': repair_alternation, 'include_row_ids': include_row_ids,
                   'include_compacted': include_compacted}
        return tuple(self._persist('compression.history', payload, epoch=epoch, execution_id=execution_id,
                                   session_id=session_id, generation=generation, sequence=sequence)['messages'])

    # ── SQLiteWorkerExecutionRepository ─────────────────────────────────────────────────

    def compact_transcript(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, compaction: WorkerCompaction) -> WorkerArchiveResult:
        """``compression.archive``: the owner's in-place compaction (``archive_and_compact``) on the worker's session.
        Checks before it: the rows; ``carried_messages`` a list of dicts; ``covered_ids`` positive ints;
        ``unresolved_held`` and ``held_for_cas`` lists of dicts; both watermarks non-negative ints; a non-None
        ``lock_holder`` within the text bound; patch keys within the sidecar set; ``tail_count`` a non-negative int.
        A lost compression lease is :class:`persistence.CompressionInProgress` and a rewritten ``held_for_cas`` row
        :class:`persistence.HeldRowRewritten`; both commit nothing."""
        result = self._persist('compression.archive', compaction.payload(), epoch=epoch, execution_id=execution_id,
                               session_id=session_id, generation=generation, sequence=sequence)
        return WorkerArchiveResult(value=int(result['value']), annotations=_annotations(result))

    def publish_compression_child(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, publication: WorkerCompressionPublication) -> WorkerPublishResult:
        """``compression.publish``: ``child_session_id`` and ``compression_lock_holder`` within the text bound, both
        watermarks non-negative ints, ``require_compression_lease`` True, ``require_lease_refresh`` a bool,
        ``lease_ttl_seconds`` in ``[0.1, 3600]``, the rows; a non-None ``source``, ``cwd`` or ``profile_name``
        unequal to the parent's, a lineage marker unequal to the parent's, or an existing child id is
        ``permission_denied``; no registered or running worker on the parent is ``stale_generation``. In one
        transaction: the owner's publication body (lease refresh and check, :class:`persistence.CompressionBusy`; the
        parent's closure, :class:`persistence.CompressionPublishRefused`; the child row and its rows), the goal,
        heartbeat and loop state moved to the child, the child's runtime generation set to the worker's, the worker
        moved onto the child, and its started or unknown admissions whose lineage ends at the parent extended by the
        child. An identical replay addressed to the parent after the move resolves through the recorded assignment."""
        result = self.persist_operation(epoch=epoch, execution_id=execution_id, session_id=session_id,
                                        generation=generation, sequence=sequence, operation='compression.publish',
                                        payload=publication.payload())
        moved = result['worker_assignment']
        if not isinstance(moved, Mapping):
            raise RuntimeError(f"unexpected worker_assignment payload: {moved!r}")
        return WorkerPublishResult(parent=SessionId(str(moved['parent'])), session_id=SessionId(str(moved['session_id'])),
                                   annotations=_annotations(result))

    def append_compression_transcript(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, messages: Sequence[WorkerMessage], compression_lock_holder: str | None, turn_lease_holder: str | None, turn_lease_ttl_seconds: float) -> WorkerAppendResult:
        """``compression.append``: the rows; non-None holders within the text bound; ``turn_lease_ttl_seconds`` in
        ``[0.1, 3600]``; then the transcript append under the compression lock and the turn lease (``TurnLeaseLost``,
        ``CompressionInProgress``, ``CompressionClosed``, ``CompressionBusy``). Backend lease reclaim: a stale
        compression lock or turn lease whose holder process is dead is deleted inside the append guard."""
        payload = {'messages': _messages(messages), 'compression_lock_holder': compression_lock_holder,
                   'turn_lease_holder': turn_lease_holder, 'turn_lease_ttl_seconds': turn_lease_ttl_seconds}
        result = self._persist('compression.append', payload, epoch=epoch, execution_id=execution_id,
                               session_id=session_id, generation=generation, sequence=sequence)
        return WorkerAppendResult(count=result['count'], annotations=_annotations(result))

    # ── SQLiteWorkerExecutionRepository ────────────────────────────────────────────────────

    def claim_origin(self, *, execution_id: WorkerExecutionId, session_id: SessionId) -> SessionId:
        """The session the execution's claim is bound to: the parent recorded by its lowest-sequence publication
        receipt, else ``session_id`` unchanged. Nothing is validated."""
        with refused():
            return SessionId(worker_claim_origin(self._store.holder(), {'execution_id': execution_id,
                                                                        'session_id': session_id}))

    def publication_target(self, *, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, operation: str, payload: Mapping[str, JsonValue]) -> SessionId:
        """The session a worker request addresses. Any ``operation`` other than ``compression.publish`` answers
        ``session_id`` without reading. For a publication, ``operation`` and ``payload`` are digest inputs only: when
        the receipt at ``sequence`` has the same digest and recorded a move from ``session_id``, the worker's current
        session is resolved instead; then the assignment check runs (no such execution ``not_found``, another session
        ``permission_denied``, a generation other than the row's or the session's ``stale_generation``) and the
        resolved session is returned."""
        params = {'execution_id': execution_id, 'session_id': session_id, 'generation': generation,
                  'sequence': sequence, 'operation': operation, 'payload': payload}
        with refused():
            return SessionId(worker_retry_target(self._store.holder(), params))

    # ── SQLiteWorkerExecutionRepository ────────────────────────────────────────────────

    def dispatch_delegation(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, dispatch: WorkerDelegationDispatch | WorkerDelegationPayload, worker_pid: int, worker_birth: float, owner_started_at: int | None, probe_refused: Literal['permission_denied', 'worker_not_live'] | None = None) -> None:
        """``delegation.dispatch`` (gateway/session_worker_delegation.py:48-86). The payload: exactly the seven keys,
        the id text, a finite non-negative ``dispatched_at``, task keys within ``DELEGATION_TASK_KEYS``; a session
        that is missing or whose source is not in ``DELEGATION_ORIGIN_SOURCES`` is ``unsupported_producer``; route
        keys other than the session's own are ``permission_denied``; an existing id is checked for ownership then
        refused ``admission_conflict``; then ``probe_refused`` (the caller's probe of process ``worker_pid`` against
        ``worker_birth``, run before the call) is raised; then the row is inserted ``running`` with ``owner_pid``
        ``worker_pid`` and ``owner_started_at``. An exact replay returns the stored receipt and ignores both probe
        values."""
        self._ledger('delegation.dispatch', delegation_payload(dispatch), epoch, execution_id, session_id, generation, sequence,
                     worker_pid, worker_birth, owner_started_at=owner_started_at, probe_refused=probe_refused)

    def complete_delegation(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, completion: WorkerDelegationCompletion | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> None:
        """``delegation.complete``: the keys ``event`` and ``result``, plus ``delivery`` when sent; a delivery other
        than ``pending`` or ``delivered``, event keys outside ``DELEGATION_EVENT_KEYS``, a ``type`` other than
        ``async_delegation``, a status outside ``DELEGATION_COMPLETION_STATUSES`` or a result that is not a dict are
        ``invalid_params``; ownership; route keys repeating the dispatch (``permission_denied``); a finite
        non-negative ``completed_at``; a delegation no longer running is ``admission_conflict``. The row takes the
        status, completion time, event, result and delivery (``pending`` when the key is absent)."""
        self._ledger('delegation.complete', delegation_payload(completion), epoch,
                     execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def record_delegation_child(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, child: WorkerDelegationChild | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> None:
        """``delegation.child`` (:108-121): ownership; an entry dict with a non-negative int ``task_index``; a running
        delegation keeps one entry per index in its partial result, any other is left untouched."""
        self._ledger('delegation.child', delegation_payload(child), epoch,
                     execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def read_delegation(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, delegation_id: str | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> WorkerDelegationView:
        """``delegation.read`` (:124-129): ownership, then the view."""
        return WorkerDelegationView(**self._ledger('delegation.read', delegation_payload(delegation_id), epoch,
                                                   execution_id, session_id, generation, sequence, worker_pid,
                                                   worker_birth))

    def _delivery(self, action: str, claim: WorkerDelegationClaim | WorkerDelegationPayload, *identity: Any) -> bool:
        return bool(self._ledger('delegation.' + action, delegation_payload(claim), *identity))

    def claim_delegation_delivery(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, claim: WorkerDelegationClaim | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> bool:
        """``delegation.claim`` (:132-143): ownership and token text; a running delegation answers False; a pending
        delivery whose claim is free or older than ``DELEGATION_CLAIM_STALE_SECONDS`` takes the token and one
        attempt."""
        return self._delivery('claim', claim, epoch, execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def ack_delegation_delivery(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, claim: WorkerDelegationClaim | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> bool:
        """``delegation.ack`` (:146-164): for a pending delivery held by the token, delivered now and the claim
        released; else False."""
        return self._delivery('ack', claim, epoch, execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def drop_delegation_delivery(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, claim: WorkerDelegationClaim | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> bool:
        """``delegation.drop``: as ``ack``, the delivery dropped."""
        return self._delivery('drop', claim, epoch, execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def defer_delegation_delivery(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, claim: WorkerDelegationClaim | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> bool:
        """``delegation.defer``: as ``ack``, one attempt refunded (never below 0)."""
        return self._delivery('defer', claim, epoch, execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def release_delegation_delivery(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, claim: WorkerDelegationClaim | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> bool:
        """``delegation.release``: as ``ack``, the delivery dropped once its attempts reach
        ``DELEGATION_MAX_DELIVERY_ATTEMPTS``."""
        return self._delivery('release', claim, epoch, execution_id, session_id, generation, sequence, worker_pid, worker_birth)

    def withdraw_delegation(self, *, epoch: AuthorityEpoch, execution_id: WorkerExecutionId, session_id: SessionId, generation: ExecutionGeneration, sequence: int, delegation_id: str | WorkerDelegationPayload, worker_pid: int, worker_birth: float) -> None:
        """``delegation.unscheduled`` (:167-173): ownership; only a running delegation without a result is deleted
        (``admission_conflict`` otherwise)."""
        self._ledger('delegation.unscheduled', delegation_payload(delegation_id), epoch, execution_id, session_id,
                     generation, sequence, worker_pid, worker_birth)

    def pending_delegation_event(self, *, execution_id: WorkerExecutionId, session_id: SessionId, delegation_id: str) -> Mapping[str, JsonValue] | None:
        """One read after a completion commits (:221-224): ownership, then the stored event while its delivery is
        pending, else ``None``."""
        with refused():
            return _gateway.pending_delegation_event(self._store.holder(), session_id=session_id,  # type: ignore[no-any-return]
                                                     execution_id=execution_id, delegation_id=delegation_id)


register_repository("worker_executions", SQLiteWorkerExecutionRepository, {"receipted_writes": True})
