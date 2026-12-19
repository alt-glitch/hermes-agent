"""The SSE client can leave before even the first chunk is written."""

import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.gateway.api.openai import Api, ApiSettings
from hermes.gateway.listener.server import Request, Stream
from hermes.rpc.live.sessions import Ended, Host, Job, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.types import Epoch
from hermes.store.admissions import Admissions
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state


class Paused:
    """Leave the first turn running while another request joins the same session."""

    def __init__(self) -> None:
        self.ready = threading.Event()
        self.release = threading.Event()
        self.next = threading.Event()
        self.jobs: list[Job] = []

    def run(self, job: Job, host: Host) -> Ended:
        self.jobs.append(job)
        if len(self.jobs) == 1:
            self.ready.set()
            assert self.release.wait(20)
        else:
            self.next.set()
            assert job.cancel.wait(20)
        return Ended("interrupted")


@pytest.mark.parametrize("promote", [False, True])
def test_disconnect_before_reading_events_cancels_only_the_owned_request(tmp_path: Path, promote: bool) -> None:
    engine = Paused()
    state = open_state(tmp_path)
    streams = Streams(Epoch("test"))
    live = Live(streams, Admissions(state), engine, epoch=1)
    services = SimpleNamespace(state=state, catalog=Catalog(state), streams=streams, live=live)
    subscriptions = set()

    def listen(session, callback):
        subscriptions.add(callback)
        return lambda: subscriptions.remove(callback)

    # the stand-in runtime has what Api reads: its app's services, listen, cwd, and the home root (the room-member
    # routes' grant store, bots' batch-20 seat routes)
    runtime = SimpleNamespace(app=SimpleNamespace(services=services), listen=listen, cwd=None,
                              home=SimpleNamespace(root=tmp_path))
    api = Api(runtime, ApiSettings("test"))

    async def start(text: str) -> Stream:
        headers = {"authorization": "Bearer test", "x-hermes-session-id": "shared"}
        body = {"messages": [{"role": "user", "content": text}], "stream": True}
        response = await api.handle(Request("POST", "/v1/chat/completions", {}, headers, json.dumps(body).encode(), ""))
        assert isinstance(response, Stream)
        return response

    async def exercise() -> None:
        first = await start("first")
        assert engine.ready.wait(5)
        second = await start("second")
        assert api.active == len(subscriptions) == 2
        if promote:
            engine.release.set()
            assert engine.next.wait(5)
            first.closed()  # the old connection cannot stop its successor
            assert not engine.jobs[1].cancel.is_set
            second.closed()
            assert engine.jobs[1].cancel.is_set
            assert api.active == len(subscriptions) == 0
            return
        second.closed()
        await second.chunks.aclose()
        assert not engine.jobs[0].cancel.is_set
        assert api.active == len(subscriptions) == 1
        first.closed()
        await first.chunks.aclose()
        assert engine.jobs[0].cancel.is_set
        assert api.active == len(subscriptions) == 0
        engine.release.set()
        live.join(5)
        assert [job.text for job in engine.jobs] == ["first"]

    try:
        asyncio.run(exercise())
    finally:
        engine.release.set()
        live.close()
        live.join(5)
        state.close()
