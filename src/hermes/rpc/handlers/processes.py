"""Background work of a session, as values: its processes (`hermes.core.background.Process`: list, stop) and
its delegations (`hermes.core.delegation.Delegation`: list).

The registry lives in the server process that runs the conversation (`AgentEngine`); a session not open here has no
processes to show. What changes reaches the session's stream as `process.changed`, from the registry itself.
"""

from typing import TYPE_CHECKING

from hermes.core.background import Process
from hermes.rpc import methods as m
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROCESSES_LIST)(processes)
    handlers.add(m.PROCESSES_STOP)(stop)
    handlers.add(m.DELEGATIONS_LIST)(delegations)


def delegations(call: Call[Services], params: m.SessionRef) -> m.DelegationList:
    return m.DelegationList(delegations=call.services.engine.delegations(params.session))


def processes(call: Call[Services], params: m.SessionRef) -> m.ProcessList:
    return m.ProcessList(processes=call.services.engine.processes(params.session))


def stop(call: Call[Services], params: m.StopProcess) -> Process:
    stopped = call.services.engine.stop_process(params.session, params.process)
    if stopped is None:
        raise Fail("not_found", f"no process {params.process} in {params.session}", path="$.process")
    return stopped
