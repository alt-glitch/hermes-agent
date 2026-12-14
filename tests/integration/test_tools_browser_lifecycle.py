"""Isolated Chromium launch and ownership checks. No browser or network required."""

from pathlib import Path

import pytest
from tests.integration.test_tools_browser_exec import _ctx

from hermes.model.cancel import Stop
from hermes.tools.browser import local, settings
from hermes.tools.registry.types import ToolContext


class _Child:
    def poll(self) -> int | None:
        return None

    def kill(self) -> bool:
        return True

    def close(self) -> None:
        pass


def _launch(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
    Path(cwd, "DevToolsActivePort").write_text("12345\n/devtools/browser/fixture\n")
    return _Child()


@pytest.fixture
def browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ToolContext:
    monkeypatch.setattr(local, "chromium_executable", lambda ctx, settings: "fake")
    monkeypatch.setattr(local, "_spawn_logged", _launch)
    return _ctx(tmp_path)


def test_two_chats_can_use_the_same_session_name(browser: ToolContext) -> None:
    config = settings.read(browser)
    first = local.launch_chromium(browser, config, "named")
    note = first.log.parent / "first"
    note.touch()
    second = local.launch_chromium(browser, config, "named")
    assert first.log.parent != second.log.parent
    second.stop()
    assert not second.log.parent.exists()
    assert note.exists()
    first.stop()
    assert not first.log.parent.exists()


def test_closing_an_old_browser_preserves_a_replacement_folder(browser: ToolContext, tmp_path: Path) -> None:
    first = local.launch_chromium(browser, settings.read(browser), "named")
    folder = first.log.parent
    folder.rename(tmp_path / "retired")
    folder.mkdir()
    note = folder / "replacement"
    note.touch()
    first.stop()
    assert note.exists()


def test_failed_spawn_does_not_leave_a_temporary_profile(browser: ToolContext, monkeypatch: pytest.MonkeyPatch) -> None:
    profiles: list[Path] = []

    def fail(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        profiles.append(Path(cwd))
        raise OSError("cannot start")

    monkeypatch.setattr(local, "_spawn_logged", fail)
    with pytest.raises(local.LaunchError, match="cannot start"):
        local.launch_chromium(browser, settings.read(browser), "named")
    assert len(profiles) == 1
    assert not profiles[0].exists()


@pytest.mark.parametrize("data", [
    b"0\n/devtools/browser/id",
    b"65536\n/devtools/browser/id",
    b"42\n/devtools/browser/",
    b"42\n/devtools/browser/name\n" + b"X" * 8192,
    b"42\n/devtools/browser/\xff",
])
def test_invalid_startup_file_is_not_an_endpoint(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "DevToolsActivePort").write_bytes(data)
    assert local._devtools(tmp_path) is None


@pytest.mark.platforms("posix")
def test_endpoint_is_read_from_the_browser_folder_itself(tmp_path: Path) -> None:
    target = tmp_path / "other"
    target.write_text("12345\n/devtools/browser/another")
    (tmp_path / "DevToolsActivePort").symlink_to(target)
    assert local._devtools(tmp_path) is None


def test_still_running_browser_keeps_its_profile(browser: ToolContext, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_Child, "kill", lambda self: False)
    handle = local.launch_chromium(browser, settings.read(browser), "named")
    handle.stop()
    assert handle.log.parent.is_dir()


@pytest.mark.parametrize("exited", [False, True])
def test_endpoint_does_not_mask_exit_or_cancellation(
    browser: ToolContext, monkeypatch: pytest.MonkeyPatch, exited: bool,
) -> None:
    killed: list[_Child] = []

    def start(argv: list[str], env: dict[str, str], log: Path, cwd: str) -> _Child:
        if not exited:
            browser.cancel.set(Stop("ended"))
        return _launch(argv, env, log, cwd)

    def kill(child: _Child) -> bool:
        killed.append(child)
        return True

    monkeypatch.setattr(_Child, "kill", kill)
    monkeypatch.setattr(local, "_spawn_logged", start)
    if exited:
        monkeypatch.setattr(_Child, "poll", lambda self: 1)
    with pytest.raises(local.LaunchError, match="code 1" if exited else "cancel"):
        local.launch_chromium(browser, settings.read(browser), "named")
    assert len(killed) == 1
    assert not list(browser.home.mkdir("cache", "browser", "chromium").iterdir())
