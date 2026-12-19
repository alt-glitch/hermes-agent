"""A served profile's cron jobs, run by the gateway that serves it (`main`'s gateway is what ticks cron).

One `Scheduler` per served profile, started with the profile and stopped with it (parked, re-scanned,
unserved, the process stopping): `hermes.cron.host.serve` runs on a thread of its own, and this side
watches `cron/jobs.json`, waking the loop when any writer (the CLI, the `cronjob` tool, the desktop, a
webhook) changed it, so a run-now request or a new job is taken at once instead of at the next pass.
Its state (`running`, `stopped`, `failed`) is what `gateway_state.json` and `hermes gateway status`
show for the profile.

The gateway is the scheduler's courier (`Courier`): it names each connected platform's home channel
and writes a result to a chat through that platform's lane on the gateway's loop. A target that is
not a chat (`bot-chat`, `inbox`, `room:`) goes to the handler registered for its name in `Courier.lanes`
(`hermes.gateway.bots.lanes`), with the run's `Report` instead of the chat text.
"""

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from hermes.core.clock import Instant
from hermes.cron.deliver import Report, Sent, Target
from hermes.cron.scheduler import Inflight
from hermes.gateway.inbound import media

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.process.runtime import Runtime

log = logging.getLogger("hermes.gateway.run")

SEND_TIMEOUT = 300.0
WATCH_EVERY = 1.0
JOIN_TIMEOUT = 5.0

type Lane = Callable[[Target, Report], Awaitable[Sent]]
"""Delivers a run's report to a target that is not a platform's chat."""


class State(StrEnum):
    STARTING = "starting"
    RUNNING = "running"
    STOPPED = "stopped"
    FAILED = "failed"


class Courier:
    """`hermes.cron.deliver.Courier` over one profile's runtime; *lanes*: the targets that are not a
    platform's chats, by name."""

    def __init__(self, runtime: Runtime, loop: asyncio.AbstractEventLoop, lanes: Mapping[str, Lane]) -> None:
        self.runtime = runtime
        self.loop = loop
        self.lanes = lanes

    def homes(self) -> Mapping[str, Target]:
        return asyncio.run_coroutine_threadsafe(self._homes(), self.loop).result(timeout=SEND_TIMEOUT)

    async def _homes(self) -> dict[str, Target]:
        out: dict[str, Target] = {}
        for name, served in self.runtime.platforms.items():
            home = served.settings.home_channel
            if home is not None:
                out[name] = Target(name, home.chat_id, home.thread_id)
        return out

    def send(self, target: Target, text: str, report: Report) -> Sent:
        return asyncio.run_coroutine_threadsafe(self._send(target, text, report),
                                                self.loop).result(timeout=SEND_TIMEOUT)

    async def _send(self, target: Target, text: str, report: Report) -> Sent:
        from hermes.gateway.delivery.writes import Reply
        from hermes.gateway.types import ChatRef, ChatType, Origin, Outcome, ReplyTarget, ids

        if (lane := self.lanes.get(target.platform)) is not None:
            # A local origin is a chat too, with the same optional cron wrapper.
            return await lane(target, replace(report, output=text) if target.platform == "local" else report)
        served = self.runtime.platforms.get(target.platform)
        if served is None:
            return Sent(False, f"{target.platform} is not connected to this gateway")
        chat = ChatRef(target.platform, ids.chat_id(target.chat_id), ChatType.DM,   # cron's target, parsed here
                       thread_id=ids.thread_id(target.thread_id) if target.thread_id is not None else None)
        files: list[media.Directive] = []
        if "MEDIA:" in text or "[[" in text:   # the files the result attaches go after its text, as `main`'s cron
            files, text = await asyncio.to_thread(media.directives, text, home=self.runtime.home,
                                                  policy=self.runtime.settings.media)
        if not text.strip() and not files:
            return Sent(False, "nothing to send (no text and no attachment)")
        key = f"cron:{time.monotonic_ns()}"
        # The run's conversation when this is its answer, not for a notice about it (main's run_session_id).
        origin = Origin(report.job_id, "" if report.failure else report.session or "")
        if text.strip() and not await Reply(served.lane, ReplyTarget(chat), key=key, origin=origin).show(
                text, final=True):
            return Sent(False, "the platform did not confirm the message")
        missed: list[str] = []
        for directive in files:
            sent = await served.lane.attach(ReplyTarget(chat), str(directive.path), directive.kind,
                                            key=f"{key}:{directive.path}", origin=origin)
            if sent is None or sent.outcome is not Outcome.OK:
                log.warning("cron: %s attachment %s not delivered: %s", target.platform, directive.path.name,
                            "the platform takes no such file" if sent is None else sent.error)
                missed.append(directive.path.name)
        # delivered: a dropped attachment is reported, not a failed delivery (`main`'s delivery_errors)
        return Sent(True, f"attachment(s) not delivered: {', '.join(missed)}" if missed else None)


@dataclass(slots=True)
class Scheduler:
    """One served profile's cron loop; `run` serves it with that profile's runtime as its courier."""

    home: Home
    environ: Mapping[str, str]
    tree: Mapping[str, Any]
    lanes: Mapping[str, Lane] = field(default_factory=dict)
    state: State = State.STARTING
    error: str | None = None
    inflight: Inflight = field(default_factory=Inflight)
    stop_event: threading.Event = field(default_factory=threading.Event)
    wake: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None

    async def run(self, runtime: Runtime) -> None:
        """Serve the profile's jobs until cancelled; then stop the loop and wait for it briefly."""
        from hermes.cron.host import serve

        courier = Courier(runtime, asyncio.get_running_loop(), self.lanes)
        home = self.home

        def loop() -> None:
            try:
                serve(home, self.environ, self.tree, courier, self.stop_event, self.wake, inflight=self.inflight)
            except Exception as error:   # the profile keeps chatting; status says cron is down and why
                log.exception("cron for profile %s stopped", home.profile.name)
                self.state, self.error = State.FAILED, f"{type(error).__name__}: {error}"

        self.thread = threading.Thread(target=loop, name=f"cron-{home.profile.name}", daemon=True)
        self.thread.start()
        self.state = State.RUNNING
        jobs, seen = home.path / "cron" / "jobs.json", _stamp(home.path / "cron" / "jobs.json")
        try:
            while self.thread.is_alive():
                await asyncio.sleep(WATCH_EVERY)
                now = _stamp(jobs)
                if now != seen:
                    seen = now
                    self.wake.set()
        finally:
            self.stop_event.set()
            self.wake.set()
            thread = self.thread
            with contextlib.suppress(Exception):
                await asyncio.shield(asyncio.to_thread(thread.join, JOIN_TIMEOUT))
            if self.state is not State.FAILED:
                self.state = State.STOPPED

    def work(self) -> list[str]:
        """The runs a restart when idle waits for, by job id (a wedged run is not among them)."""
        return [f"cron(job={fire.job.id})" for fire in self.inflight.awaited(Instant.now())]

    def close(self) -> None:
        """The restart's verdict: no run is claimed here any more (blocks while a pass is claiming; the
        next process takes what falls due). A claim made before it is in `work`."""
        self.inflight.close()
        self.stop_event.set()
        self.wake.set()

    def fire(self, ref: str, context: str) -> str | None:
        """A webhook's `cron_job` route: run job *ref* (id or name) now with *context* as this run's
        extra prompt (`main`'s `execute_job_for_event`); None when queued, else why not."""
        from hermes.cron.trigger import request_run

        refused = request_run(self.home, self.environ, self.tree, ref, context)
        if refused is None:
            self.wake.set()
        return refused


def _stamp(path: Any) -> tuple[int, int]:
    try:
        stat = path.stat()
    except OSError:
        return (0, -1)
    return (stat.st_mtime_ns, stat.st_size)
