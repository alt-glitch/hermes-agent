"""Plugin `session.end` means the conversation ended, as `main`'s `on_session_finalize` did (google-meet leaves its
call on it): through the server's agent engine with a real plugin in the profile.

A server keeps eight idle conversations open and closes the rest from memory; those conversations go on, so their
plugins hear nothing. A `/new`-style reset or a delete of a conversation tells them once (`reset`, `deleted`),
whether or not the server still has it open, and stopping the server tells every open one (`closed`).
"""

import json
from contextlib import closing
from pathlib import Path

from hermes.core.home import Home
from hermes.rpc.live.engine import KEEP_OPEN, AgentEngine
from hermes.rpc.methods import NewSession
from hermes.rpc.types import SessionId
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state

MANIFEST = """\
[plugin]
id = "watcher"
name = "Watcher"
version = "1.0.0"
api = 1

[[hook]]
event = "session.end"
handler = "hooks:ended"
"""

CODE = """\
import json


def ended(event, plugin) -> None:
    with (plugin.data_dir / "ended.jsonl").open("a") as log:
        log.write(json.dumps([event.session_id, event.reason]) + "\\n")
"""


def heard(home: Path) -> list[list[str]]:
    log = home / "plugin-data" / "watcher" / "ended.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_session_end_only_at_a_real_end(tmp_path: Path) -> None:
    plugin = tmp_path / "plugins" / "watcher"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST)
    (plugin / "hooks.py").write_text(CODE)
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: [watcher]\n"
                                          "model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:9/v1\n")
    keys = [SessionId(f"chat{i}") for i in range(KEEP_OPEN + 3)]
    with closing(open_state(tmp_path)) as db:
        engine = AgentEngine(Home.at(tmp_path), Catalog(db), environ={})
        try:
            for key in keys:
                engine._session(key, NewSession(source="telegram"))
            engine._evict()
            assert engine.peek(keys[0]) is None  # put away from memory: its conversation goes on
            assert heard(tmp_path) == []
            engine.ended(keys[0], "reset")  # not open: told through the profile's plugins
            engine.ended(keys[-1], "deleted")  # open: told by its Session, once
            engine.ended(keys[-1], "deleted")
        finally:
            engine.close()
        engine.close()
    closed = [[str(k), "closed"] for k in keys[len(keys) - KEEP_OPEN:-1]]
    events = heard(tmp_path)
    assert events[:2] == [["chat0", "reset"], [str(keys[-1]), "deleted"]]
    assert sorted(events[2:]) == sorted(closed)
