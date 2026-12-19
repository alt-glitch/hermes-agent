"""The image reconstructs the ephemeral s6 service tree from the volume as hermes."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="s6-overlay on Linux")
DOCKER = Path(__file__).resolve().parents[2] / "packaging/docker"


def _state(home: Path, state: str, **extra: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").touch()
    (home / "gateway_state.json").write_text(json.dumps({"gateway_state": state, **extra}))


def _start(tmp: Path, *args: str) -> Path:
    commands = tmp / "commands"
    commands.mkdir()
    for name, line in (("hermes", 'echo "$@"'), ("id", "echo 10000")):
        command = commands / name
        command.write_text("#!/bin/sh\n" + line + "\n")
        command.chmod(0o755)
    scan = tmp / "run"
    scan.mkdir()
    startup = tmp / "startup.py"
    startup.write_text((DOCKER / "startup.py").read_text().replace("/run/hermes-service", str(scan)))
    script = (DOCKER / "main.sh").read_text().replace("/usr/bin/id", str(commands / "id"))
    script = script.replace("/opt/hermes/store/python-*/bin/python3", sys.executable)
    script = script.replace("/opt/hermes/docker/startup.py", str(startup))
    env = {"HERMES_HOME": str(tmp / "data"), "PATH": f"{commands}:/usr/bin:/bin", "HERMES_S6_BOOT": "1"}
    result = subprocess.run(["/bin/sh", "-c", script, "image", *args], env=env, cwd=tmp,
                            timeout=8, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == " ".join(args)
    return scan


def test_boot_registers_a_stopped_root_without_changing_its_intent(tmp_path: Path) -> None:
    home = tmp_path / "data"
    home.mkdir()
    scan = _start(tmp_path, "--version")
    assert (scan / "gateway-default/down").is_file()
    assert not (home / "gateway_state.json").exists()


@pytest.mark.parametrize("prior", ["running", "draining", "degraded"])
def test_legacy_named_intent_starts_only_the_shared_gateway(tmp_path: Path, prior: str) -> None:
    home = tmp_path / "data"
    _state(home, "stopped")
    _state(home / "profiles/dev", prior)
    _state(home / "profiles/debug", "stopped")
    scan = _start(tmp_path, "--version")
    root = scan / "gateway-default"
    assert (root / "run").stat().st_mode & 0o111
    assert not (root / "down").exists()
    assert (scan / "gateway-dev/down").is_file()
    assert (scan / "gateway-debug/down").is_file()
    for code, expected in [(0, 125), (78, 125), (1, 0), (75, 0)]:
        assert subprocess.run(["/bin/sh", str(root / "finish"), str(code)]).returncode == expected


def test_explicit_stop_remote_ownership_and_tombstone_outweigh_stale_state(tmp_path: Path) -> None:
    home = tmp_path / "data"
    _state(home, "running", desired_state="stopped")
    _state(home / "profiles/remote", "running")
    _state(home / "profiles/gone", "running")
    (home / "profiles_run_elsewhere").mkdir()
    (home / "profiles_run_elsewhere/remote.json").write_text("{}")
    (home / "profiles/.deleted").mkdir()
    (home / "profiles/.deleted/gone").write_text("deleted\n")
    scan = _start(tmp_path, "--version")
    assert (scan / "gateway-default/down").is_file()
    assert not (scan / "gateway-remote").exists()
    assert not (scan / "gateway-gone").exists()


@pytest.mark.parametrize("foreground", ["default", "work"])
def test_foreground_owner_stays_down_and_the_other_standalone_can_start(tmp_path: Path, foreground: str) -> None:
    home = tmp_path / "data"
    _state(home, "running")
    profile = home / "profiles/work"
    _state(profile, "starting", desired_state="running")
    (profile / "config.yaml").write_text("gateway:\n  standalone: true\n")
    scan = _start(tmp_path, "-p", foreground, "gateway", "run", "--no-supervise")
    for name in ("default", "work"):
        slot = scan / f"gateway-{name}"
        assert (slot / "run").is_file()
        assert (slot / "down").exists() == (name == foreground)


def test_cli_reaches_the_supervised_service_and_recovers_a_missing_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from hermes.core.home import Home
    from hermes.gateway import commands
    from hermes.gateway.service import s6

    root = tmp_path / "data"
    root.mkdir()
    scan = _start(tmp_path, "--version")
    tools = _manager(tmp_path, scan, monkeypatch)
    ctx = SimpleNamespace(home=Home.at(root), environ={"HOME": str(tmp_path), "PATH": ""},
                          args=SimpleNamespace())
    assert commands.start(ctx) == 0
    (tools / "pid").write_text("123")
    assert commands.restart(ctx) == 0
    _state(root, "running")
    assert commands.stop(ctx) == 0
    assert (scan / "gateway-default/down").exists()
    state = json.loads((root / "gateway_state.json").read_text())
    assert state["desired_state"] == "stopped"
    assert state["gateway_state"] == "stopped"
    (tools / "pid").write_text("-1")
    assert commands.restart(ctx) == 0

    _state(root / "profiles/solo", "stopped")
    (root / "profiles/solo/config.yaml").write_text("gateway:\n  standalone: true\n")
    ctx.home = Home.at(root / "profiles/solo")
    assert commands.start(ctx) == 0
    assert (scan / "gateway-solo/run").exists()
    assert not (scan / "gateway-solo/down").exists()
    assert scan == s6.SCANDIR
    assert (tools / "events").read_text().splitlines() == [
        f"-u {scan}/gateway-default", f"-t {scan}/gateway-default", f"-d {scan}/gateway-default",
        f"-D -t 10000 {scan}/gateway-default", f"-u {scan}/gateway-default",
        f"-a {scan}", f"-u {scan}/gateway-solo",
    ]


def _manager(tmp: Path, scan: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    import os

    from hermes.gateway.service import s6

    tools = tmp / "commands"
    for name in ("s6-svc", "s6-svscanctl", "s6-svstat", "s6-svwait", "s6-svok"):
        command = tools / name
        script = {"s6-svstat": 'cat "${0%/*}/pid"', "s6-svok": "exit 0"}.get(name, 'echo "$*" >> "${0%/*}/events"')
        command.write_text(f"#!/bin/sh\n{script}\n")
        command.chmod(0o755)
    (scan / ".s6-svscan").mkdir()
    os.mkfifo(scan / ".s6-svscan/control")
    monkeypatch.setattr(s6, "SCANDIR", scan)
    monkeypatch.setattr(s6, "BIN", tools)
    return tools


def test_linked_stop_marker_cannot_overwrite_configuration(tmp_path: Path) -> None:
    from hermes.core.home import Home
    from hermes.gateway.process.serve import PLANNED_STOP, planned_stop

    config = tmp_path / "config.yaml"
    config.write_text("keep")
    (tmp_path / PLANNED_STOP).symlink_to(config)
    with pytest.raises(OSError):
        planned_stop(Home.at(tmp_path), 123)
    assert config.read_text() == "keep"


def test_stop_timeout_cannot_claim_a_running_gateway_is_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core.home import Home
    from hermes.gateway.service import s6

    home = tmp_path / "data"
    _state(home, "running")
    scan = _start(tmp_path, "--version")
    tools = _manager(tmp_path, scan, monkeypatch)
    (tools / "pid").write_text("-1")
    (tools / "s6-svwait").write_text("#!/bin/sh\nexit 99\n")
    assert s6.control(Home.at(home), "stop") == 1
    assert not (scan / "gateway-default/down").exists()
    assert json.loads((home / "gateway_state.json").read_text()) == {"gateway_state": "running"}


def test_another_root_and_a_marked_profile_cannot_drive_the_scanner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.core.home import Home
    from hermes.gateway.service import s6

    home = tmp_path / "data"
    home.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    scan = _start(tmp_path, "--version")
    tools = _manager(tmp_path, scan, monkeypatch)
    assert not s6.managed(Home.at(other))
    assert s6.control(Home.at(other), "start") == 1
    (home / "profiles_run_elsewhere").mkdir()
    (home / "profiles_run_elsewhere/default.json").write_text("{}")
    assert s6.control(Home.at(home), "start") == 1
    assert not (tools / "events").exists()


def test_foreground_opt_out_never_enables_a_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from hermes.core.home import Home
    from hermes.gateway import commands
    from hermes.gateway.process import serve

    home = tmp_path / "data"
    home.mkdir()
    scan = _start(tmp_path, "gateway", "run", "--no-supervise")
    tools = _manager(tmp_path, scan, monkeypatch)
    monkeypatch.setattr(serve, "run", lambda *_args, **_kwargs: 75)
    monkeypatch.setattr("os.execl", lambda *_args: pytest.fail("a foreground invocation cannot be parked"))
    for env, args in [({}, {"no_supervise": True}), ({"HERMES_GATEWAY_NO_SUPERVISE": "1"}, {}),
                      ({"HERMES_S6_SUPERVISED_CHILD": "1"}, {}), ({}, {"force": True})]:
        ctx = SimpleNamespace(home=Home.at(home), environ=env, args=SimpleNamespace(**args))
        assert commands.run(ctx) == 75
    assert not (tools / "events").exists()
    assert not (home / "gateway_state.json").exists()


def test_named_force_is_limited_to_the_explicit_service_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from hermes.core.home import Home
    from hermes.gateway import commands

    home = tmp_path / "data/profiles/work"
    _state(home, "stopped")
    scan = _start(tmp_path, "--version")
    tools = _manager(tmp_path, scan, monkeypatch)
    ctx = SimpleNamespace(home=Home.at(home), environ={}, args=SimpleNamespace(force=True))
    run = scan / "gateway-work/run"
    assert commands.start(ctx) == 0
    assert "--force" in run.read_text()
    assert "--force" not in (scan / "gateway-default/run").read_text()
    (tools / "pid").write_text("-1")
    ctx.args.force = False
    assert commands.stop(ctx) == 0
    assert "--force" not in run.read_text()
    assert commands.start(ctx) == 78


def test_supervised_gateway_can_be_running_without_a_scannable_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from hermes.cli.argv import scan
    from hermes.cli.commands.dump import _gateway
    from hermes.cli.context import Context
    from hermes.core import platform
    from hermes.core.home import Home

    home = tmp_path / "data"
    _state(home, "running")
    scan_dir = _start(tmp_path, "--version")
    tools = _manager(tmp_path, scan_dir, monkeypatch)
    monkeypatch.setattr(platform, "is_container", lambda: True)
    ctx = Context(scan(["dump"]), Home.at(home), {"HOME": str(tmp_path), "PATH": ""}, SimpleNamespace())
    (tools / "pid").write_text("2718")
    assert _gateway(ctx) == "running (s6 (container supervisor))"
    (tools / "pid").write_text("-1")
    assert _gateway(ctx) == "stopped (s6 (container supervisor))"
    (scan_dir / ".root").write_text(str(tmp_path / "unrelated"))
    assert _gateway(ctx) == "stopped (docker (foreground))"
    assert not (tools / "events").exists()
