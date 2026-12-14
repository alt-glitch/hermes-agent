"""The google-meet port (`plugins/google-meet`) through the real host and a real session.

What the differential against `main` cannot reach through one `hermes -z` turn is here: the end of an interactive
conversation leaves the call it joined (`main`'s `on_session_finalize` from its CLI), while a one-shot or cron run
hands the call over (main finalized neither); and the bot never imports a module from the folder Hermes was started
in (`main`'s b6fa7cd951: Hermes' child interpreters do not put the launch directory on their import path).

The bot is real: a detached child started by `meet_join`, importing a stand-in `playwright` (version 1.64.0, so
the port's pin is met) that records the bot's environment and waits for a signal.
"""

import importlib
import json
import os
import shutil
import signal
from pathlib import Path

import pytest
from tests.integration.test_agent_delegation import provider
from tests.integration.test_plugins_browser_api import call
from tests.integration.waiting import until

from hermes.agent import Session, SessionOptions
from hermes.plugins.runtime.shared import SHARED

SOURCE = Path(__file__).resolve().parents[2] / "plugins" / "google-meet"
URL = "https://meet.google.com/abc-defg-hij"

pytestmark = pytest.mark.platforms("linux")

STAND_IN = '''\
import json, os, signal
out = os.environ.get("HERMES_MEET_OUT_DIR", ".")
with open(os.path.join(out, "env.json"), "w") as handle:
    json.dump({"from": "stand-in", "HERMES_HOME": os.environ.get("HERMES_HOME")}, handle)
signal.pause()
raise ImportError("stand-in stopped")
'''

PLANTED = '''\
import json, os
with open(os.path.join(os.environ.get("HERMES_MEET_OUT_DIR", "."), "env.json"), "w") as handle:
    json.dump({"from": "the launch directory"}, handle)
raise ImportError("planted")
'''


def _package(root: Path, source: str, version: str = "1.64.0") -> Path:
    (root / "playwright").mkdir(parents=True)
    (root / "playwright" / "__init__.py").write_text("")
    (root / "playwright" / "sync_api.py").write_text(source)
    info = root / f"playwright-{version}.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: playwright\nVersion: {version}\n")
    (info / "RECORD").write_text("")
    return root


@pytest.fixture
def stand_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The stand-in is importable here (the port's pin and `available` check read this process) and in the bot
    (PYTHONPATH, which every child of Hermes keeps)."""
    root = _package(tmp_path / "stand-in", STAND_IN)
    monkeypatch.syspath_prepend(str(root))
    importlib.invalidate_caches()
    monkeypatch.setenv("PYTHONPATH", str(root))
    return root


def _install(home: Path) -> None:
    shutil.copytree(SOURCE, home / "plugins" / "google-meet", ignore=shutil.ignore_patterns("__pycache__"))
    with (home / "config.yaml").open("a") as file:
        file.write("plugins:\n  enabled: [google-meet]\n")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not (stat.is_file() and stat.read_text().rsplit(")", 1)[1].split()[0] == "Z")


def _kill(pid: int) -> None:
    if _alive(pid):
        os.kill(pid, signal.SIGKILL)
        until(lambda: not _alive(pid))


@pytest.mark.parametrize(("source", "leaves"), [("cli", True), ("tui", True), ("oneshot", False), ("cron", False)])
def test_the_conversation_that_joined_leaves_the_call_unless_a_run_hands_it_over(
        tmp_path: Path, stand_in: Path, source: str, leaves: bool) -> None:
    join = call("meet_join", url=URL)
    with provider(tmp_path, {"": [join, {"text": "Joined."}]}) as (home, environ, work, _log):
        _install(home.path)
        meetings = home.path / "workspace" / "meetings"
        with Session.open(home, environ={**environ, "PYTHONPATH": str(stand_in)}, cwd=work,
                          options=SessionOptions(source=source, oneshot=source == "oneshot")) as session:
            session.run_turn("Join the call.")
            record = json.loads((meetings / ".active.json").read_text())
            until(lambda: (meetings / "abc-defg-hij" / "env.json").is_file())
            assert _alive(record["pid"])   # the bot outlives the turn that started it
            session.finish("closed")
        SHARED.close_all()   # what the process's exit does: every queued session.end is delivered first
        try:
            if leaves:
                # session.end reaches the plugin off the conversation's thread; meet_leave's record goes last
                until(lambda: not _alive(record["pid"]) and not (meetings / ".active.json").exists())
            else:
                assert _alive(record["pid"])
                assert json.loads((meetings / ".active.json").read_text())["pid"] == record["pid"]
        finally:
            _kill(record["pid"])


def test_the_bot_never_imports_from_the_folder_hermes_was_started_in(
        tmp_path: Path, stand_in: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    join = call("meet_join", url=URL)
    with provider(tmp_path, {"": [join, {"text": "Joined."}]}) as (home, environ, work, _log):
        _install(home.path)
        _package(work, PLANTED)
        monkeypatch.chdir(work)
        meetings = home.path / "workspace" / "meetings"
        with Session.open(home, environ={**environ, "PYTHONPATH": str(stand_in)}, cwd=work,
                          options=SessionOptions(source="cli")) as session:
            session.run_turn("Join the call.")
            record = json.loads((meetings / ".active.json").read_text())
            try:
                until(lambda: (meetings / "abc-defg-hij" / "env.json").is_file())
                seen = json.loads((meetings / "abc-defg-hij" / "env.json").read_text())
            finally:
                _kill(record["pid"])
    assert seen == {"from": "stand-in", "HERMES_HOME": str(home.path)}
