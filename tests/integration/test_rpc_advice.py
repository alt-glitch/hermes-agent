"""A low-disk notice is a question about this profile's *unanswered* retention policy."""

import json
from contextlib import closing
from pathlib import Path
from queue import Queue

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.rpc import assembly
from hermes.rpc.server import Connection
from hermes.store import prune_advisor


@pytest.mark.parametrize("action", ["on", "off", "later"])
def test_stale_buttons_never_change_a_newer_choice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  action: str) -> None:
    monkeypatch.setattr(prune_advisor, "disk", lambda _: prune_advisor.Disk(1000, 1, 999))
    config = ConfigStore(tmp_path)
    with closing(assembly.start(Home.at(tmp_path))) as app:
        messages: Queue[str] = Queue()
        peer = Connection(send=messages.put)

        def ask(method: str, **params: object) -> dict:
            app.dispatcher.receive(peer, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}))
            while True:
                reply = json.loads(messages.get(timeout=5))
                if reply.get("id") == 1:
                    return reply

        assert "result" in ask("hello", protocol=1, client="tui")
        before = ask("sessions.prune_advice")["result"]
        assert before["offer"] and "/autoprune on" in before["lines"][-1]
        assert "auto_prune" not in config.user().get("sessions", {})
        config.update(lambda doc: doc.set(("sessions", "retention_days"), 45))
        stale = ask("sessions.prune_decide", offer=before["offer"], action=action)
        assert stale["error"]["data"]["kind"] == "conflict"
        current = ask("sessions.prune_advice")["result"]
        assert current["offer"] != before["offer"] and "45 days" in " ".join(current["lines"])
        assert ask("sessions.prune_decide", offer=current["offer"], action=action)["result"] == {"ok": True}
        stale = ask("sessions.prune_decide", offer=current["offer"], action="off" if action == "on" else "on")
        assert stale["error"]["data"]["kind"] == "conflict"
        assert config.user()["sessions"].get("auto_prune") is {"on": True, "off": False, "later": None}[action]
        assert ask("sessions.prune_advice")["result"] == {"offer": None, "lines": []}
        answer = ask("commands.run", request="typed", line="/autoprune on")
        assert "Auto-prune is on" in answer["result"]["output"]
        assert config.user()["sessions"]["auto_prune"] is True
