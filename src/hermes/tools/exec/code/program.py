"""A code-mode program's tool calls, on the host: every call through the same `run_tool` a direct call takes, in
the scheduler's order, each answered with a typed envelope the program's `hermes_tools` turns into a value or a
`ToolError`, and the whole run published as a `Program` value.

The reply a program gets for a call is JSON: `{"ok": true, "result": <text>}`, or `{"ok": false, "status": ...,
"error": <message>, "result": <text>}`. A call fails when the registry says so (`ToolOutcome.status` is not OK) or
when its result is the registry's error envelope (a JSON object with a non-empty `error`: main 3e1bfb2935's rule).

The run has its own `Cancel`, set when the turn stops or the program times out; every call runs with it, so a
stop reaches the calls in flight at once. `end()` refuses what is queued, waits for what runs, and publishes the
program's end; every call the program issued then has exactly one end.

A call's question to the person (an approval) goes through the conversation's asker as for a direct call. The time
it stays open is not counted against the program's timeout (`waited`), and once the run has stopped no call opens
one: it is refused as cancelled and never runs.
"""

import json
import logging
import threading
import time
import uuid
from collections.abc import Callable, Generator
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import replace
from types import MappingProxyType
from typing import Literal

from hermes.core.ids import InvalidId, session_id, tool_call_id
from hermes.core.program import (
    Program,
    ProgramCall,
    ProgramCallEnd,
    ProgramCallFailed,
    ProgramCallInterrupted,
    ProgramCallRefused,
    ProgramCallRunning,
    ProgramCallSucceeded,
    ProgramFailed,
    ProgramInterrupted,
    ProgramRunning,
    ProgramState,
    ProgramSucceeded,
)
from hermes.core.units import epoch_seconds
from hermes.model import Cancel, ToolCall
from hermes.model.cancel import Stop, StopIssuer
from hermes.tools import registry
from hermes.tools.exec.code.schedule import Request, Scheduler, Stopped
from hermes.tools.exec.code.signatures import EXCLUDED
from hermes.tools.questions.types import Asker, NoReply, Outcome, Question, Reply
from hermes.tools.registry.dispatch import run
from hermes.tools.registry.surface import ToolSurface
from hermes.tools.registry.types import Status, ToolContext, ToolOutcome

logger = logging.getLogger(__name__)

WIDTH = 8                              # calls at once: the agent loop's cap for a parallel round
# Terminal options that need a session the program does not have.
_FOREGROUND_ONLY = ("background", "pty", "notify", "notify_on_complete", "watch_patterns", "heartbeat",
                    "persist_on_release")

type Ending = Literal["success", "error", "timeout", "interrupted"]


def program_tools(surface: ToolSurface) -> frozenset[str]:
    """What a program may call: every tool the conversation offers (listed or deferred) but the excluded ones."""
    return frozenset(surface.names | surface.deferred) - EXCLUDED


def default_surface() -> ToolSurface:
    """Every registered tool, for a host that passes no surface (a bare `ToolContext`)."""
    table = registry.load()
    specs = {name: spec for name, spec in sorted(table.items())}
    definitions = tuple({"type": "function", "function": {**spec.schema, "name": name}} for name, spec in specs.items())
    return ToolSurface(tools=definitions, reachable=definitions, specs=MappingProxyType(specs),
                       registered=frozenset(table))


def _error_of(content: str) -> str:
    if not content.startswith("{") or '"error"' not in content:
        return ""
    try:
        body = json.loads(content)
    except ValueError:
        return ""
    error = body.get("error") if isinstance(body, dict) else None
    return str(error)[:2000] if error else ""


def _reply(ok: bool, result: str = "", status: str = "", error: str = "") -> str:
    body: dict[str, object] = {"ok": ok, "result": result}
    if not ok:
        body.update(status=status, error=error)
    return json.dumps(body, ensure_ascii=False)


_TIMED_OUT = Stop.by(StopIssuer.TIMED_OUT, "timeout")

class ProgramRun:
    """One program's calls. Use as a context manager around the program; call `end()` when it settles."""

    def __init__(self, ctx: ToolContext, surface: ToolSurface, limit: int) -> None:
        self.cancel = Cancel()
        self.surface = surface
        self.tools = program_tools(surface)
        self.limit = limit
        self.made = 0
        self.errors: list[dict[str, str]] = []
        self._turn = ctx.cancel
        self._ctx = replace(ctx, programmatic=True, pictures=False, cancel=self.cancel,
                            ask=None if ctx.ask is None else self._asker(ctx.ask))
        self._asking = threading.Lock()
        self._open = 0                     # questions the calls have open now
        self._held = 0.0                   # seconds with at least one open, before `_held_since`
        self._held_since = 0.0
        self._started = time.time()
        self._calls: dict[int, ProgramCall] = {}
        self._issued = 0                   # calls the program asked for, refused ones included: the next index
        self._labels: dict[int, int] = {}  # the scheduler's number for a call -> the program's
        self._lock = threading.Lock()
        self._state: ProgramState = ProgramRunning()
        self._scheduler: Scheduler[ToolOutcome] = Scheduler(self._run, width=WIDTH, started=self._began)
        self._identity = self._identify(ctx)

    @staticmethod
    def _identify(ctx: ToolContext) -> tuple[str, str] | None:
        try:
            return session_id(ctx.session_id), tool_call_id(ctx.call_id)
        except InvalidId:
            return None

    @contextmanager
    def attached(self) -> Generator[ProgramRun]:
        """The run, stopped with the turn; its worker threads joined when the block ends."""
        try:
            with self._turn.on_cancel(self._stop_with_turn):
                yield self
        finally:
            self._scheduler.close()

    def _stop_with_turn(self) -> None:
        self._halt(self._turn.stop or Stop())

    def _halt(self, stop: Stop) -> None:
        """Stop the run: refuse every call not yet started, then tell the running ones. In this order, a call the
        program issues once a running call has seen the stop (its next line) is refused, never run."""
        self._scheduler.stop()
        self.cancel.set(stop)

    # --- the program's side ----------------------------------------------------------------------------------

    def submit(self, tool: str, args: object, reply: Callable[[str], None]) -> None:
        """Answer one call through *reply*, from a worker thread once it has run (at once when refused). Called
        from one thread at a time (the kernel's reader), so calls are numbered in the order they arrive."""
        index, self._issued = self._issued, self._issued + 1
        if tool not in self.tools:
            available = ", ".join(sorted(self.tools))
            reply(_reply(False, status=Status.UNKNOWN_TOOL.value,
                         error=f"Tool '{tool}' is not available in execute_code. Available: {available}"))
            return
        if self.made >= self.limit:
            self._record(index, tool, args, ProgramCallRefused(reason="budget"))
            reply(_reply(False, status="budget", error=f"Tool call limit reached ({self.limit}). No more tool "
                                                       "calls allowed in this execution."))
            return
        self._labels[self.made] = index    # the scheduler numbers the calls it is given 0, 1, ...
        self.made += 1
        spec = self.surface.lookup(tool)
        future = self._scheduler.submit(tool, self._clean(tool, args), parallel=bool(spec and spec.parallel_safe))
        future.add_done_callback(lambda done: reply(self._answer(done)))

    def __call__(self, tool: str, args: object) -> str:
        """The same call, answered inline (the remote transports wait for each answer)."""
        answered = threading.Event()
        answers: list[str] = []

        def put(text: str) -> None:
            answers.append(text)
            answered.set()

        self.submit(tool, args, put)
        answered.wait()
        return answers[0]

    def end(self, ending: Ending, error: str = "") -> Program | None:
        """The program settled: stop what it started, wait for running calls, publish its end. A program that failed
        once its turn was stopped ended because of the Stop (its next call was refused, or it raised): interrupted,
        whichever of the two the kernel saw first."""
        if ending == "error" and self._turn.is_set:
            ending = "interrupted"
        if ending == "timeout":
            self._halt(_TIMED_OUT)
        elif ending == "interrupted":
            self._halt(Stop())
        self._scheduler.stop()
        self._scheduler.join()
        duration = round(time.time() - self._started, 3)
        match ending:
            case "success":
                self._state = ProgramSucceeded(duration_s=duration)
            case "interrupted":
                self._state = ProgramInterrupted(duration_s=duration)
            case _:
                self._state = ProgramFailed(error=error or ending, duration_s=duration)
        return self._publish()

    def waited(self) -> float:
        """Seconds the calls have spent waiting on the person (any question open): not program time."""
        with self._asking:
            return self._held + (time.monotonic() - self._held_since if self._open else 0.0)

    def expired(self) -> None:
        self._halt(_TIMED_OUT)

    # --- the host's side -------------------------------------------------------------------------------------

    def _asker(self, ask: Asker) -> Asker:
        def asked(question: Question) -> Reply:
            if self.cancel.is_set:
                return NoReply(Outcome.CANCELLED, f"the program ended ({self.cancel.reason or 'stopped'}) "
                                                  "before this call was put to the user")
            with self._asking:
                if not self._open:
                    self._held_since = time.monotonic()
                self._open += 1
            try:
                return ask(question)
            finally:
                with self._asking:
                    self._open -= 1
                    if not self._open:
                        self._held += time.monotonic() - self._held_since
        return asked

    @staticmethod
    def _clean(tool: str, args: object) -> dict[str, object]:
        if not isinstance(args, dict):
            return {}
        return {k: v for k, v in args.items() if v is not None and not (tool == "terminal" and k in _FOREGROUND_ONLY)}

    def _began(self, request: Request) -> None:
        self._record(self._labels[request.index], request.tool, request.args,
                     ProgramCallRunning(since=epoch_seconds(time.time())))
        self._ctx.progress(f"{self.made} call{'s' if self.made != 1 else ''} · {request.tool}")

    def _run(self, request: Request) -> ToolOutcome:
        call = ToolCall(f"code_{uuid.uuid4().hex[:12]}", request.tool, json.dumps(request.args, ensure_ascii=False))
        started = time.monotonic()
        try:
            outcome = run(call, self.surface, self._ctx).outcome
        except Exception as exc:  # a call that cannot run answers the program; the program goes on
            logger.error("Tool call failed in a program: %s", exc, exc_info=True)
            outcome = ToolOutcome(json.dumps({"error": str(exc)}), Status.ERROR)
        self._settle(request, outcome, round(time.monotonic() - started, 3))
        return outcome

    def _settle(self, request: Request, outcome: ToolOutcome, duration: float) -> None:
        error = _error_of(outcome.content)
        end: ProgramCallEnd
        if self.cancel.is_set:
            end = ProgramCallInterrupted(duration_s=duration)
        elif outcome.status is not Status.OK or error:
            status = outcome.status.value if outcome.status is not Status.OK else Status.ERROR.value
            end = ProgramCallFailed(status=status, message=error or outcome.content[:300], duration_s=duration)
            if len(self.errors) < 5:
                self.errors.append({"tool": request.tool, "error": (error or outcome.content)[:300]})
        else:
            end = ProgramCallSucceeded(duration_s=duration)
        self._record(self._labels[request.index], request.tool, request.args, end)

    def _answer(self, done: Future[ToolOutcome | Stopped]) -> str:
        result = done.result()
        if isinstance(result, Stopped):
            self._record(self._labels[result.request.index], result.request.tool, result.request.args,
                         ProgramCallRefused(reason="stopped"))
            return _reply(False, status="stopped", error="The program was stopped before this call could run.")
        error = _error_of(result.content)
        if result.status is Status.OK and not error:
            return _reply(True, result.content)
        status = result.status.value if result.status is not Status.OK else Status.ERROR.value
        return _reply(False, result.content, status, error or result.content[:2000])

    def _record(self, index: int, tool: str, args: object, state: ProgramCallRunning | ProgramCallEnd) -> None:
        arguments = json.dumps(args if isinstance(args, dict) else {}, ensure_ascii=False)
        with self._lock:
            self._calls[index] = ProgramCall(index=index, tool=tool, arguments=arguments, state=state)
            self._publish_locked()

    def _publish(self) -> Program | None:
        with self._lock:
            return self._publish_locked()

    def _publish_locked(self) -> Program | None:
        """The value now, told to the watcher (under the lock, so watchers see values in order)."""
        if self._identity is None:
            return None
        session, call = self._identity
        value = Program(call=tool_call_id(call), session=session_id(session), started_at=epoch_seconds(self._started),
                        calls=tuple(self._calls[i] for i in sorted(self._calls)), state=self._state)
        if (observe := self._ctx.state.observe_program) is not None:
            observe(value)
        return value
