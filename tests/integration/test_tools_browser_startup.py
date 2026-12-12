"""Browser launch and teardown interleavings with no external processes, endpoints or accounts."""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from tests.integration.test_tools_browser_exec import LEAN, _ctx
from tests.integration.test_tools_browser_lifecycle import _Child, _launch

from hermes.tools.browser import browser_exec, cloud, harness, local, session
from hermes.tools.exec.spawn import Finished
from hermes.tools.registry.types import ToolContext


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[harness.Daemon]:
    calls: list[harness.Daemon] = []

    def execute(ctx: ToolContext, env: dict[str, str], *args: object) -> Finished:
        calls.append(harness.daemon_of(env))
        return Finished(b"done", b"", 0)

    monkeypatch.setattr(local, "chromium_executable", lambda ctx, settings: "fake")
    monkeypatch.setattr(local, "_spawn_logged", _launch)
    monkeypatch.setattr(harness, "available", lambda: True)
    monkeypatch.setattr(harness, "execute", execute)
    monkeypatch.setattr(harness, "stop_daemon", lambda daemon: None)
    monkeypatch.setattr(session, "Supervisor", lambda *args: None)
    return calls


def _drive(ctx: ToolContext) -> dict[str, object]:
    reply = browser_exec({"code": "print('test')"}, ctx)
    assert isinstance(reply, str)
    return json.loads(reply)


@pytest.mark.parametrize("persistent", [False, True])
def test_closing_during_startup_disposes_the_late_browser(
    calls: list[harness.Daemon], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, persistent: bool,
) -> None:
    ctx = _ctx(tmp_path, LEAN + ("  user_data_dir: ~/own-profile\n" if persistent else ""))
    state = session.of(ctx.state)
    stopped: list[_Child] = []

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        state.close()
        return _launch(argv, env, log, cwd)

    def kill(child: _Child) -> bool:
        stopped.append(child)
        return True

    monkeypatch.setattr(local, "_spawn_logged", start)
    monkeypatch.setattr(_Child, "kill", kill)
    try:
        assert "error" in _drive(ctx)
        assert len(stopped) == 1
        assert not calls and not state.sessions and not state.connection.daemons and state.connection.shared is None
    finally:
        ctx.state.close()


@pytest.mark.parametrize("response", ["success", "failure"])
def test_closed_cloud_request_neither_dispatches_nor_starts_a_local_fallback(
    calls: list[harness.Daemon], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, response: str,
) -> None:
    ctx = _ctx(tmp_path, LEAN + "  cloud_provider: browserbase\n",
               BROWSERBASE_API_KEY="example", BROWSERBASE_PROJECT_ID="project")
    state = session.of(ctx.state)
    released: list[str] = []
    local_launches: list[str] = []

    def create(*args: object) -> tuple[cloud.CloudSession, cloud.Release]:
        state.close()
        if response == "failure":
            raise cloud.CloudError("fixture refusal")
        made = cloud.CloudSession("browserbase", "fixture", "id", "ws://fake/devtools/browser/1", "name")
        return made, cloud.Release("DELETE", "https://example.invalid", {}, None)

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        local_launches.append(cwd)
        return _launch(argv, env, log, cwd)

    monkeypatch.setattr(cloud, "create", create)
    monkeypatch.setattr(cloud, "release", lambda http, release, made: released.append(made.session_id))
    monkeypatch.setattr(local, "_spawn_logged", start)
    try:
        assert "error" in _drive(ctx)
        assert not calls and not local_launches and not state.sessions
        assert released == (["id"] if response == "success" else [])
    finally:
        ctx.state.close()


def test_concurrent_calls_share_one_launch(
    calls: list[harness.Daemon], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _ctx(tmp_path)
    started, proceed = threading.Event(), threading.Event()
    launches: list[str] = []

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        launches.append(cwd)
        started.set()
        assert proceed.wait(5)
        return _launch(argv, env, log, cwd)

    monkeypatch.setattr(local, "_spawn_logged", start)
    barrier = threading.Barrier(2)
    original = harness.environ

    def ready(ctx: ToolContext, **kwargs: str) -> dict[str, str]:
        env = original(ctx, **kwargs)
        barrier.wait(timeout=5)
        return env

    monkeypatch.setattr(harness, "environ", ready)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(_drive, ctx) for _ in range(2)]
            assert started.wait(5)
            proceed.set()
            assert all(f.result()["success"] for f in results)
        assert len(launches) == 1
        assert len(calls) == 2 and calls[0] == calls[1]
    finally:
        ctx.state.close()


def test_late_cleanup_cannot_stop_a_replacement_session(
    calls: list[harness.Daemon], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _ctx(tmp_path)
    state = session.of(ctx.state)
    assert _drive(ctx)["success"]
    old = state.sessions[ctx.session_id]
    replacement = session.Session(old.key, session.Kind.OVERRIDE, "new", old.turn)
    monkeypatch.setattr(harness, "stop_daemon", lambda daemon: state.sessions.update({old.key: replacement}))
    try:
        state.close()
        assert state.sessions.get(old.key) is replacement
        assert old.local is not None and not old.local.log.parent.exists()
    finally:
        ctx.state.close()


def test_harness_daemon_is_not_shared_by_two_conversations_or_a_reconnected_endpoint(
    calls: list[harness.Daemon], tmp_path: Path,
) -> None:
    first = _ctx(tmp_path, BU_CDP_WS="ws://fake/devtools/browser/1")
    second = _ctx(tmp_path, BU_CDP_WS="ws://fake/devtools/browser/2")
    try:
        assert _drive(first)["success"] and _drive(second)["success"]
        session.disconnect(first.state)
        assert _drive(first)["success"]
        assert len(set(calls)) == 3
    finally:
        first.state.close()
        second.state.close()


def test_detaching_during_supervisor_start_stops_it_before_dispatch(
    calls: list[harness.Daemon], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _ctx(tmp_path)
    state = session.of(ctx.state)
    stopped: list[str] = []

    class Observer:
        def __init__(self, url: str, *args: object) -> None:
            self.url = url
            session.disconnect(ctx.state)

        def stop(self) -> None:
            stopped.append(self.url)

    monkeypatch.setattr(session, "Supervisor", Observer)
    try:
        assert "error" in _drive(ctx)
        assert stopped == ["ws://127.0.0.1:12345/devtools/browser/fixture"]
        assert state.supervisor is None and not calls
    finally:
        ctx.state.close()


@pytest.mark.parametrize("persistent", [False, True])
def test_a_profile_handoff_after_spawn_never_publishes_the_new_process(
    calls: list[harness.Daemon], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, persistent: bool,
) -> None:
    from hermes.core.profiles.ownership import ProfileOwner
    from hermes.model import Cancelled

    ctx = _ctx(tmp_path, LEAN + ("  user_data_dir: ~/profile\n" if persistent else ""))
    ctx.state.profile_owner = ProfileOwner.bind(ctx.home.path)
    state = session.of(ctx.state)
    stopped: list[_Child] = []

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        (ctx.home.mkdir("profiles_run_elsewhere") / "default.json").write_text("{}")
        return _launch(argv, env, log, cwd)

    def kill(child: _Child) -> bool:
        stopped.append(child)
        return True

    monkeypatch.setattr(local, "_spawn_logged", start)
    monkeypatch.setattr(_Child, "kill", kill)
    try:
        with pytest.raises(Cancelled, match="runs elsewhere"):
            _drive(ctx)
        assert len(stopped) == 1
        assert not state.sessions and state.connection.shared is None and not calls
    finally:
        ctx.state.close()
