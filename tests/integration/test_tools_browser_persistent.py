"""A consciously selected persistent browser, with a synthetic process and no real profile."""

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from tests.integration.test_tools_browser_exec import LEAN, _ctx
from tests.integration.test_tools_browser_lifecycle import _Child, _launch
from tests.integration.test_tools_browser_startup import _drive

from hermes.tools.browser import harness, local, session
from hermes.tools.browser.settings import Settings
from hermes.tools.exec.spawn import Child, Finished
from hermes.tools.registry.types import ToolContext


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    events: list[str] = []

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        events.append("launch")
        return _launch(argv, env, log, cwd)

    def stop(child: _Child) -> bool:
        events.append("stop")
        return True

    monkeypatch.setattr(local, "chromium_executable", lambda ctx, settings: "fake")
    monkeypatch.setattr(local, "_spawn_logged", start)
    monkeypatch.setattr(_Child, "kill", stop)
    monkeypatch.setattr(harness, "available", lambda: True)
    monkeypatch.setattr(harness, "execute", lambda *args: Finished(b"ok", b"", 0))
    monkeypatch.setattr(harness, "stop_daemon", lambda daemon: None)
    monkeypatch.setattr(session, "Supervisor", lambda *args: None)
    return events


@pytest.fixture
def profile(tmp_path: Path) -> Path:
    folder = tmp_path / "persistent"
    folder.mkdir()
    return folder


@pytest.fixture
def chats(tmp_path: Path, profile: Path) -> Iterator[tuple[ToolContext, ToolContext]]:
    def chat(name: str) -> ToolContext:
        root = tmp_path / name
        root.mkdir()
        return _ctx(root, LEAN + f"  user_data_dir: '{profile}'\n")

    first, second = chat("one"), chat("two")
    try:
        yield first, second
    finally:
        first.state.close()
        second.state.close()


def test_simultaneous_chats_hold_the_same_browser_until_the_last_release(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path,
) -> None:
    barrier = threading.Barrier(2)

    def drive(ctx: ToolContext) -> dict[str, object]:
        barrier.wait(timeout=5)
        return _drive(ctx)

    note = profile / "user-data"
    note.write_text("keep")
    with ThreadPoolExecutor(max_workers=2) as pool:
        answers = list(pool.map(drive, chats))
    assert events == ["launch"]
    assert all(result["success"] for result in answers)
    first, second = chats
    first.state.close()
    assert events == ["launch"]
    assert _drive(second)["success"]
    second.state.close()
    assert events == ["launch", "stop"]
    assert note.read_text() == "keep"
    assert not (profile / "DevToolsActivePort").exists()


@pytest.mark.parametrize("name", ["SingletonLock", "DevToolsActivePort"])
def test_existing_browser_state_is_not_removed_or_launched_over(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path, name: str,
) -> None:
    path = profile / name
    path.write_text("already owned")
    assert "error" in _drive(chats[0])
    assert not events and list(profile.iterdir()) == [path]
    assert path.read_text() == "already owned"


def test_replaced_port_file_blocks_reuse_and_survives_shutdown(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path, tmp_path: Path,
) -> None:
    first, second = chats
    assert _drive(first)["success"]
    path = profile / "DevToolsActivePort"
    path.rename(tmp_path / "retired")
    path.write_text("12345\n/devtools/browser/fixture\n")
    identity = path.stat()
    assert "error" in _drive(second)
    first.state.close()
    assert events == ["launch", "stop"]
    assert path.stat().st_ino == identity.st_ino and path.read_text() == "12345\n/devtools/browser/fixture\n"


@pytest.mark.platforms("posix")
def test_redirected_startup_log_prevents_launch(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path, tmp_path: Path,
) -> None:
    target = tmp_path / "unrelated"
    target.write_text("keep")
    (profile / "hermes-chromium.log").symlink_to(target)
    assert "error" in _drive(chats[0])
    assert not events and target.read_text() == "keep"


def test_a_substituted_file_is_not_adopted_during_publication(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ready = local._wait_for_chromium
    path = profile / "DevToolsActivePort"

    def swap(ctx: ToolContext, settings: Settings, child: Child, folder: Path, log: Path) -> local.DevToolsEndpoint:
        endpoint = ready(ctx, settings, child, folder, log)
        path.rename(tmp_path / "retired")
        path.write_text("12345\n/devtools/browser/fixture\n")
        return endpoint

    monkeypatch.setattr(local, "_wait_for_chromium", swap)
    assert "error" in _drive(chats[0])
    assert events == ["launch", "stop"] and path.read_text() == "12345\n/devtools/browser/fixture\n"


def test_a_changed_profile_setting_retires_the_previous_connection(
    events: list[str], chats: tuple[ToolContext, ToolContext], tmp_path: Path,
) -> None:
    from dataclasses import replace

    first, _ = chats
    assert _drive(first)["success"]
    new = tmp_path / "changed"
    updated = _ctx(tmp_path / "one", LEAN + f"  user_data_dir: '{new}'\n")
    assert _drive(replace(first, config=updated.config))["success"]
    assert events == ["launch", "stop", "launch"]
    assert (new / "DevToolsActivePort").exists()


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("owner", ["same", "other", "replaced"])
def test_shutdown_retires_only_its_own_exact_chromium_lock(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, owner: str,
) -> None:
    import socket

    from hermes.core.proc import ProcessId

    lock = profile / "SingletonLock"
    target = f"{socket.gethostname()}-1234" if owner != "other" else "another-host-1234"

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        lock.symlink_to(target)
        return _launch(argv, env, log, cwd)

    monkeypatch.setattr(local, "_spawn_logged", start)
    monkeypatch.setattr(_Child, "id", ProcessId(1234), raising=False)
    assert _drive(chats[0])["success"]
    if owner == "replaced":
        lock.rename(tmp_path / "retired-lock")
        lock.symlink_to(target)
    chats[0].state.close()
    assert events == ["stop"]
    assert lock.is_symlink() == (owner != "same")


def test_a_moved_selected_profile_does_not_open_its_replacement(
    events: list[str], chats: tuple[ToolContext, ToolContext], profile: Path, tmp_path: Path,
) -> None:
    first, _ = chats
    assert _drive(first)["success"]
    profile.rename(tmp_path / "retired")
    profile.mkdir()
    assert "error" in _drive(first)
    assert events == ["launch"]
    assert not list(profile.iterdir())
