"""Handing a profile to a plugin suspends work here until its marker disappears."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_profile_ownership import _mark

from hermes.agent import Session
from hermes.core.home import Home
from hermes.core.profiles import ownership
from hermes.rpc.transport import daemon


@pytest.mark.parametrize("args", [
    ("cron", "run", "missing"), ("cron", "tick"), ("chat", "-q", "offline"), ("-z", "offline"), ("acp",),
    ("gateway", "ensure"), ("gateway", "attach"), ("gateway", "run"), ("curator", "run"),
])
def test_execution_commands_stop_before_starting_any_profile_work(tmp_path: Path, args: tuple[str, ...]) -> None:
    root = tmp_path / "root"
    home = root / "profiles/ops"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("model: offline\n")
    marker = _mark(root, "ops")
    env = {"HOME": str(tmp_path / "user"), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([Path(sys.executable).parent / "hermes", "-p", "ops", *args], env=env,
                          stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=15, check=False)
    assert set(home.iterdir()) == {home / "config.yaml"}
    if args in (("gateway", "ensure"), ("gateway", "attach")):
        assert done.returncode == daemon.EXIT_CODES["inaccessible"]
        result = json.loads(done.stdout)
        assert result["reason_code"] == "profile_runs_elsewhere" and result["endpoint"] is None
        message = result["detail"]
    else:
        assert done.returncode == (78 if args == ("gateway", "run") else 1)
        message = done.stderr
    assert str(marker) in message and "Profile 'ops' runs elsewhere" in message


def test_ensure_checks_ownership_before_acquiring_locks_or_contacting_an_existing_gateway(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = Home.at(tmp_path)
    _mark(tmp_path, "default")
    monkeypatch.setattr(daemon, "_live", lambda *_: pytest.fail("probe of a marked profile"))
    result = daemon.ensure(home)
    assert result["reason_code"] == "profile_runs_elsewhere"
    assert not (tmp_path / "rpc").exists()


def test_running_session_honors_handoff_and_release_before_every_turn(tmp_path: Path) -> None:
    with (provider(tmp_path, [{"text": "one"}, {"text": "two"}]) as (home, env, log),
          Session.open(home, environ=env, cwd=tmp_path / "work") as session):
        assert session.run_turn("first").text == "one"
        marker = _mark(home.path, "default")
        before = bodies(log)
        with pytest.raises(ownership.RunsElsewhere):
            session.run_turn("never send this")
        with pytest.raises(ownership.RunsElsewhere):
            session.compact()
        with pytest.raises(ownership.RunsElsewhere):
            Session.open(home, environ=env, cwd=tmp_path)
        with pytest.raises(ownership.RunsElsewhere):
            Session.resume(home, session.id, environ=env)
        assert bodies(log) == before
        marker.unlink()
        assert session.run_turn("second").text == "two"
        assert "never send this" not in log.read_text()


def test_attach_describes_a_plugin_for_desktop_without_making_the_cli_delete_hint_a_ui_message(
        tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    marker = _mark(tmp_path, "default", owner="Lab Sandbox")
    for start in (False, True):
        result = daemon.attach(home, start=start)
        assert result["reason_code"] == "profile_runs_elsewhere" and result["endpoint"] is None
        assert result["profile"] == "default"
        assert result["plugin"] == "Lab Sandbox"
        assert str(marker) in result["detail"]
    marker.write_text("invalid")
    assert daemon.attach(home, start=True)["plugin"] is None
    assert not (tmp_path / "rpc").exists()
