"""Authority vocabulary tests.

Checks the vocabulary the authority repositories share: the fence types and their error discrimination, the three authority capability flags on every assembled backend, and the retired-outcome type.

The runtime, admissions, worker-execution, and binding protocols exist in their capability modules; each capability suite tests its own composite verbs end to end. Nothing here counts as that coverage.
"""

from __future__ import annotations


from persistence import (
    AuthorityEpoch,
    ExecutionGeneration,
    FenceStale,
    PersistenceError,
    ProofRejected,
    RetiredSessionError,
    SessionId,
    SessionRevision,
    StaleFenceKind,
    UnknownExecution,
)
from tests.contracts._scopes import profile_scope

# ── Fence vocabulary ────────────────────────────────────────


def test_fence_stale_discriminates_the_three_staleness_kinds():
    # One catchable class, three discriminated kinds carrying the guarded
    # entity; the stale_epoch/stale_generation/
    # revision_conflict reasons map onto exactly these.
    for kind in StaleFenceKind:
        error = FenceStale(kind, "session", "sess-1")
        assert error.kind is kind
        assert (error.entity, error.entity_id) == ("session", "sess-1")
        assert kind.value in str(error)
    assert {k.value for k in StaleFenceKind} == {
        "stale_epoch",
        "stale_generation",
        "revision_conflict",
    }


def test_authority_errors_are_persistence_errors_but_never_each_other():
    # FenceStale never masquerades as a lease loss or StoreReplaced and the barrier,
    # proof, and retirement refusals stay their own catchable conditions; an
    # application boundary still contains the whole family via PersistenceError.
    from persistence import CompressionBusy, StoreReplaced, TurnLeaseLost

    fence = FenceStale(StaleFenceKind.STALE_EPOCH, "runtime_epoch", "singleton")
    barrier = UnknownExecution("admission", "adm-1")
    proof = ProofRejected("worker_execution", "exec-1")
    retired = RetiredSessionError(SessionId("sess-gone"))
    errors = [fence, barrier, proof, retired]
    for error in errors:
        assert isinstance(error, PersistenceError)
        assert not isinstance(error, (TurnLeaseLost, CompressionBusy, StoreReplaced))
    distinct = {type(error) for error in errors}
    assert len(distinct) == 4
    assert retired.session_id == SessionId("sess-gone")


def test_fence_counters_are_distinct_spine_types():
    # The three fence values flow as plain ints under distinct NewType names.
    epoch = AuthorityEpoch(3)
    revision = SessionRevision(7)
    generation = ExecutionGeneration(2)
    assert (epoch, revision, generation) == (3, 7, 2)


# ── Capability flags on every assembled backend ──────────────────

# Flag -> the assembled attributes whose registered repositories earn it (the
# tests.contracts.conftest._AUTHORITY_SUITE_FLAGS map's assembly-side mirror). receipted_writes needs at
# least one of its two owners implemented and registered.
_FLAG_OWNERS = {
    "authority_fences": ("runtime",),
    "durable_admissions": ("admissions",),
    "receipted_writes": ("worker_executions", "bindings"),
}


def _registered(backend, attribute: str) -> bool:
    return getattr(backend.open(profile_scope("authority-spine")), attribute, None) is not None


def test_authority_flags_declared_and_honest(backend):
    # The three flags must be present and boolean. A true flag without an available owning repository fails; a false flag with an available repository is allowed.
    for flag, owners in _FLAG_OWNERS.items():
        value = getattr(backend.capabilities, flag)
        assert isinstance(value, bool)
        if not any(_registered(backend, attribute) for attribute in owners):
            assert value is False, f"{flag} promised with no registered owner among {owners}"
