"""Background work of a session, as values: its processes (`hermes.core.background.Process`: list, stop) and
its delegations (`hermes.core.delegation.Delegation`, including live stop and steer), and the checkpoints of its
folder (`rollback.list`, `rollback.diff`: what `/rollback` is drawn from).

Only the server running a process can stop it. Completed commands also appear from the profile's
retained receipts. Only live changes reach the session stream as `process.changed`.
"""

from typing import TYPE_CHECKING

from hermes.agent.checkpoints.store import CheckpointError, CheckpointsOff
from hermes.core.background import OutputChunk, Process
from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import SessionId

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROCESSES_LIST)(processes)
    handlers.add(m.PROCESSES_STOP)(stop)
    handlers.add(m.PROCESSES_FOLLOW)(follow)
    handlers.add(m.DELEGATIONS_LIST)(delegations)
    handlers.add(m.DELEGATIONS_CONTROL)(control_child)
    handlers.add(m.ROLLBACK_LIST)(rollback_list)
    handlers.add(m.ROLLBACK_DIFF)(rollback_diff)


def control_child(call: Call[Services], params: m.ControlChild) -> m.ChildReceipt:
    return m.ChildReceipt(accepted=call.services.engine.control_child(params))


def delegations(call: Call[Services], params: m.SessionRef) -> m.DelegationList:
    return m.DelegationList(delegations=call.services.engine.delegations(params.session))


def processes(call: Call[Services], params: m.SessionRef) -> m.ProcessList:
    return m.ProcessList(processes=call.services.engine.processes(params.session))


def stop(call: Call[Services], params: m.StopProcess) -> Process:
    stopped = call.services.engine.stop_process(params.session, params.process)
    if stopped is None:
        raise Fail("not_found", f"no process {params.process} in {params.session}", path="$.process")
    return stopped


def _stored(call: Call[Services], session: SessionId) -> None:
    """A conversation these methods may open: stored, and not a cron run (opening one would adopt it; main's
    methods need a live session, which a scheduled run never is on its server)."""
    row = call.services.catalog.get(session)
    if row is None:
        raise Fail("not_found", "This conversation is unavailable.")
    if row.source == "cron":
        raise Fail("conflict", "This scheduled run is read-only.")


def rollback_list(call: Call[Services], params: m.SessionRef) -> m.RollbackList:
    """`main`'s `rollback.list` (tui_gateway/methods_tools.py): what its terminal UI and desktop draw `/rollback`
    from."""
    _stored(call, params.session)
    try:
        rows = call.services.engine.use(params.session, lambda session: session.checkpoints())
    except CheckpointsOff:
        return m.RollbackList(enabled=False)
    return m.RollbackList(enabled=True, checkpoints=tuple(
        m.RollbackCheckpoint(hash=row.hash, timestamp=row.timestamp, message=row.reason) for row in rows))


def rollback_diff(call: Call[Services], params: m.RollbackDiffRequest) -> m.RollbackDiff:
    """`main`'s `rollback.diff`: the stat and the diff (cut at 4000 characters) since a checkpoint."""
    _stored(call, params.session)
    try:
        found = call.services.engine.use(params.session, lambda session: session.checkpoint_diff(params.hash))
    except CheckpointsOff:
        raise Fail("invalid_params", "Checkpoints are not enabled for this conversation.") from None
    except CheckpointError as error:
        raise Fail("invalid_params", str(error)) from None
    return m.RollbackDiff(stat=found.stat, diff=found.diff[:4000])


def follow(call: Call[Services], params: m.FollowProcess) -> OutputChunk:
    chunk = call.services.engine.follow_process(params.session, params.process, params.after)
    if chunk is None:
        raise Fail("not_found", f"no process {params.process} running here in {params.session}", path="$.process")
    return chunk
