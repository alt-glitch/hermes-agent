"""Only passive installation evidence from synthetic homes can affect a first-run offer."""

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.core import platform
from hermes.services.setup import install, locations, welcome


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(platform, "is_container", lambda: False)
    monkeypatch.setattr(platform, "os_family", lambda: "linux")
    monkeypatch.setattr(locations, "SYSTEM_UNITS", tmp_path / "system")
    monkeypatch.setattr(locations, "_registry_home", lambda: "")
    monkeypatch.setattr(welcome, "transport", lambda: pytest.fail("unexpected activation"))
    (tmp_path / "account").mkdir()
    (tmp_path / "fresh").mkdir()
    return {"HOME": str(tmp_path / "account"), "USERPROFILE": str(tmp_path / "account"),
            "PATH": str(tmp_path / "bin")}


@pytest.mark.parametrize("location", ["user", "xdg", "launcher"])
def test_install_outside_default_hermes_homes(
        location: str, tmp_path: Path, env: dict[str, str]) -> None:
    previous = tmp_path / "other user's local installation"
    previous.mkdir()
    if location == "launcher":
        launcher = tmp_path / "bin/hermes"
        launcher.parent.mkdir()
        launcher.write_text(f'#!/bin/sh\nexec "{previous}/tools/hermes/.venv/bin/python" -I -c "ignored"\n')
        launcher.chmod(0o755)
    else:
        config = Path(env["HOME"]) / ".config"
        if location == "xdg":
            config = tmp_path / "custom config"
            env["XDG_CONFIG_HOME"] = str(config)
        unit = config / "systemd/user/hermes-gateway-beta.service"
        unit.parent.mkdir(parents=True)
        unit.write_text(f'[Service]\nEnvironment="HERMES_HOME={previous}"\n')
    assert welcome.eligible(tmp_path / "fresh", env)
    data = b"onboarding:\n  run: false\n"
    (previous / "config.yaml").write_bytes(data)
    assert not welcome.eligible(tmp_path / "fresh", env)
    assert welcome.claim(tmp_path / "fresh", env) == welcome.UNAVAILABLE
    assert {p.name: p.read_bytes() for p in previous.iterdir()} == {"config.yaml": data}
    assert not install.markers(env)[0].exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink permissions")
def test_desktop_reservation_does_not_authorize_writing_through_a_shared_link(
        tmp_path: Path, env: dict[str, str]) -> None:
    marker = install.markers(env)[0]
    marker.parent.mkdir(parents=True)
    marker.write_text('{"trial":"reserved"}')
    home = tmp_path / "fresh"
    (home / "shared").symlink_to(tmp_path / "account", target_is_directory=True)
    assert not welcome.eligible(home, env)
    assert welcome.claim(home, env) == welcome.UNAVAILABLE
    assert marker.read_text() == '{"trial":"reserved"}'
    assert not (tmp_path / "account/nous_auth.json").exists()


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="systemd unit accounts")
def test_system_service_of_another_account_is_not_a_previous_install(tmp_path: Path, env: dict[str, str]) -> None:
    previous = tmp_path / "service"
    previous.mkdir()
    (previous / "config.yaml").write_text("model: {provider: openai}\n")
    unit = locations.SYSTEM_UNITS / "hermes-gateway.service"
    unit.parent.mkdir()
    uid = os.getuid()
    for account, eligible in [(f"User={uid + 1}", True), ("", uid != 0), (f"User={uid}", False)]:
        unit.write_text(f'[Service]\n{account}\nEnvironment="HERMES_HOME={previous}"\n')
        assert welcome.eligible(tmp_path / "fresh", env) is eligible


@pytest.mark.parametrize("location", ["startup", "registry", "plist", "shared"])
def test_legacy_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                      location: str, env: dict[str, str]) -> None:
    previous = tmp_path / "account" / "other & 方舟"
    previous.mkdir()
    if location == "plist":
        monkeypatch.setattr(platform, "os_family", lambda: "darwin")
        file = Path(env["HOME"]) / "Library/LaunchAgents/ai.hermes.gateway.local.plist"
        file.parent.mkdir(parents=True)
        file.write_text(f'<key>HERMES_HOME</key>\n<string>{str(previous).replace("&", "&amp;")}</string>')
    elif location == "shared":
        env["HERMES_SHARED_AUTH_DIR"] = "~/other & 方舟"
    else:
        monkeypatch.setattr(platform, "os_family", lambda: "win32")
        if location == "registry":
            monkeypatch.setattr(locations, "_registry_home", lambda: "%userprofile%/other & 方舟")
        else:
            env["APPDATA"] = str(tmp_path / "roaming")
            file = (Path(env["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Hermes_Gateway.vbs")
            file.parent.mkdir(parents=True)
            launcher = tmp_path / "gateway.vbs"
            file.write_text(f'Run "{launcher}"', encoding="utf-16")
            launcher.write_text(f'env.Item("HERMES_HOME") = "{previous}"', encoding="utf-16")
    assert welcome.eligible(tmp_path / "fresh", env)
    (previous / "nous_auth.json").write_text('{"auth_method":"anonymous","anon_token":"synthetic"}')
    assert not welcome.eligible(tmp_path / "fresh", env)


def test_privacy_protected_locations_are_never_opened(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    monkeypatch.setattr(platform, "os_family", lambda: "darwin")
    previous = Path(env["HOME"]) / "Documents" / "older"
    stat_path = Path.stat

    def guarded(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path.is_relative_to(previous.parent):
            pytest.fail("protected folder touched")
        return stat_path(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", guarded)
    assert not welcome.eligible(tmp_path / "fresh", {**env, "PATH": str(previous)})
    assert not welcome.eligible(tmp_path / "fresh", {**env, "HERMES_SHARED_AUTH_DIR": str(previous)})


def test_legacy_windows_launcher_paths_are_not_executed() -> None:
    interpreter = r"C:\Users\Test User\tools\hermes\python.exe"
    command = f'@echo off\r\r\n"{interpreter}" -I -c "echo" %*'.encode()
    assert locations._interpreter(Path("hermes.cmd"), command) == Path(interpreter)
    program = b"stub\0#!" + interpreter.encode() + b" -I\nPK\x03\x04"
    assert locations._interpreter(Path("hermes.exe"), program) == Path(interpreter)
