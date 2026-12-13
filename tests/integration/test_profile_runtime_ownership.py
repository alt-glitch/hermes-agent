"""Handing a profile to a plugin suspends work here until its marker disappears."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_profile_ownership import _mark

from hermes.agent import EndReason, Event, Session, ToolFinished, ToolStarted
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


def _exchange(home: Path, retired: Path) -> None:
    subprocess.run([sys.executable, "-c",
                    "import os,sys; os.rename(sys.argv[1],sys.argv[2]); os.mkdir(sys.argv[1])",
                    str(home), str(retired)], check=True)


@pytest.mark.skipif(sys.platform == "win32", reason="renames a folder containing open SQLite files")
@pytest.mark.parametrize("operation", ["turn", "compact", "title", "skills", "screen"])
def test_live_session_does_not_follow_a_replaced_folder(tmp_path: Path, operation: str) -> None:
    from hermes.tools.desktop.screen import DisplayError, agent_action

    with (provider(tmp_path, [{"text": "one"}, {"text": "never"}]) as (home, env, log),
          Session.open(home, environ=env, cwd=tmp_path / "work") as session):
        assert session.run_turn("first").text == "one"
        ctx = session.skill_context()
        before = bodies(log)
        retired = tmp_path / "retired"
        _exchange(home.path, retired)
        try:
            if operation == "screen":
                with pytest.raises(DisplayError, match="profile folder changed"), agent_action(ctx, "computer_use"):
                    pytest.fail("a stale session was admitted to Screen")
            else:
                with pytest.raises(ownership.RunsElsewhere, match="profile folder changed"):
                    if operation == "turn":
                        session.run_turn("never send this")
                    elif operation == "compact":
                        session.compact()
                    elif operation == "title":
                        session.title("never send this")
                    else:
                        session.skill_context()
            assert bodies(log) == before
            assert not list(home.path.iterdir())
        finally:
            home.path.rename(tmp_path / "replacement")
            retired.rename(home.path)


@pytest.mark.skipif(sys.platform == "win32", reason="renames a folder containing open SQLite files")
@pytest.mark.parametrize("resume", [False, True])
def test_profile_replaced_while_opening_the_store(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool) -> None:
    from hermes.agent import session as live
    from hermes.agent import setup
    from hermes.store import open_state

    with provider(tmp_path, [{"text": "one"}]) as (home, env, log):
        with Session.open(home, environ=env, cwd=tmp_path / "work") as session:
            assert session.run_turn("first").text == "one"
        before = bodies(log)

        def exchange(path: Path):
            db = open_state(path)
            _exchange(path, tmp_path / "retired")
            return db

        monkeypatch.setattr(live if resume else setup, "open_state", exchange)
        with pytest.raises(ownership.RunsElsewhere, match="profile folder changed"):
            if resume:
                Session.resume(home, session.id, environ=env).close()
            else:
                Session.open(home, environ=env, cwd=tmp_path / "work").close()
        assert bodies(log) == before
        assert not list(home.path.iterdir())


@pytest.mark.parametrize("boundary", [ToolStarted, ToolFinished])
def test_handoff_mid_turn_blocks_the_next_dispatch_and_keeps_history(
        tmp_path: Path, boundary: type[ToolStarted | ToolFinished]) -> None:
    work = tmp_path / "work"
    target = work / "result.txt"
    write = {"name": "write_file", "arguments": {"path": str(target), "content": "written"}}
    steps = [{"text": "first"}, {"tool_calls": [write]}, {"text": "after release"}]
    with (provider(tmp_path, steps) as (home, env, log),
          Session.open(home, environ=env, cwd=work) as session):
        assert session.run_turn("hello").text == "first"
        markers: list[Path] = []

        def transfer(event: Event) -> None:
            if isinstance(event, boundary):
                markers.append(_mark(home.path, "default"))

        result = session.run_turn("write it", transfer)
        assert len(markers) == 1
        assert target.exists() is (boundary is ToolFinished)
        assert len(bodies(log)) == 2
        assert result.reason is EndReason.INTERRUPTED and "runs elsewhere" in result.error
        markers[0].rename(tmp_path / "released")
        assert session.run_turn("continue").text == "after release"
        messages = bodies(log)[-1]["messages"]
        assert [row["content"] for row in messages if row["role"] == "user"] == ["hello", "write it", "continue"]
        assert sum(row["role"] == "tool" for row in messages) == 1


@pytest.mark.parametrize("boundary", ["retry", "probe", "rotate"])
def test_a_profile_handoff_stops_recovery_before_the_next_outbound_call(
        tmp_path: Path, boundary: str) -> None:
    from hermes.model import ModelError
    from hermes.model.errors import classify
    from hermes.model.types import AssistantTurn, Finish, Route

    with provider(tmp_path, []) as (home, env, _log):
        if boundary == "rotate":
            (home.path / "config.yaml").write_text("model:\n  provider: anthropic\n  default: claude-sonnet-4-6\n")
            env.update(ANTHROPIC_API_KEY="sk-ant-api03-one", ANTHROPIC_API_KEY_2="sk-ant-api03-two")
            env["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:9"
        sent: list[str] = []
        markers: list[Path] = []
        auth = home.path / "auth.json"
        at_dispatch: list[bytes | None] = []

        def credentials() -> bytes | None:
            return auth.read_bytes() if auth.exists() else None

        def send(route: Route, *args: object, **kwargs: object) -> AssistantTurn:
            at_dispatch.append(credentials())
            sent.append(route.model)
            if len(sent) == 1:
                if boundary == "retry":
                    raise ModelError(classify(408, "timeout"))
                markers.append(_mark(home.path, "default"))
                if boundary == "probe":
                    raise ModelError(classify(500, "internal server error"))
                raise ModelError(classify(429, "usage limit reached"))
            return AssistantTurn("after release", (), Finish.STOP)

        def wait(_cancel: object, delay: float) -> bool:
            assert boundary == "retry" and delay > 0
            markers.append(_mark(home.path, "default"))
            return False

        with Session.open(home, environ=env, cwd=tmp_path / "work") as session:
            session._caller.send = send
            session._caller.wait = wait
            before = credentials()
            already_marked = _mark(home.path, "default")
            with pytest.raises(ownership.RunsElsewhere):
                session.run_turn("never send this")
            assert not sent and credentials() == before
            already_marked.rename(tmp_path / "first-release")
            interrupted = session.run_turn("interrupted")
            assert len(sent) == 1 and len(markers) == 1
            assert interrupted.reason is EndReason.INTERRUPTED and "runs elsewhere" in interrupted.error
            dispatched, = at_dispatch
            if boundary == "rotate":
                # As on main, concurrent sessions must see this pick before
                # dispatch. Only that reservation precedes the handoff.
                assert before is not None and dispatched is not None
                expected = json.loads(before)
                actual = json.loads(dispatched)
                selected, other = expected["credential_pool"]["anthropic"]
                assert selected["source"] == "env:ANTHROPIC_API_KEY" and other["request_count"] == 0
                selected["request_count"] += 1
                selected["row_version"] = selected.get("row_version", 0) + 1
                assert datetime.fromisoformat(actual["updated_at"]) >= datetime.fromisoformat(expected["updated_at"])
                expected["updated_at"] = actual["updated_at"]
                assert actual == expected
            else:
                assert dispatched == before
            assert credentials() == dispatched
            markers[0].rename(tmp_path / "released")
            assert session.run_turn("continue").text == "after release"
            assert len(sent) == 2
