"""(API 1.6) `plugin.sessions.record(source, title, text)`: a delivery the plugin made, filed as a stored conversation.

`main`'s mobile connector stored every push or cron delivery as a session of one assistant row (source `push` or
`cron`, titled with the job's name, else "Push delivery"/"Scheduled delivery") and put its id in the notification
so the phone opens the whole text (push/adapter.py `_store_delivery`). The plugin here calls it through its real
handle; what it filed is read back through the store and `hermes sessions export`.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from hermes_plugin import PluginError

from hermes.core.home import Home
from hermes.plugins import Plugins
from hermes.store.sessions import SessionStore, open_state

MANIFEST = """\
[plugin]
id = "pushy"
name = "Pushy"
version = "1.0.0"
api = "1.6"

[[platform]]
name = "pushy"
label = "Pushy"
factory = "adapter:make"
env = ["PUSHY_RELAY_URL"]
"""


def _plugin(tmp_path: Path):
    root = tmp_path / "home"
    (root / "plugins" / "pushy").mkdir(parents=True)
    (root / "plugins" / "pushy" / "plugin.toml").write_text(MANIFEST)
    (root / "plugins" / "pushy" / "adapter.py").write_text("def make(setup):\n    raise RuntimeError('unused')\n")
    (root / "config.yaml").write_text("plugins:\n  enabled: [pushy]\n")
    home = Home.at(root)
    return home, Plugins.open(home, {}).activation("pushy").handle


def _rows(home: Home, session_id: str) -> list[tuple[str, str | None]]:
    db = open_state(home.path)
    try:
        return [(m.role, m.content) for m in SessionStore(db).messages(session_id)]
    finally:
        db.close()


def test_a_delivery_is_filed_as_one_assistant_row_under_its_title(tmp_path: Path) -> None:
    home, plugin = _plugin(tmp_path)
    text = "Cronjob Response: standup\n(job_id: j1)\n-------------\n\nAll green."
    cron = plugin.sessions.record("cron", "standup", text)
    push = plugin.sessions.record("pushy", "", "Your build finished.")
    assert cron != push
    facts = plugin.sessions.get(cron)
    assert facts is not None and (facts.source, facts.title) == ("cron", "standup")
    other = plugin.sessions.get(push)
    assert other is not None and (other.source, other.title) == ("pushy", "Push delivery")   # main's words
    assert _rows(home, cron) == [("assistant", text)]
    exported = subprocess.run([str(Path(sys.executable).parent / "hermes"), "sessions", "export", "-",
                               "--session-id", push], env={"HERMES_HOME": str(home.path), "PATH": "/usr/bin:/bin"},
                              capture_output=True, text=True, timeout=120)
    assert exported.returncode == 0, exported.stderr
    session = json.loads(exported.stdout.splitlines()[0])
    assert session["source"] == "pushy" and [m["content"] for m in session["messages"]] == ["Your build finished."]


def test_a_title_the_store_already_holds_still_files_the_delivery(tmp_path: Path) -> None:
    home, plugin = _plugin(tmp_path)
    first = plugin.sessions.record("cron", "nightly", "one")
    second = plugin.sessions.record("cron", "nightly", "two")
    assert _rows(home, second) == [("assistant", "two")] and first != second


@pytest.mark.parametrize("source", ["telegram", "cli", ""])
def test_only_cron_and_the_plugins_own_platforms_are_sources(tmp_path: Path, source: str) -> None:
    _home, plugin = _plugin(tmp_path)
    with pytest.raises(PluginError, match="cron, pushy"):
        plugin.sessions.record(source, "x", "text")
