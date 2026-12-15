"""The first-contact note rides after the person's words on the model's copy of a conversation's first message, and
never again (gateway's ask: `main`'s agent/onboarding.first_contact_turn_note, appended by the gateway as
"first\\n\\n[note]", never in the system prompt). The in-process server (`hermes.rpc.assembly.start`, as the gateway
starts it) asks its host's `first_contact` for a conversation with no message yet; the row shows the words alone.
Real agent, `tests/e2e/fake_provider.py` as the model.
"""

import json
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from tests.e2e import fake_provider

from hermes.core.home import Home
from hermes.rpc import assembly, events
from hermes.rpc import methods as m
from hermes.rpc.handlers.turns import send
from hermes.rpc.server import Call, Connection
from hermes.rpc.types import RequestId, SessionId

NOTE = "[System note: this is the person's first message to you; introduce yourself briefly.]"


def test_the_note_rides_after_the_first_message_only(tmp_path: Path) -> None:
    home, log = tmp_path / "home", tmp_path / "requests.jsonl"
    home.mkdir()
    server = fake_provider.serve([{"text": "Hi, I am Hermes."}, {"text": "Sure."}], log)
    asked: list[SessionId] = []
    finished = threading.Semaphore(0)

    def observe(_key: object, _seq: int, event: events.Event) -> None:
        if isinstance(event, events.TurnFinished):
            finished.release()

    def first_contact(key: SessionId) -> str:
        asked.append(key)
        return NOTE

    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        with closing(assembly.start(Home.at(home), observer=observe, first_contact=first_contact)) as app:
            call = Call(Connection(send=lambda _frame: None), app.services)
            for request, text in (("r-1", "Hello there."), ("r-2", "And again.")):
                send(call, m.Send(session=SessionId("dm"), request=RequestId(request), text=text,
                                  create=m.NewSession(source="telegram") if request == "r-1" else None))
                assert finished.acquire(timeout=60), f"{request} never finished"
    finally:
        server.shutdown()
        server.server_close()
    first, second = (json.loads(line)["body"]["messages"] for line in log.read_text().splitlines()
                     if json.loads(line)["body"].get("tools"))
    sent = first[-1]["content"]
    assert sent.startswith("Hello there.\n\n<hermes-notice kind=\"first-contact\"") and NOTE in sent
    assert second[-1]["content"] == "And again." and asked == [SessionId("dm")]
    with closing(sqlite3.connect(home / "state.db")) as db:
        shown = [c for (c,) in db.execute("SELECT content FROM messages WHERE role = 'user' ORDER BY id")]
    assert shown == ["Hello there.", "And again."]
