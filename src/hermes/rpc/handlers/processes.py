"""Background work of a session, as values: its processes (`hermes.core.background.Process`: list, stop) and
its delegations (`hermes.core.delegation.Delegation`, including live stop and steer).

Only the server running a process can stop it. Completed commands also appear from the profile's
retained receipts. Only live changes reach the session stream as `process.changed`.
"""

from typing import TYPE_CHECKING

from hermes.core.background import OutputChunk, Process
from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROCESSES_LIST)(processes)
    handlers.add(m.PROCESSES_STOP)(stop)
    handlers.add(m.PROCESSES_FOLLOW)(follow)
    handlers.add(m.DELEGATIONS_LIST)(delegations)
    handlers.add(m.DELEGATIONS_CONTROL)(control_child)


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


def follow(call: Call[Services], params: m.FollowProcess) -> OutputChunk:
    chunk = call.services.engine.follow_process(params.session, params.process, params.after)
    if chunk is None:
        raise Fail("not_found", f"no process {params.process} running here in {params.session}", path="$.process")
    return chunk
