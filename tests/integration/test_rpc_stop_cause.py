"""`turn.finished` says who stopped an interrupted turn (harness invariant 22, C-model.md): a person's Stop is `user`,
the server closing under the turn is `gateway_shutdown` (`main`'s `interrupted_by_user` and
`interrupted_by_system(gateway_shutdown)`, 6a99766424, #112647: a shutdown read as a person's Stop sent the
investigation to the wrong place). Over the real live registry, the real engine and a real `Session` against the
scripted provider; the reply streams slowly enough that the stop lands mid-stream."""

import os
import threading
import uuid
from pathlib import Path
from typing import Literal, get_args

import pytest
from tests.e2e import fake_provider

from hermes.core.home import Home
from hermes.model.cancel import Stop, StopIssuer
from hermes.rpc import events as ev
from hermes.rpc.live.engine import AgentEngine
from hermes.rpc.live.sessions import Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Epoch, RequestId, SessionId
from hermes.store.admissions import Admissions
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state

SLOW = {"text": "word " * 200, "chunk_delay": 0.05}
WAIT = 30.0


@pytest.mark.parametrize(("how", "expected"), [("interrupt", "user"), ("close", "gateway_shutdown"),
                                               ("agent", "timed_out")])
def test_turn_finished_names_who_stopped_the_turn(tmp_path: Path, how: Literal["interrupt", "close", "agent"],
                                                  expected: str) -> None:
    """`agent`: the conversation's own stop (a watchdog, a profile change) that the registry never saw."""
    home = tmp_path / "home"
    home.mkdir()
    server = fake_provider.serve([SLOW], tmp_path / "requests.jsonl")
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    key = SessionId(uuid.uuid4().hex)
    events: list[ev.Event] = []
    streaming = threading.Event()

    def observe(stream: SessionId | None, _seq: int, event: ev.Event) -> None:
        if stream == key:
            events.append(event)
            if isinstance(event, ev.TextDelta):
                streaming.set()

    state = open_state(home)
    catalog = Catalog(state)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
    engine = AgentEngine(home=Home.at(home), catalog=catalog, environ=environ)
    live = Live(Streams(Epoch("e"), observer=observe), Admissions(state), engine, epoch=1)
    try:
        receipt = live.send(Send(session=key, request=RequestId("r1"), text="Talk.",
                                 create=NewSession(source="desktop", cwd=str(tmp_path))),
                            lambda session: catalog.get(session) is not None)
        assert streaming.wait(WAIT), "the reply never streamed"
        if how == "interrupt":
            assert live.interrupt(key, receipt.turn) == receipt.turn
        elif how == "agent":
            opened = engine._opened(key)
            assert opened is not None
            opened.session.interrupt(Stop.by(StopIssuer.TIMED_OUT, "the turn ran too long"))
        else:
            live.close()
        live.join(WAIT)
    finally:
        live.close()
        live.join(WAIT)
        engine.close()
        state.close()
        server.shutdown()
        server.server_close()
    [finished] = [e for e in events if isinstance(e, ev.TurnFinished)]
    assert finished.outcome == "interrupted" and finished.stopped_by == expected


def test_every_system_that_stops_work_has_its_name_on_the_wire() -> None:
    """A stopper added to `StopIssuer` must be nameable in `turn.finished.stopped_by`, or the wire would lie."""
    assert {issuer.value for issuer in StopIssuer} | {"user", "nobody"} == set(get_args(ev.StoppedBy.__value__))
