"""`/v1/runs`: a turn started over HTTP and followed by its id (`main`'s `api_server_runs.py`;
captures in `_refs/tmp/gateway/spec/captures/api/6*`).

`POST /v1/runs {"input"}` answers 202 `{"run_id": "run_<32 hex>", "status": "started", "replayed":
false}` at once and runs the turn in its own session (`session_id` = run id). `GET
/v1/runs/{id}/events` is a server-sent stream that opens with `: open`, replays every event from
the start (`id: <seq>` and `data: {"event", "run_id", "timestamp", ..., "seq"}`), follows the run
until it ends and closes with `: stream closed`. `GET /v1/runs/{id}` is the run's record and
`POST /v1/runs/{id}/stop` interrupts it (`run.cancelled`). An `Idempotency-Key` resent with the
same body answers the first run (`replayed: true`); with another body, 409.

A command that needs approval (`approvals.mode: manual`) shows on the run as `main`'s session authority
shows it: `approval.request` on its events, the run's status `waiting_for_approval` with the question in
`pending_controls`, answered by `POST /v1/runs/{id}/approval {"request_id", "execution_generation",
"choice"}` (exactly those keys); the answer is `approval.settled`. A `clarify` call (offered when the
api_server's toolsets name it) asks its questions one at a time, as `main`'s turn runner does: each is a
`clarify.request` and a `pending_controls` entry (the run stays `running`), answered by `POST
/v1/runs/{id}/clarify {"request_id", "execution_generation", "answer"}` (a blank answer skips it), then
`clarify.settled`. Tool calls are `tool.started` / `tool.completed` on the events.

Runs live in the process: a restart forgets them, as it forgets the turn they followed.
"""

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hermes.core import ids
from hermes.gateway import texts
from hermes.gateway.api.client_ids import agent_error
from hermes.gateway.bots.room_members import MemberTurn, run_key
from hermes.gateway.listener.server import Request, Response, Stream
from hermes.rpc import events as ev
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import ApprovalAnswer, ApprovalPrompt, ClarifyAnswer, ClarifyPrompt, PromptId, RequestId

if TYPE_CHECKING:
    from hermes.gateway.api.openai import Api, Turn


@dataclass(slots=True)
class Asking:
    """A clarify call's questions, shown one at a time under ids of their own (`main` registers one card per
    question); the call is answered once every question is."""

    prompt: ClarifyPrompt
    answers: dict[str, str | None] = field(default_factory=dict)
    shown: str = ""     # the control id of the question on show

    @property
    def next(self) -> int:
        return len(self.answers)


@dataclass(slots=True)
class Run:
    id: str
    request: str
    created: float
    status: str = "started"
    output: str = ""
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0,
                                                           "total_tokens": 0})
    events: list[dict[str, Any]] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    turn: Turn | None = None
    pending: dict[str, dict[str, Any]] = field(default_factory=dict)   # open questions, `main`'s control shape
    asking: Asking | None = None        # the clarify call in progress
    tool: str | None = None             # the latest tool call and when it started (`main`'s run progress)
    progress_at: float | None = None
    tools: dict[str, str] = field(default_factory=dict)   # call id -> tool name
    scope: str | None = None            # the room seat whose grant started it; None: the API key's
    error: str | None = None

    @property
    def session(self) -> ids.SessionId:
        """A run is its own conversation, named by its id (as `main` names it)."""
        return ids.stored_session_id(self.id)
    stopping: bool = False

    def emit(self, name: str, **data: Any) -> None:
        self.events.append({"event": name, "run_id": self.id, "timestamp": time.time(), **data,
                            "seq": len(self.events)})
        self.changed.set()

    @property
    def done(self) -> bool:
        return self.status != "started"


class Runs:
    def __init__(self, api: Api) -> None:
        self.api = api
        self.runs: dict[str, Run] = {}

    async def create(self, request: Request, body: dict[str, Any]) -> Response:
        from hermes.gateway.api.openai import _error, _input_text, _json

        text = _input_text(body.get("input"))
        if not text:
            return _json(400, _error("input is required", "invalid_request_error", None))
        key = request.headers.get("idempotency-key")
        if key:
            admitted = self.api.runtime.ledger.request(f"run:{key}", hashlib.sha256(request.body).hexdigest())
            if admitted is None:
                return _json(409, _error("Idempotency-Key was already used with a different request payload",
                                         "invalid_request_error", "idempotency_key_conflict"))
            new, stored = admitted
            if not new and stored is not None:
                first = self.runs.get(json.loads(stored)["run_id"])
                status = first.status if first is not None else "completed"
                return _json(202, {"run_id": json.loads(stored)["run_id"], "status": status, "replayed": True},
                             (("Idempotency-Replayed", "true"),))
        run = Run(id="run_" + uuid.uuid4().hex, request="", created=time.time())
        if key:
            self.api.runtime.ledger.settle_request(f"run:{key}", json.dumps({"run_id": run.id}))
        run.turn = await self.api.start(run.session, text)
        run.request = run.turn.request
        self.runs[run.id] = run
        asyncio.get_running_loop().create_task(self._follow(run), name=f"run-{run.id}")
        return _json(202, {"run_id": run.id, "status": "started", "replayed": False})

    def find(self, run_id: str, scope: str | None) -> Run | None:
        """The run, if the caller may see it: a room seat sees only the runs its grants started, the API key only the
        rest (main's run namespaces)."""
        run = self.runs.get(run_id)
        return run if run is not None and run.scope == scope else None

    async def create_member(self, turn: MemberTurn) -> Response:
        """`POST /v1/runs` under a grant: one attempt of a member turn, run in the seat's hidden conversation with the
        execution policy it was seated under (its toolsets and turn limit; the approval mode is the profile's own,
        which the policy digest pins). The attempt's key replays its first run; a key closed by `runs/close` or
        used with another dispatch is a 409."""
        from hermes.gateway.api.openai import _error, _json

        run = Run(id="run_" + uuid.uuid4().hex, request="", created=time.time(), scope=turn.scope)
        admitted = self.api.runtime.ledger.admit_request(run_key(turn.scope, turn.key), turn.fingerprint,
                                                         _admitted(run.id))
        if admitted is None:
            return _json(409, _error("Idempotency-Key was already used with a different request payload",
                                     "invalid_request_error", "idempotency_key_conflict"))
        new, stored = admitted
        if not new:
            first = self.find(json.loads(stored)["run_id"], turn.scope)
            return _json(202, {"run_id": json.loads(stored)["run_id"],
                               "status": first.status if first is not None else "completed", "replayed": True},
                         (("Idempotency-Replayed", "true"),))
        create = NewSession(source="bot_room", cwd=self.api.runtime.cwd, toolsets=turn.policy.enabled_toolsets,
                            max_turns=turn.policy.max_iterations)
        run.turn = await self.api.start(turn.session, turn.dispatch.prompt, create=create)
        run.request = run.turn.request
        self.runs[run.id] = run
        asyncio.get_running_loop().create_task(self._follow(run), name=f"run-{run.id}")
        return _json(202, {"run_id": run.id, "status": "started", "replayed": False})

    async def _follow(self, run: Run) -> None:
        from hermes.gateway.api.openai import _usage

        assert run.turn is not None
        async for event in self.api.events(run.turn):
            match event:
                case ev.TextDelta(text=text):
                    # The words after a tool call start a paragraph of their own, as in the chat stream.
                    run.emit("message.delta", delta=("\n\n" if run.turn.after_tool else "") + text)
                    run.turn.after_tool = False
                case ev.ToolStarted(call=call, name=name, preview=preview):
                    run.tool, run.progress_at, run.tools[call] = name, time.time(), name
                    run.turn.after_tool = True
                    run.emit("tool.started", tool=name, preview=preview or "", tool_call_id=call)
                case ev.ToolFinished(call=call, is_error=is_error, duration_s=duration):
                    run.emit("tool.completed", tool=run.tools.get(call, ""), duration=round(duration or 0),
                             error=is_error, tool_call_id=call, preview="")
                case ev.PromptOpened(prompt=ApprovalPrompt() as prompt):
                    run.pending[prompt.id] = control = _control(prompt)
                    run.emit("approval.request", **control)
                case ev.PromptOpened(prompt=ClarifyPrompt() as prompt) if prompt.questions:
                    run.asking = Asking(prompt)
                    _ask(run)
                case ev.PromptClosed(prompt=prompt) if run.asking is not None and prompt == run.asking.prompt.id:
                    run.pending.pop(run.asking.shown, None)   # answered, or timed out / withdrawn unanswered
                    run.asking = None
                case ev.PromptClosed(prompt=prompt, outcome=outcome):
                    if run.pending.pop(prompt, None) is not None and outcome == "answered":
                        run.emit("approval.settled", prompt_id=prompt, execution_generation=1)
                case ev.TurnFinished(outcome=outcome, error=error, usage=usage):
                    error = agent_error(error)
                    totals = _usage(usage)
                    run.usage = {"input_tokens": totals["prompt_tokens"], "output_tokens": totals["completion_tokens"],
                                 "total_tokens": totals["total_tokens"]}
                    run.output = "".join(run.turn.texts).strip()
                    self._finish(run, outcome, error)
                case _:
                    pass
        if not run.done:
            self._finish(run, "failed", "the turn ended without an answer")

    def _finish(self, run: Run, outcome: str, error: str | None) -> None:
        runtime = {"provider": "", "model": "", "route_source": "global"}
        if outcome == "interrupted" or run.stopping:
            run.status = "cancelled"
            run.usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            run.emit("run.cancelled", completed=False, partial=False, interrupted=True,
                     turn_exit_reason="interrupted_during_api_call")
        elif outcome == "failed":
            run.status, run.error = "failed", error or "error"
            run.emit("run.failed", error=error or "error", runtime=runtime, completed=False, partial=False,
                     interrupted=False)
        else:
            run.status = "completed"
            run.emit("run.completed", output=run.output, usage=run.usage, runtime=runtime, completed=True,
                     partial=False, interrupted=False)

    def _lost(self, run_id: str, scope: str | None) -> str | None:
        """The idempotency key of a seat's run an earlier process of this gateway started (the key is in the ledger,
        the run no longer in memory), else None."""
        if scope is None:
            return None
        found = self.api.runtime.ledger.admitted(run_key(scope, ""), (_admitted(run_id),))
        return None if found is None else found[0]

    def record(self, run_id: str, scope: str | None = None) -> Response:
        from hermes.gateway.api.openai import _json

        run = self.find(run_id, scope)
        if run is None and (key := self._lost(run_id, scope)) is not None:
            # main's member keeps its runs across a restart: one its stop interrupted reads `cancelled`, so the room
            # ends that turn instead of waiting on a run nothing will finish.
            return _json(200, {"object": "hermes.run", "pending_controls": [], "run_id": run_id,
                               "status": "cancelled", "session_id": run_id, "admission_id": run_id,
                               "execution_generation": _generation(key), "output": "", "usage": {}})
        if run is None:
            return _missing(run_id)
        head: dict[str, Any] = {"object": "hermes.run", "model": self.api.settings.model}
        if run.done:
            head["runtime"] = {"provider": "", "model": "", "route_source": "global"}
        head["created_at"] = run.created
        if not run.done and run.tool is not None:   # `main`'s run progress while it runs
            head |= {"progress_at": run.progress_at, "tool": run.tool}
        waiting = any(control["kind"] == "approval" for control in run.pending.values())
        status = run.status if run.done else "waiting_for_approval" if waiting else "running"
        return _json(200, {**head, "pending_controls": list(run.pending.values()), "run_id": run.id,
                           "status": status, "session_id": run.turn.session if run.turn is not None else run.id,
                           "admission_id": run.request,
                           "execution_generation": 1, "output": run.output, "usage": run.usage if run.done else {},
                           **({"error": run.error} if run.error is not None else {})})

    async def approval(self, run_id: str, request: Request, scope: str | None = None) -> Response:
        """`main`'s `POST /v1/runs/{id}/approval` on its session authority (`api_server_authority_runs.respond_run`):
        the body is exactly `request_id` (the question's `prompt_id`), `execution_generation` and `choice`, else
        400 `invalid_params` (an unoffered choice too); another generation 409 `stale_generation`; a question
        not open on this run 409 `approval_not_pending`. Answered: 200 `{"run_id", "status": "resolved",
        "prompt_id"}`."""
        run = self.find(run_id, scope)
        if run is None:
            return _missing(run_id)
        try:
            body = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return _fail(400, "Invalid JSON", None)

        def refused(status: int, reason: str) -> Response:
            return _fail(status, reason, reason)

        if not isinstance(body, dict) or set(body) != {"request_id", "execution_generation", "choice"}:
            return refused(400, "invalid_params")
        generation, prompt, choice = body["execution_generation"], body["request_id"], body["choice"]
        if run.done or type(generation) is not int or generation != 1:
            return refused(409, "stale_generation")
        control = run.pending.get(prompt) if isinstance(prompt, str) else None
        if control is None or control["kind"] != "approval":
            return refused(409, "approval_not_pending")
        if choice not in control["choices"]:
            return refused(400, "invalid_params")
        live = self.api.runtime.app.services.live
        if run.turn is None or not await asyncio.to_thread(live.respond, run.turn.session, PromptId(prompt),
                                                           ApprovalAnswer(decision=choice)):
            return refused(409, "approval_not_pending")
        return _reply(200, {"run_id": run.id, "status": "resolved", "prompt_id": prompt})

    async def clarify(self, run_id: str, request: Request, scope: str | None = None) -> Response:
        """`main`'s `POST /v1/runs/{id}/clarify` (`api_server_authority_runs.respond_run`, kind clarify): the body
        is exactly `request_id`, `execution_generation` and `answer`, else 400 `invalid_params`; another
        generation or a finished run 409 `stale_generation`; no such clarify question open 409
        `approval_not_pending`; an answer that is not text 400 `invalid_params`. A blank
        answer skips the question. Answered: 200 `{"run_id", "status": "resolved", "prompt_id"}`, and the
        call's next question opens, or the call gets its answers."""
        run = self.find(run_id, scope)
        if run is None:
            return _missing(run_id)
        try:
            body = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return _fail(400, "Invalid JSON in request body", None)

        def refused(status: int, reason: str) -> Response:
            return _fail(status, reason, reason)

        if not isinstance(body, dict) or set(body) != {"request_id", "execution_generation", "answer"}:
            return refused(400, "invalid_params")
        generation, prompt, answer = body["execution_generation"], body["request_id"], body["answer"]
        if run.done or type(generation) is not int or generation != 1:
            return refused(409, "stale_generation")
        asking = run.asking
        if asking is None or not isinstance(prompt, str) or prompt != asking.shown or prompt not in run.pending:
            return refused(409, "approval_not_pending")
        if not isinstance(answer, str):
            return refused(400, "invalid_params")
        question = asking.prompt.questions[asking.next]
        asking.answers[question.id] = answer if answer.strip() else None
        del run.pending[prompt]
        run.emit("clarify.settled", prompt_id=prompt, execution_generation=1)
        if asking.next < len(asking.prompt.questions):
            _ask(run)
        elif run.turn is not None:
            live = self.api.runtime.app.services.live
            await asyncio.to_thread(live.respond, run.turn.session, asking.prompt.id,
                                    ClarifyAnswer(answers=dict(asking.answers)))
        return _reply(200, {"run_id": run.id, "status": "resolved", "prompt_id": prompt})

    def events(self, run_id: str, scope: str | None = None) -> Response | Stream:
        run = self.find(run_id, scope)
        if run is None:
            return _missing(run_id)

        async def frames() -> AsyncGenerator[bytes]:
            yield b": open\n\n"
            sent = 0
            while True:
                while sent < len(run.events):
                    event = run.events[sent]
                    yield f"id: {event['seq']}\ndata: {json.dumps(event)}\n\n".encode()
                    sent += 1
                if run.done:
                    yield b": stream closed\n\n"
                    return
                run.changed.clear()
                try:
                    await asyncio.wait_for(run.changed.wait(), 10)
                except TimeoutError:
                    yield b": keepalive\n\n"

        return Stream(200, (("Content-Type", "text/event-stream"), ("Cache-Control", "no-cache"),
                            ("X-Accel-Buffering", "no")), frames())

    async def steer(self, run_id: str, request: Request, scope: str | None = None) -> Response:
        """`main`'s `POST /v1/runs/{id}/steer` (`api_server_runs._handle_steer_run`): guidance for the running
        turn, which reads it at its next step (`input`, `message` or `text`). A run that is not running is
        409; empty text 400; accepted: `run.steered` on the run's events."""
        from hermes.gateway.api.openai import _error, _input_text, _json

        run = self.find(run_id, scope)
        if run is None:
            return _missing(run_id)
        if run.done or run.stopping or run.turn is None:
            return _refused(run_id)
        try:
            body = json.loads(request.body or b"{}")
        except (ValueError, UnicodeDecodeError):
            return _json(400, _error("Invalid JSON in request body", "invalid_request_error", None))
        raw = (body.get("input") or body.get("message") or body.get("text") or "") if isinstance(body, dict) else ""
        text = _input_text(raw).strip()
        if not text:
            return _json(400, _error("Missing non-empty steer text; expected 'input', 'message', or 'text'.",
                                     "invalid_request_error", "invalid_steer_input"))
        live, catalog = self.api.runtime.app.services.live, self.api.runtime.app.services.catalog
        send = Send(session=run.turn.session, request=RequestId(uuid.uuid4().hex), text=text, mode="steer")
        receipt = await asyncio.to_thread(live.send, send, lambda s: catalog.get(s) is not None)
        if receipt.status != "steered":
            return _json(409, _error(f"Run did not accept steer text: {run_id}", "invalid_request_error",
                                     "steer_not_accepted"))
        run.emit("run.steered", accepted=True)
        return _json(200, {"object": "hermes.run.steer", "run_id": run.id, "accepted": True})

    async def stop(self, run_id: str, scope: str | None = None) -> Response:
        from hermes.gateway.api.openai import _json

        run = self.find(run_id, scope)
        if run is None:
            return _missing(run_id)
        if not run.done:
            run.stopping = True
            if run.turn is not None:
                live = self.api.runtime.app.services.live
                await asyncio.to_thread(live.cancel_request, run.turn.session, run.turn.request)
        return _json(200, {"run_id": run.id, "status": "stopping" if not run.done else run.status,
                           "admission_id": run.request})


def _control(prompt: ApprovalPrompt) -> dict[str, Any]:
    """An open approval as `main`'s authority lists it (`pending_controls`, `approval.request`): the command,
    why it was flagged, and the answers offered in `main`'s order."""
    return {"kind": "approval", "prompt_id": prompt.id, "execution_generation": 1, "command": prompt.detail,
            "description": prompt.title,
            "choices": [choice for choice in ("once", "deny", "session", "always") if choice in prompt.choices]}


def _ask(run: Run) -> None:
    """Show the clarify call's next question as `main` shows a card on the API: the question with the skip
    hint (`gateway.clarify.skip_hint`), the choices as offered (the first marked recommended)."""
    asking = run.asking
    assert asking is not None
    question = asking.prompt.questions[asking.next]
    asking.shown = uuid.uuid4().hex[:10]
    run.pending[asking.shown] = control = {
        "kind": "clarify", "prompt_id": asking.shown, "execution_generation": 1,
        "question": f"{question.question}\n{texts.CLARIFY_SKIP}", "choices": list(question.choices),
        "multi_select": question.multi_select}
    run.emit("clarify.request", **control)


def _reply(status: int, value: Any) -> Response:
    """The API server's JSON answer (its headers): `openai` imports this module, so its helpers load late."""
    from hermes.gateway.api.openai import _json

    return _json(status, value)


def _fail(status: int, message: str, code: str | None) -> Response:
    return _reply(status, {"error": {"message": message, "type": "invalid_request_error", "param": None,
                                     "code": code}})


def _refused(run_id: str) -> Response:
    return _fail(409, f"Run is not currently accepting steer input: {run_id}", "run_not_accepting_steer")


def _admitted(run_id: str) -> str:
    """What `create_member` stores under an attempt's key: the run it started."""
    return json.dumps({"run_id": run_id})


def _generation(key: str) -> int:
    """The attempt an idempotency key `...room:<task>:<generation>` names."""
    tail = key.rpartition(":")[2]
    return int(tail) if tail.isdigit() else 1


def _missing(run_id: str) -> Response:
    return _fail(404, f"Run not found: {run_id}", "run_not_found")
