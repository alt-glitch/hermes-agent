"""Support reports must work while the gateway is running, even without a PID."""

import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core import platform, proc
from hermes.core.home import Home
from hermes.gateway.service import systemd


def _report(home: Path, env: dict[str, str], *args: str) -> str:
    done = subprocess.run([str(Path(sys.executable).with_name("hermes")), *args],
                          env={"HERMES_HOME": str(home), "HOME": str(home.parent), "TERM": "dumb",
                               "PATH": "", "HTTPS_PROXY": "http://127.0.0.1:9", **env},
                          cwd=home.parent, stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=20)
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_dump_uses_the_live_owner_and_ignores_stale_records(tmp_path: Path) -> None:
    home = tmp_path / "h"
    home.mkdir()
    mode = "launchd" if sys.platform == "darwin" else "manual process"
    if sys.platform.startswith("linux") and platform.is_container():
        mode = "docker (foreground)"
    child = home / "profiles" / "lab"
    child.mkdir(parents=True)
    (home / "gateway_state.json").write_text('{"served_profiles":["default","lab"]}')
    lease = proc.acquire(home / "gateway.lock")
    assert isinstance(lease, proc.Lease)
    with lease:
        pid = lease.record.owner.pid
        assert f"gateway:            running ({mode}, pid {pid})" in _report(home, {}, "dump")
        assert f"gateway:            running (via the default-profile multiplexer, pid {pid})" in _report(
            child, {}, "dump")
    for profile in (home, child):
        assert f"gateway:            stopped ({mode})" in _report(profile, {}, "dump")


@pytest.mark.skipif(sys.platform != "linux" or platform.is_container(), reason="Linux login manager")
@pytest.mark.parametrize("active,held", [(True, False), (False, True), (False, False), (True, True)])
def test_gateway_reports_distinguish_a_live_service_from_a_manual_gateway(
        tmp_path: Path, active: bool, held: bool) -> None:
    home = tmp_path / "h"
    home.mkdir()
    env = {"HOME": str(tmp_path), "PATH": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    unit = systemd.unit_path(Home.at(home), env)
    unit.parent.mkdir(parents=True)
    unit.touch()
    tool = tmp_path / "systemctl"
    tool.write_text('#!/bin/sh\nif [ "$*" = is-system-running ]; then echo degraded; exit 0; fi\n'
                    'echo "$*" >> calls\n' + f'exit {0 if active else 3}\n')
    tool.chmod(0o755)
    (home / ".env").write_text(f"PATH={home}\n")
    other = home / "systemctl"
    other.write_text("#!/bin/sh\necho wrong >> calls\n")
    other.chmod(0o755)

    lease = proc.acquire(home / "gateway.lock")
    assert isinstance(lease, proc.Lease)
    with lease:
        if not held:
            lease.release()
        summary = _report(home, env, "dump")
        brief = _report(home, env, "status")
        detail = _report(home, env, "status", "--full")
    pid = lease.record.owner.pid
    state = "running" if active or held else "stopped"
    mode = "manual" if held and not active else "systemd (user)"
    suffix = f", pid {pid}" if held else ""
    assert f"gateway:            {state} ({mode}{suffix})" in summary
    assert f"Gateway:      {'✓' if active or held else '✗'} {state}" in brief
    assert f"Status:       {'✓' if active or held else '✗'} {state}" in detail
    assert "Manager:      systemd (user)" in detail
    assert ("PID(s):" in detail) is held
    assert ("installed but not managing the current running gateway" in detail) is (held and not active)
    assert ("installed but stopped" in detail) is (not held and not active)
    assert (tmp_path / "calls").read_text().splitlines() == [f"--user is-active --quiet {unit.stem}"] * 3


def test_gateway_reports_do_not_publish_a_linked_or_malformed_roster(tmp_path: Path) -> None:
    from hermes.gateway import ondemand

    home = tmp_path / "h"
    home.mkdir()
    roster = home / "gateway_state.json"
    elsewhere = tmp_path / "records"
    elsewhere.write_text('{"served_profiles":["private"]}')
    roster.symlink_to(elsewhere)
    lease = proc.acquire(home / "gateway.lock")
    assert isinstance(lease, proc.Lease)
    with lease:
        view = ondemand.observe(Home.at(home), {"PATH": "", "HOME": str(tmp_path)})
        assert view.running and view.pid == lease.record.owner.pid and not view.served
        roster.unlink()
        roster.write_text('{"served_profiles":["default",null,"../other","lab","lab","bad\\nline"]}')
        view = ondemand.observe(Home.at(home), {"PATH": "", "HOME": str(tmp_path)})
        assert view.served == ("lab",)


@pytest.mark.skipif(sys.platform != "linux" or platform.is_container(), reason="Linux login manager")
@pytest.mark.parametrize("failure", ["error", "timeout"])
def test_supervisor_failure_rechecks_the_lease_without_claiming_stopped(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    from hermes.gateway import ondemand

    home = Home.at(tmp_path / "h")
    home.path.mkdir()
    env = {"HOME": str(tmp_path), "PATH": str(tmp_path)}
    unit = systemd.unit_path(home, env)
    unit.parent.mkdir(parents=True)
    unit.touch()
    monkeypatch.setattr(ondemand, "systemd_available", lambda _: True)
    lease = proc.acquire(home.path / "gateway.lock")
    assert isinstance(lease, proc.Lease)

    def unavailable(*args, timeout, **kwargs):
        assert timeout == 5
        lease.release()
        if failure == "timeout":
            raise subprocess.TimeoutExpired("systemctl", timeout)
        return subprocess.CompletedProcess(args, 1, "", "manager unavailable")

    monkeypatch.setattr(systemd, "systemctl", unavailable)
    with lease:
        view = ondemand.observe(home, env)
        assert view.pid is None and view.description == "unknown" and not view.manual


@pytest.mark.skipif(sys.platform != "linux" or platform.is_container(), reason="Linux login manager")
def test_report_probes_only_the_profile_unit_and_prefers_user_scope(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.gateway import ondemand

    home = Home.at(tmp_path / "h")
    home.path.mkdir()
    env = {"HOME": str(tmp_path), "PATH": str(tmp_path)}
    monkeypatch.setattr(ondemand, "systemd_available", lambda _: True)
    monkeypatch.setattr(ondemand, "SYSTEM_UNITS", tmp_path)
    user = systemd.unit_path(home, env)
    tool = tmp_path / "systemctl"
    tool.write_text('#!/bin/sh\necho "$*" >> "$HOME/calls"\n')
    tool.chmod(0o755)
    (tmp_path / "hermes-gateway-other.service").touch()
    assert not ondemand.observe(home, env).running
    (tmp_path / user.name).touch()
    assert ondemand.observe(home, env).manager == "systemd (system)"
    user.parent.mkdir(parents=True)
    user.touch()
    assert ondemand.observe(home, env).manager == "systemd (user)"
    assert (tmp_path / "calls").read_text().splitlines() == [
        f"--system is-active --quiet {user.stem}", f"--user is-active --quiet {user.stem}",
    ]
