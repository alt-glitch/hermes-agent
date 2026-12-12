"""A shared gateway uses its profile, and each client's choices stay on its own new session."""

import errno
import os
import shutil
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hermes.core.home import Home, ProfileId
from hermes.gateway import __main__ as gateway
from hermes.rpc.live.engine import AgentEngine
from hermes.rpc.methods import NewSession
from hermes.rpc.transport import daemon
from hermes.rpc.types import ModelChoice, SessionId
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state


def test_failed_gateway_start_reports_storage_exhaustion_without_log_contents(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs/rpc.log").write_text("unrelated stale failure. private ticket. ENOSPC")
    child = SimpleNamespace(poll=lambda: 120, returncode=120)
    with patch.object(daemon, "_spawn", return_value=child), patch.object(shutil, "disk_usage") as usage:
        usage.return_value.free = 0
        full = daemon.attach(home, start=True)
        usage.return_value.free = 1024
        ordinary = daemon.ensure(home)
        usage.side_effect = PermissionError
        unreadable = daemon.ensure(home)
    assert full["reason_code"] == "disk_full"
    assert "disk is full" in full["detail"]
    assert full["endpoint"] is None and full["state"] == "inaccessible"
    assert ordinary["reason_code"] == unreadable["reason_code"] == "exited"
    assert "private ticket" not in repr((full, ordinary, unreadable))


@pytest.mark.parametrize("failure", [errno.ENOSPC, errno.EDQUOT])
def test_endpoint_creation_without_space_returns_a_recoverable_verdict(tmp_path: Path, failure: int) -> None:
    home = Home.at(tmp_path)
    with patch.object(daemon, "_prepare_endpoint", side_effect=OSError(failure, "private details")):
        result = daemon.ensure(home)
    assert result["state"] == "inaccessible" and result["reason_code"] == "disk_full"
    assert "private details" not in result["detail"]


def test_client_cannot_set_shared_gateway_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    options = {
        "HERMES_MODEL": "client-model", "HERMES_INFERENCE_MODEL": "m", "HERMES_INFERENCE_PROVIDER": "custom",
        "HERMES_TUI_PROVIDER": "custom", "HERMES_TUI_TOOLSETS": "file", "HERMES_TUI_SKILLS": "notes",
        "HERMES_TUI_PASS_SESSION_ID": "1", "HERMES_TUI_IGNORE_RULES": "1", "HERMES_TUI_CHECKPOINTS": "1",
        "HERMES_TUI_YOLO": "1", "HERMES_TUI_ACCEPT_HOOKS": "1", "HERMES_TUI_MAX_TURNS": "4",
        "HERMES_TUI_RESUME": "other", "HERMES_TUI_RESUME_CWD": "/other",
        "HERMES_ACCEPT_HOOKS": "1", "HERMES_YOLO_MODE": "1", "HERMES_YOLO": "1", "HERMES_IGNORE_RULES": "1",
        "HERMES_CWD": "/client", "TERMINAL_CWD": "/client", "HERMES_KANBAN_BOARD": "private",
        "HERMES_TUI_CLIENT_ENV": "private", "OSC7577_TOKEN": "synthetic",
    }
    for key, value in options.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("HERMES_GATEWAY_LOCK_DIR", str(tmp_path / "locks"))
    home = Home.at(tmp_path)
    with patch.object(daemon.subprocess, "Popen") as spawn:
        daemon._spawn(home)
    child = spawn.call_args.kwargs["env"]
    assert set(options).isdisjoint(child.keys())
    assert child["HERMES_HOME"] == str(home.path)
    assert child["HERMES_GATEWAY_LOCK_DIR"] == str(tmp_path / "locks")
    assert child["PATH"] == os.environ["PATH"]
    assert {key: os.environ[key] for key in options} == options


def test_new_session_alone_gets_the_clients_model_directory_tools_and_consent(tmp_path: Path) -> None:
    home = Home.at(tmp_path)
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "config.yaml").write_text(
        "model:\n  provider: custom\n  default: shared\n  base_url: http://127.0.0.1:9/v1\n")
    launch = NewSession(source="tui", cwd=str(work), model=ModelChoice(provider="custom", model="client-model"),
                        toolsets=("todo",), ignore_rules=True, accept_hooks=True, yolo=True, max_turns=4)
    with closing(open_state(tmp_path)) as db, closing(AgentEngine(home, Catalog(db), environ={})) as engine:
        client, _ = engine._session(SessionId("client"), launch)
        other, _ = engine._session(SessionId("other"), NewSession(source="desktop"))
        assert client.session.route.model == "client-model" and other.session.route.model == "shared"
        assert client.session.cwd == work and other.session.cwd == tmp_path
        selected, default = client.session._setup.options, other.session._setup.options
        assert selected.toolsets == ("todo",) and selected.max_turns == 4
        assert selected.ignore_rules and selected.accept_hooks and selected.yolo
        assert default.toolsets is None and default.max_turns is None
        assert not default.ignore_rules and not default.accept_hooks and not default.yolo


@pytest.mark.parametrize("selected", ["default", "work"])
def test_ensure_launch_keeps_the_resolved_profile_even_when_sticky_changed(tmp_path: Path, selected: str) -> None:
    root = Home.at(tmp_path)
    other = root.store.home(ProfileId.parse("work"))
    other.path.mkdir(parents=True)
    (other.path / "config.yaml").write_text("gateway:\n  standalone: true\n")
    home = root if selected == "default" else other
    root.store.write_sticky(other.profile if selected == "default" else root.profile)
    with patch.object(daemon.subprocess, "Popen") as spawn:
        daemon._spawn(home)
    argv = spawn.call_args.args[0]
    assert argv[1:3] == ["-m", "hermes.gateway"]
    with patch.dict(os.environ, spawn.call_args.kwargs["env"], clear=True), \
            patch("hermes.gateway.process.serve.run", return_value=0) as run:
        assert gateway.main(argv[3:]) == 0
        assert run.call_args.args[0].path == home.path
        assert run.call_args.args[2].ensure is True
