"""`/v1/runs`: a turn started over HTTP and followed by its id (`main`'s `api_server_runs.py`;
captures in `_refs/tmp/gateway/spec/captures/api/6*`).

`POST /v1/runs {"input"}` answers 202 `{"run_id": "run_<32 hex>", "status": "started", "replayed":
false}` at once and runs the turn in its own session (`session_id` = run id). `GET
/v1/runs/{id}/events` is a server-sent stream that opens with `: open`, replays every event from
the start (`id: <seq>` and `data: {"event", "run_id", "timestamp", ..., "seq"}`), follows the run
until it ends and closes with `: stream closed`. `GET /v1/runs/{id}` is the run's record and
`POST /v1/runs/{id}/stop` interrupts it (`run.cancelled`). An `Idempotency-Key` resent with the
same body answers the first run (`replayed: true`); with another body, 409.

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
from hermes.gateway.api.client_ids import agent_error
from hermes.gateway.listener.server import Request, Response, Stream
from hermes.rpc import events as ev
from hermes.rpc.methods import Send
from hermes.rpc.types import RequestId

if TYPE_CHECKING:
    from hermes.gateway.api.openai import Api, Turn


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

    async def _follow(self, run: Run) -> None:
        from hermes.gateway.api.openai import _usage

        assert run.turn is not None
        async for event in self.api.events(run.turn):
            match event:
                case ev.TextDelta(text=text):
                    run.emit("message.delta", delta=text)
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
            run.status = "failed"
            run.emit("run.failed", error=error or "error", runtime=runtime, completed=False, partial=False,
                     interrupted=False)
        else:
            run.status = "completed"
            run.emit("run.completed", output=run.output, usage=run.usage, runtime=runtime, completed=True,
                     partial=False, interrupted=False)

    def record(self, run_id: str) -> Response:
        from hermes.gateway.api.openai import _json

        run = self.runs.get(run_id)
        if run is None:
            return _missing(run_id)
        return _json(200, {"object": "hermes.run", "model": self.api.settings.model,
                           "runtime": {"provider": "", "model": "", "route_source": "global"},
                           "created_at": run.created, "pending_controls": [], "run_id": run.id, "status": run.status,
                           "session_id": run.id, "admission_id": run.request, "execution_generation": 1,
                           "output": run.output, "usage": run.usage})

    def events(self, run_id: str) -> Response | Stream:
        run = self.runs.get(run_id)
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

    async def steer(self, run_id: str, request: Request) -> Response:
        """`main`'s `POST /v1/runs/{id}/steer` (`api_server_runs._handle_steer_run`): guidance for the running
        turn, which reads it at its next step (`input`, `message` or `text`). A run that is not running is
        409; empty text 400; accepted: `run.steered` on the run's events."""
        from hermes.gateway.api.openai import _error, _input_text, _json

        run = self.runs.get(run_id)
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

    async def stop(self, run_id: str) -> Response:
        from hermes.gateway.api.openai import _json

        run = self.runs.get(run_id)
        if run is None:
            return _missing(run_id)
        if not run.done:
            run.stopping = True
            if run.turn is not None:
                live = self.api.runtime.app.services.live
                await asyncio.to_thread(live.cancel_request, run.turn.session, run.turn.request)
        return _json(200, {"run_id": run.id, "status": "stopping" if not run.done else run.status,
                           "admission_id": run.request})


def _refused(run_id: str) -> Response:
    from hermes.gateway.api.openai import _error, _json

    return _json(409, _error(f"Run is not currently accepting steer input: {run_id}", "invalid_request_error",
                             "run_not_accepting_steer"))


def _missing(run_id: str) -> Response:
    from hermes.gateway.api.openai import _error, _json

    return _json(404, _error(f"Run not found: {run_id}", "invalid_request_error", "run_not_found"))
