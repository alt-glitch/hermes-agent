"""Live control of a conversation's children (`delegate_task` actions `list`, `steer`, `stop`) and
`continue`, which gives a finished child a follow-up turn in its own conversation."""

import json
import time
from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from hermes.agent.delegation.backends import DEFAULT, route_tasks
from hermes.agent.delegation.child import Child, knob, open_options, system_block
from hermes.agent.delegation.live import TaskLog
from hermes.agent.delegation.tasks import Task
from hermes.agent.delegation.texts import text
from hermes.core.delegation import SteerChild, StopChild
from hermes.tools import ToolContext

if TYPE_CHECKING:
    from hermes.agent.delegation.calls import Delegations

ACTIONS = frozenset({"list", "steer", "stop"})
_FINISHED = frozenset({"completed", "resumable", "stopped"})


def _error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def handle(owner: Delegations, action: str, args: Mapping[str, Any]) -> str:
    if action == "list":
        return json.dumps(_listing(owner), ensure_ascii=False)
    sid = str(args.get("subagent_id") or "").strip()
    if not sid:
        return _error(text("control", "needs_id").format(action=action))
    child = owner.active_child(sid)
    if child is None:
        return _error(text("control", "not_found").format(sid=sid))
    if action == "stop":
        if child.apply(StopChild(), by="parent"):
            return _done(action, sid, "interrupt_requested", text("control", "stop_note"))
        return _error(text("control", "stop_failed").format(sid=sid))
    message = str(args.get("message") or "").strip()
    if not message:
        return _error(text("control", "steer_empty"))
    if child.apply(SteerChild(message=message), by="parent"):
        return _done(action, sid, "queued", text("control", "steer_note"))
    return _error(text("control", "steer_failed").format(sid=sid))


def _done(action: str, sid: str, status: str, note: str) -> str:
    return json.dumps({"action": action, "subagent_id": sid, "status": status, "note": note}, ensure_ascii=False)


def _listing(owner: Delegations) -> dict[str, Any]:
    with owner.lock:
        children = [child for _, child in owner.live.values()]
    now = time.time()
    rows = [{"subagent_id": c.subagent_id, "parent_id": None, "goal": c.task.goal, "model": c.session.route.model,
             "status": "running", "running_seconds": round(now - c.started_at, 1), "accepting_steer": c.running,
             "live_transcript": str(c.log.path) if c.log is not None and c.log.path is not None else None}
            for c in children]
    payload: dict[str, Any] = {"action": "list", "count": len(rows), "subagents": rows}
    if not rows:
        payload["note"] = text("control", "list_empty")
    return payload


def resume(owner: Delegations, args: Mapping[str, Any], ctx: ToolContext) -> str:
    """`continue`: the finished child's own conversation gets *message* as a bare user turn; it runs
    and returns like a spawn (a new delegation id, the same subagent id)."""
    sid, message = str(args.get("subagent_id") or "").strip(), str(args.get("message") or "").strip()
    if not sid or not message:
        return _error(text("control", "continue_args"))
    family = owner.family
    if family.options.oneshot:
        return _error(text("control", "continue_oneshot"))
    cap = knob(family.config, "max_spawn_depth", 1)
    if family.depth >= cap:
        return _error(text("control", "continue_depth").format(depth=family.depth, max=cap))
    with owner.lock:
        running = sid in owner.live
    if running:
        return _error(text("control", "continue_running").format(sid=sid))
    found = owner.ledger.subagent(sid)
    if found is None or found[0] not in _FINISHED or family.parent_id not in (found[1].get("owners") or ()):
        return _error(text("control", "continue_not_found").format(sid=sid))
    record = found[1]
    backend = str(record.get("backend") or DEFAULT)
    saved = record.get("request")
    request = saved if isinstance(saved, dict) else {}
    routes, refusal = route_tasks(family, backend, (Task(0, str(record.get("goal") or message), params=request),),
                                  family.plugins)
    if refusal is not None or routes[0].error:
        return _error(refusal or routes[0].error)
    route = routes[0]

    def rebuild(task: Task, log: TaskLog) -> Child:
        from hermes.agent.session import Session

        if route.profile is not None and route.profile.key != family.home.key:
            options = open_options(family, sid, system_block(family), as_profile=True)
            session = Session.resume(route.profile, record["session_id"], environ=family.launch_environ,
                                     cwd=family.cwd, options=options)
        else:
            options = open_options(family, sid, system_block(family), route.child)
            session = Session.resume(family.home, record["session_id"], environ=family.environ, cwd=family.cwd,
                                     options=options, packages=family.packages)
        return Child(replace(task, context=None), sid, session, log, family.home, brief=message,
                     report=route.report(), request=route.request)

    return owner.spawn((Task(0, message),), ctx.cancel, rebuild=rebuild, state=ctx.state, call=ctx.call_id,
                       asker=ctx.ask)
