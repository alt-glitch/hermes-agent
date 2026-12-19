"""`Delegations`: one conversation's delegate_task calls, its live children and its background units.

A call is a small state machine per unit: `RUNNING` from dispatch to `RECORDED` (the ledger row
holds the unit's result, exactly once) to `DELIVERED` (a host claimed it between turns, exactly
once: the ledger's compare-and-set). A one-shot session, a child (depth >= 1) and a host that takes
no later results join instead: the call returns the children's entries itself.
"""

import json
import os
import secrets
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from hermes.agent.delegation import control, entries, frames
from hermes.agent.delegation.backends import DEFAULT, TaskRoute, route_tasks
from hermes.agent.delegation.child import Child, Family, knob, new_subagent_id, open_child, system_block
from hermes.agent.delegation.live import LiveLogs, TaskLog
from hermes.agent.delegation.routing import Unroutable, child_route, section
from hermes.agent.delegation.tasks import Refused, Task, parse
from hermes.agent.delegation.texts import text
from hermes.agent.delegation.tree import Tree, queued, relay
from hermes.agent.delegation.watch import Clock, Monotonic, window_of
from hermes.agent.images import Mode, decide
from hermes.agent.notices import Notice
from hermes.agent.questions import CallAsker, Channel, Relay, RelayedAsker
from hermes.core import metrics as m
from hermes.core.delegation import ChildAction, ChildQueued, ChildRunning, StopBy
from hermes.core.json import JsonObject
from hermes.core.proc import ProcessId
from hermes.core.scalars import parse_bool
from hermes.model import Cancel
from hermes.model.cancel import Stop, StopIssuer
from hermes.store import Database
from hermes.store.delegations import DelegationLedger
from hermes.tools import ToolContext
from hermes.tools.questions.types import Asker
from hermes.tools.registry.types import ConversationState

if TYPE_CHECKING:
    from hermes.agent.plugin_hooks import Fired

_POLL = 0.2
_CLOSE_WAIT = 60.0
_TTL_HOURS = 48.0


@dataclass(frozen=True, slots=True)
class Unit:
    """What re-enters the conversation as one message: a whole call, or (`independent_completions`)
    one `group` of it or one ungrouped task. Every unit of a call shares its live directory, its
    call-wide goals (a result's `task_index` indexes them) and one capacity slot (the call's id)."""

    id: str
    tasks: tuple[Task, ...]
    children: list[Child]
    logs: LiveLogs
    tree: Tree
    goals: tuple[str, ...] = ()
    group: str | None = None
    context: str | None = None         # the call's top-level `context` (a legacy single-goal call)
    cancel: Cancel = field(default_factory=Cancel)
    refused: tuple[dict[str, Any], ...] = ()   # tasks the backend refused: reported with the unit's results


def partition(tasks: Sequence[Task], independent: bool) -> list[tuple[str | None, list[Task]]]:
    """The call's completion units: one per distinct `group` (first-appearance order) and one per
    ungrouped task when *independent*, else the whole call as one."""
    if not independent:
        return [(None, list(tasks))]
    members: dict[tuple[str, object], list[Task]] = {}
    for task in tasks:
        key = ("g", task.group) if task.group is not None else ("i", task.index)
        members.setdefault(key, []).append(task)
    return [(str(key[1]) if key[0] == "g" else None, ts) for key, ts in members.items()]


def error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


class Delegations:
    def __init__(self, family: Family, db: Database, notify: Callable[[str], None]) -> None:
        self.family = family
        self.ledger = DelegationLedger(db)
        self.notify = notify
        self.lock = threading.Lock()
        self.live: dict[str, tuple[Tree, Child]] = {}
        self.units: dict[threading.Thread, Unit] = {}
        self._control = threading.Lock()
        self._accepted: dict[str, tuple[str, str, str]] = {}
        self._spent = 0
        self._owner = ProcessId.current()
        self.clock: Clock = Monotonic()    # what a child's quiet window is measured on
        # Each call's children still to report, and the statuses of those that did: one
        # `hermes.delegation.run.count` when the last unit of a call is combined (under the lock).
        self._calls: dict[str, tuple[int, list[str]]] = {}
        self.closing = False               # the conversation is closing: what stops a child now is the close

    # --- the tool call ------------------------------------------------------------------------

    def handle(self, args: Mapping[str, Any], ctx: ToolContext) -> str:
        action = str(args.get("action") or "").strip().lower()
        if action in control.ACTIONS:
            return control.handle(self, action, args)
        if action == "continue":
            return control.resume(self, args, ctx)
        if action and action != "spawn":
            return error(text("errors", "unknown_action").format(action=args.get("action")))
        family = self.family
        depth, cap = family.depth, knob(family.config, "max_spawn_depth", 1)
        if depth >= cap:
            return error(text("errors", "depth").format(depth=depth, max=cap))
        try:
            tasks = parse(args, knob(family.config, "max_concurrent_children", 10))
        except Refused as refusal:
            return error(str(refusal))
        routes, refusal = route_tasks(family, family.backend(), tasks, family.plugins)
        if refusal is not None:
            return error(refusal)
        runnable = [(task, route) for task, route in zip(tasks, routes, strict=True) if not route.error]
        if not runnable:  # fail closed per task; the call is an error only when no task can run
            return error(" ".join(dict.fromkeys(route.error for route in routes)))
        if refusal := self._charge(len(runnable)):
            return error(refusal)
        context = args.get("context")
        return self.spawn([task for task, _ in runnable], ctx.cancel,
                          context=str(context) if isinstance(context, str) and context else None,
                          routes={task.index: route for task, route in runnable}, state=ctx.state,
                          refused=[route.refused_entry(task.index) for task, route in zip(tasks, routes, strict=True)
                                   if route.error], every=tasks, call=ctx.call_id, asker=ctx.ask)

    def start(self, goal: str, context: str, state: ConversationState | None = None,
              pin: Mapping[str, str] | None = None) -> JsonObject:
        """One child started from outside a turn (`/review`): routed as a `delegate_task` call is, or on *pin*
        (provider/model/base_url/api_key, as `delegation.*` names them) for the default backend; dispatched in the
        background where this conversation takes background results (waited for otherwise, `main`'s synchronous
        fallback). The parsed result; `{"error": ...}` when it cannot run."""
        tasks = [Task(0, goal, context)]
        backend, family = self.family.backend(), self.family
        if pin is not None and backend == DEFAULT:
            try:
                routes = [TaskRoute(DEFAULT, child_route(pin, family.route, family.config.data, family.environ,
                                                         family.home, family.providers))]
            except Unroutable as refusal:
                return {"error": str(refusal)}
            refusal = None
        else:
            routes, refusal = route_tasks(family, backend, tasks, family.plugins)
        if refusal is not None or routes[0].error:
            return {"error": refusal or routes[0].error}
        started = json.loads(self.spawn(tasks, Cancel(), context=context, routes={0: routes[0]}, state=state))
        return started if isinstance(started, dict) else {"error": "the reviewer did not start"}

    def _charge(self, n: int) -> str | None:
        """A one-shot run's total children are capped (`delegation.oneshot_max_children`, 0 = no cap)."""
        if not self.family.options.oneshot:
            return None
        cap = knob(self.family.config, "oneshot_max_children", 2, floor=0)
        if cap <= 0:
            return None
        if self._spent + n > cap:
            return text("errors", "oneshot_budget").format(spent=self._spent, cap=cap)
        self._spent += n
        return None

    def background(self) -> bool:
        options = self.family.options
        return self.family.depth == 0 and not options.oneshot and options.detached_results

    def spawn(self, tasks: Sequence[Task], cancel: Cancel, *, context: str | None = None,
              routes: Mapping[int, TaskRoute] | None = None, rebuild: Callable[[Task, TaskLog], Child] | None = None,
              state: ConversationState | None = None, refused: Sequence[dict[str, Any]] = (),
              every: Sequence[Task] | None = None, call: str = "", asker: Asker | None = None) -> str:
        """Build every child on this thread, in task order, then join them or dispatch them. *routes*: each
        task's route by index (absent: the parent's); *refused*: the entries of the call's tasks its backend
        refused (*every* holds the call's whole task list, refused ones included); *call* is the
        `delegate_task` call's id, kept on the tree; *asker* is that call's: a child the call waits for asks the
        parent's person through it. A dispatched child outlives the call and asks nobody (its gate fails closed)."""
        started = time.monotonic()
        delegation_id = f"deleg_{secrets.token_hex(4)}"
        whole = tuple(every) if every is not None else tuple(tasks)
        logs = LiveLogs(self.cache(), delegation_id, whole, self.family.route.model)
        for entry in refused:
            if (log := logs.logs[entry["task_index"]]) is not None:
                log.finalize(entry)
        overlay = system_block(self.family)
        children = []
        for task in tasks:
            log = logs.logs[task.index]
            if rebuild is not None:
                children.append(rebuild(task, log))
                continue
            subagent_id = new_subagent_id(task.index)
            route = (routes or {}).get(task.index)
            session = open_child(self.family, subagent_id, overlay, route.child if route else None,
                                 route.profile if route else None)
            children.append(Child(task, subagent_id, session, log, self.family.home,
                                  report=route.report() if route else None, request=route.request if route else {},
                                  effort=route.effort(self.family.options.reasoning) if route else None))
        window = window_of(section(self.family.config).get("child_timeout_seconds"))
        for child in children:
            child.window, child.clock = window, self.clock
            if state is not None:
                relay(child.session.tool_state, state)
            child.native_images = bool(child.task.images) and self._sees_pictures(child)
        goals = tuple(t.goal for t in whole)
        background = self.background()
        with self.lock:  # every unit of one call holds the call's one slot
            at_capacity = (len({u.tree.value.id for u in self.units.values()})
                           >= knob(self.family.config, "max_concurrent_children", 10))
        dispatch = background and not at_capacity
        for child in children:
            child.session.ask_through(self._channel(asker, dispatch))
        tree = Tree(delegation_id, self.family.parent_id, "background" if dispatch else "sync",
                    [queued(c.task.index, c.task.goal, c.subagent_id, c.session.id, c.session.route.model)
                     for c in children], state, call)
        unit = Unit(delegation_id, tuple(tasks), children, logs, tree, goals, context=context, refused=tuple(refused))
        with self.lock:
            self._calls[delegation_id] = (len(children) + len(refused), [])
        if dispatch:
            return json.dumps(self._dispatch(unit), ensure_ascii=False)
        if background:
            combined = self._run(unit, cancel, started)
            combined["note"] = text("notes", "at_capacity")
            return json.dumps(combined, ensure_ascii=False)
        combined = self._run(unit, cancel, started)
        if self.family.depth == 0:
            combined["note"] = text("notes", "no_async")
        return json.dumps(combined, ensure_ascii=False)

    def _channel(self, asker: Asker | None, dispatch: bool) -> Channel | None:
        """How a child reaches the person: a waiting child asks through the parent's turn it works for (the asker
        of this call: the turn's own, or the relay it runs on); a background child through whichever parent turn
        runs when it asks (`Relay`, `main`'s notify lease); None when the parent has nobody to ask."""
        if not dispatch:
            return asker.asking if isinstance(asker, CallAsker) else \
                asker.relay if isinstance(asker, RelayedAsker) else None
        showing = self.family.showing()
        return None if showing is None else Relay(self.family.showing, Cancel(), showing.asking.waits)

    def _sees_pictures(self, child: Child) -> bool:
        """`agent.image_input_mode`, else whether the child's route takes pictures (the parent's rule)."""
        config = self.family.config
        model = config.get("model")
        requested = str(section(config).get("provider") or (model.get("provider") if isinstance(model, dict) else "")
                        or "")
        return decide(config.data, child.session.route, requested) is Mode.NATIVE

    def cache(self) -> Any:
        return self.family.home.path / "cache" / "delegation"

    # --- running children ---------------------------------------------------------------------

    def control(self, delegation: str, subagent: str, action: ChildAction, request: str) -> bool:
        """A person's stop or steer through a surface (`delegations.control`). A reply can be lost even after a child
        exits. Remember its receipt in the parent, without retaining steering text or holding the registry lock over
        cancellation."""
        target = (delegation, subagent, action.kind)
        with self._control:
            if request in self._accepted:
                return self._accepted[request] == target
            child = self.active_child(subagent, delegation)
            done = child.apply(action, by="user") if child is not None \
                else self._below(delegation, subagent, action, request)
            if done:
                self._accepted[request] = target
            return done

    def _below(self, delegation: str, subagent: str, action: ChildAction, request: str) -> bool:
        """A grandchild (or deeper): the running child whose own delegation holds it acts on it. The watched
        conversation's stream shows every level, so a person can address any of them from it."""
        with self.lock:
            running = [child for _, child in self.live.values() if child.running]
        return any(child.session.control_child(delegation, subagent, action, request) for child in running)

    def active_child(self, subagent: str, delegation: str | None = None) -> Child | None:
        """A continued child reuses its subagent id. A previous run cannot control it."""
        with self.lock:
            found = self.live.get(subagent)
            if found is None:
                return None
            tree, child = found
            value = tree.value
            if delegation is not None and value.id != delegation:
                return None
            if any(c.subagent == subagent and isinstance(c.state, ChildQueued | ChildRunning) for c in value.children):
                return child
            return None

    def _run(self, unit: Unit, cancel: Cancel, started: float, *,
             finished: Callable[[list[dict[str, Any]]], None] | None = None) -> dict[str, Any]:
        """Run the unit's children (one inline, several on a pool of `max_concurrent_children`) and
        assemble the combined result. *cancel* set stops every child; one still running then gets
        the parent-interrupted entry."""
        children = unit.children
        with self.lock:
            self.live.update((c.subagent_id, (unit.tree, c)) for c in children)

        def stop_all() -> None:
            by: StopBy = "session_close" if self.closing else "parent"
            for child in children:
                child.stop(by, "Parent agent interrupted")

        # A child stays live until its continuation is recorded (`_combine` -> `_remember`): a `continue` that
        # arrives in between is told it is still running, so this run's record never lands over a newer run's.
        try:
            with cancel.on_cancel(stop_all):
                results = self._collect(children, cancel, finished, unit.tree)
            return self._combine(unit, results, started)
        finally:
            with self.lock:
                for child in children:
                    if (found := self.live.get(child.subagent_id)) is not None and found[1] is child:
                        del self.live[child.subagent_id]

    def _collect(self, children: list[Child], cancel: Cancel,
                 finished: Callable[[list[dict[str, Any]]], None] | None,
                 tree: Tree) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        if len(children) == 1:
            results.append(_entry_of(children[0], self.family.hooks, tree))
            return results
        pool = ThreadPoolExecutor(max_workers=knob(self.family.config, "max_concurrent_children", 10),
                                  thread_name_prefix="subagent")
        futures: dict[Future[dict[str, Any]], Child] = {pool.submit(_entry_of, c, self.family.hooks, tree): c
                                                        for c in children}
        pending = set(futures)
        while pending and not cancel.is_set:
            done, pending = wait(pending, timeout=_POLL, return_when=FIRST_COMPLETED)
            results += [f.result() for f in done]
            if done and finished is not None:
                finished(results)
        for future in pending:
            child = futures[future]
            if future.cancel():  # never started: its session was opened, so close it
                child.session.close()
            results.append(future.result() if future.done() and not future.cancelled() else entries.fabricated(
                child.task.index, "interrupted", text("errors", "parent_interrupted")))
            tree.finished(child.task.index, results[-1], child.stopped_by)
        pool.shutdown(wait=not pending)
        return results

    def _combine(self, unit: Unit, results: list[dict[str, Any]], started: float) -> dict[str, Any]:
        by_index = {c.task.index: c for c in unit.children}
        for entry in results:
            if (child := by_index.get(entry["task_index"])) is not None:
                if child.report is not None and "route" not in entry:
                    entry["route"] = child.ran_on()
                entry["subagent_id"] = child.subagent_id
        results.extend(dict(entry) for entry in unit.refused)
        results.sort(key=lambda r: r["task_index"])
        cap = knob(self.family.config, "max_summary_chars", entries.DEFAULT_MAX_SUMMARY_CHARS, floor=0)
        entries.apply_summary_budget(results, cap, self.cache())
        if (memory := self.family.memory) is not None:  # each child's result, as the parent will read it
            for entry in results:
                index, child = entry["task_index"], by_index.get(entry["task_index"])
                memory.delegated(unit.goals[index] if 0 <= index < len(unit.goals) else "",
                                 str(entry.get("summary") or ""), child.session.id if child is not None else None)
        refused = {entry["task_index"] for entry in unit.refused}
        for entry in results:
            index = entry["task_index"]
            if index in refused:
                continue
            if (log := unit.logs.logs[index] if index < len(unit.logs.logs) else None) is not None:
                log.finalize(entry)
            if path := unit.logs.path(index):
                entry["live_transcript"] = path
        unit.logs.settle(results)
        for entry in results:
            if (child := by_index.get(entry["task_index"])) is not None:
                self._remember(child, unit, entry)
        self._counted(unit, results)
        combined: dict[str, Any] = {"results": results, "total_duration_seconds": round(time.monotonic() - started, 2),
                                    "delegation_id": unit.tree.value.id}
        if paths := [p for c in unit.children if (p := unit.logs.path(c.task.index))]:
            combined["live_transcripts"] = paths
        if unit.group is not None:
            combined["group"] = unit.group
        return combined

    def _counted(self, unit: Unit, results: list[dict[str, Any]]) -> None:
        """Fold one combined unit into its call; the call's last unit counts it (`main`'s
        `finish_delegation_unit`)."""
        call = unit.tree.value.id
        with self.lock:
            if (pending := self._calls.get(call)) is None:
                return
            expected, statuses = pending
            statuses.extend(str(r.get("status") or "") for r in results)
            if len(statuses) < expected:
                return
            del self._calls[call]
        self.family.options.metrics.record(m.DelegationRun.of(
            tuple(statuses), self.family.depth + 1, unit.tree.value.mode == "background", expected))

    def _remember(self, child: Child, unit: Unit, entry: Mapping[str, Any]) -> None:
        """The child's `resumable_subagents` row (what `continue` rebuilds it from)."""
        status, mode = entry.get("status"), entry.get("resume_mode")
        state = ("completed" if status == "completed" and entry.get("exit_reason") == "completed"
                 else "stopped" if status == "interrupted" else "resumable")
        route = self.family.route
        record = {"goal": child.task.goal, "context": child.task.context, "model": child.session.route.model,
                  "endpoint": [route.provider, route.endpoint.url], "session_id": child.session.id,
                  "subagent_id": child.subagent_id, "delegation_id": unit.tree.value.id, "unit_id": unit.id,
                  "owners": [self.family.parent_id],
                  "cwd": str(self.family.cwd), "outcome": status, "resume_mode": mode, "run_origin": "spawn",
                  "failure_reason": entry.get("failure_reason"), "stopped_at": time.time(),
                  # what a continue re-routes with (`main`'s TaskRoute.request): the session's backend and the
                  # task's own fields for it
                  "backend": self.family.backend(), "request": dict(child.request)}
        ttl = float((self.family.config.get("delegation") or {}).get("resumable_ttl_hours") or _TTL_HOURS)
        self.ledger.record_subagent(child.subagent_id, state, record, tree=unit.tree.value,
                                    index=child.task.index, owner=self._owner, ttl=ttl * 3600)

    # --- background units ---------------------------------------------------------------------

    def _dispatch(self, call: Unit) -> dict[str, Any]:
        """Start the call's units (`partition`); one unit keeps the call's id, several are `<id>-1`, `-2`..."""
        groups = partition(call.tasks, parse_bool(section(self.family.config).get("independent_completions"), False))
        by_index = {c.task.index: c for c in call.children}
        units = [replace(call, id=call.id if len(groups) == 1 else f"{call.id}-{k + 1}", tasks=tuple(ts),
                         children=[by_index[t.index] for t in ts], group=group, cancel=Cancel(),
                         refused=call.refused if k == 0 else ())
                 for k, (group, ts) in enumerate(groups)]
        for unit in units:
            self._start(unit)
        n = len(call.children)
        payload: dict[str, Any] = {
            "status": "dispatched", "mode": "background", "count": n, "delegation_id": call.id,
            "goals": list(call.goals),
            "note": text("notes", "one") if n == 1 else text("notes", "many").format(n=n, k=len(units))}
        if len(units) > 1:
            payload["units"] = [{"delegation_id": u.id, "group": u.group, "task_indexes": [t.index for t in u.tasks]}
                                for u in units]
        payload["subagent_ids"] = [c.subagent_id for c in call.children]
        payload["control_hint"] = text("notes", "control_hint")
        if paths := [p for c in call.children if (p := call.logs.path(c.task.index))]:
            payload["live_transcripts"] = paths
            payload["live_transcripts_hint"] = text("notes", "live_transcripts_hint")
        return payload

    def _start(self, unit: Unit) -> None:
        own = [t.goal for t in unit.tasks]
        subset = len(unit.tasks) < len(unit.goals)
        self.ledger.dispatch(unit.id, self.family.parent_id, {
            "goal": own[0] if len(own) == 1 else f"{len(own)} parallel subagents: " + "; ".join(g[:40] for g in own),
            "goals": list(unit.goals), "context": unit.context, "toolsets": None, "role": "leaf",
            "model": self.family.route.model, "is_batch": True,
            **({"task_indexes": [t.index for t in unit.tasks]} if subset else {}),
            # Keep a read-only link even if this owner dies between the child
            # closing its session and _remember publishing the continuation.
            "_owner": self._owner.to_json(),
            "_children": {c.session.id: {"subagent": c.subagent_id, "index": c.task.index} for c in unit.children},
            "task_transcripts": {str(c.task.index): unit.logs.path(c.task.index) for c in unit.children},
            "owner_cwd": str(self.family.cwd)}, parent_session_id=self.family.parent_id,
            owner=self._owner)
        worker = threading.Thread(target=self._run_unit, args=(unit,), name=f"delegation-{unit.id}", daemon=True)
        # _run takes this same lock before starting children. Close can join
        # only a started worker, and the worker cannot retire before registration.
        with self.lock:
            worker.start()
            self.units[worker] = unit
            self.live.update((c.subagent_id, (unit.tree, c)) for c in unit.children)

    def _run_unit(self, unit: Unit) -> None:
        started = time.monotonic()
        try:
            combined = self._run(unit, unit.cancel, started, finished=lambda done: self.ledger.record_partial(
                unit.id, {"results": done, "partial": True}))
            failed = any(r.get("status") != "completed" for r in combined["results"])
            event = {**combined, "status": "error" if failed else "completed", "is_batch": True, "error": None,
                     "goals": list(unit.goals), "role": "leaf", "model": self.family.route.model,
                     "dispatched_at": unit.tree.value.started_at, "completed_at": time.time()}
            recorded = self.ledger.complete(unit.id, event, "error" if failed else "completed")
        finally:
            with self.lock:
                self.units.pop(threading.current_thread())
        if recorded:
            self.notify(unit.id)

    # --- between turns ------------------------------------------------------------------------

    def notices(self) -> list[Notice]:
        """Every recorded result of this conversation not yet delivered, oldest first; claims nothing
        (`Session.deliver` holds, stores and settles each one: exactly once). Results past replay are dropped
        first (`DelegationLedger.drop_unreplayable`)."""
        self.ledger.drop_unreplayable(self.family.parent_id)
        return [frames.notice(c.delegation_id, c.result, c.completed_at)
                for c in self.ledger.offer(self.family.parent_id)]

    def recover(self) -> list[str]:
        """Units whose owner process died before recording a result: recorded as `unknown`, with
        what their finished children left. Returns their ids."""
        recovered = []
        for row in self.ledger.running():
            if row.owner_pid is None or _alive(row.owner_pid, row.owner_started_at):
                continue
            if self.ledger.complete(row.delegation_id, frames.unknown(row), "unknown"):
                recovered.append(row.delegation_id)
        return recovered

    def closing_now(self) -> None:
        """The conversation is closing: a child stopped from now on was stopped by the close (`session_close`)."""
        self.closing = True

    def close(self) -> None:
        """Stop every background unit; each still records its (interrupted) result before this returns."""
        self.closing_now()
        with self.lock:
            workers = self.units.copy()
        for unit in workers.values():
            unit.cancel.set(Stop.by(StopIssuer.SESSION_CLOSED, "the parent session was closed"))
        for worker in workers:
            worker.join(_CLOSE_WAIT)


def _entry_of(child: Child, hooks: Fired | None, tree: Tree) -> dict[str, Any]:
    if hooks is not None:
        hooks.subagent_started(child.subagent_id, child.task.goal)
    tree.started(child.task.index)
    try:
        entry = child.run(tree.observe(child.task.index))
    except Exception as failure:  # a child that raised still answers its task
        entry = entries.fabricated(child.task.index, "error", str(failure))
    tree.finished(child.task.index, entry, child.stopped_by)
    if hooks is not None:
        status = entry.get("status")
        hooks.subagent_ended(child.subagent_id, status if status in ("completed", "interrupted") else "failed",
                             entry.get("summary") or "")
    return entry


def _alive(pid: int, started: int | None) -> bool:
    if pid == os.getpid():
        return True
    live = ProcessId.read(pid)
    if live is None:
        return False
    return started is None or live.start_ticks is None or abs(live.start_ticks - started) <= 2

