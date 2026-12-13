"""The Docker image as users run it: `packaging/docker/build.sh HEAD <tag>`, then `docker run` with a
bind-mounted home, through the image's real entrypoint (s6-overlay `/init`, or the direct path under
another init). Mirrors what `main`'s tests/docker suite holds the published image to: the command
dispatch, the exit code, the UID remap that keeps files on the volume the host user's, the `--user`
refusal, `hermes update` refused with the image's message, and a gateway whose `/health` answers again
after `docker restart` with its home intact.

Opt-in: `HERMES_TEST_IMAGE=<tag>` names an image built from the revision under test (and docker on PATH).
"""

import os
import selectors
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

IMAGE = os.environ.get("HERMES_TEST_IMAGE", "")
pytestmark = [
    pytest.mark.platforms("linux"),
    pytest.mark.skipif(not IMAGE or shutil.which("docker") is None, reason="set HERMES_TEST_IMAGE to an image tag"),
]
KEY = "e2e-image-key-0123456789abcdef"


def _docker(*args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, check=False)


def _run(*args: str, volume: Path | None = None, env: dict[str, str] | None = None, init: bool = False,
         user: str | None = None) -> subprocess.CompletedProcess[str]:
    flags = ["--rm", *(["--init"] if init else []), *(["--user", user] if user else [])]
    if volume is not None:
        flags += ["-v", f"{volume}:/opt/data"]
    for key, value in (env or {}).items():
        flags += ["-e", f"{key}={value}"]
    return _docker("run", *flags, IMAGE, *args)


@pytest.fixture
def volume(tmp_path: Path) -> Path:
    path = tmp_path / "data"
    path.mkdir()
    return path


def _ids() -> dict[str, str]:
    return {"HERMES_UID": str(os.getuid()), "HERMES_GID": str(os.getgid())}


def test_help_runs_through_the_real_entrypoint() -> None:
    done = _run("--help")
    assert done.returncode == 0, done.stderr[-2000:]
    assert "Traceback" not in done.stderr
    assert "usage" in done.stdout.lower()


def test_help_runs_under_another_init() -> None:
    """`docker run --init` (and Fly Machines) put s6's /init off PID 1 (`main` #38349)."""
    done = _run("--help", init=True)
    assert "can only run as pid 1" not in done.stdout + done.stderr
    assert done.returncode == 0, done.stderr[-2000:]
    assert "without supervised profile gateways" in done.stderr


def test_command_dispatch_and_exit_code() -> None:
    chat = _run("chat", "--help")
    assert chat.returncode == 0, chat.stderr[-2000:]
    assert "usage" in chat.stdout.lower()
    assert _run("bash", "-c", "echo ok").stdout.strip().endswith("ok")
    assert _run("sh", "-c", "exit 42").returncode == 42


def test_version_reports_the_docker_install() -> None:
    done = _run("--version")
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.startswith("Hermes Agent v")
    assert "Install: docker" in done.stdout or "docker" in done.stdout.lower()


def test_files_on_the_volume_belong_to_the_host_user(volume: Path) -> None:
    done = _run("sh", "-c", "id -u; id -g; touch /opt/data/written", volume=volume, env=_ids())
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split()[-2:] == [str(os.getuid()), str(os.getgid())]
    for path in [volume, *volume.rglob("*")]:
        if path.is_symlink():
            continue
        stat = path.stat()
        assert (stat.st_uid, stat.st_gid) == (os.getuid(), os.getgid()), path


def test_puid_pgid_aliases_and_a_nas_uid() -> None:
    done = _run("sh", "-c", "id -u hermes; id -g hermes", env={"PUID": "99", "PGID": "100"})
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split()[-2:] == ["99", "100"]


def test_the_user_flag_is_refused_with_the_way_out() -> None:
    done = _run("--version", user="12345:12345")
    assert done.returncode != 0
    assert "--user is not supported" in done.stderr
    assert "HERMES_UID" in done.stderr


def test_update_is_refused_with_the_image_message(volume: Path) -> None:
    done = _run("update", volume=volume, env=_ids())
    assert done.returncode == 2
    assert "doesn't apply inside the Docker container" in done.stderr
    assert "docker pull nousresearch/hermes-agent:latest" in done.stderr


@pytest.mark.parametrize("flags", [["--yes"], ["--data", "--yes"]])
def test_uninstall_says_where_the_data_really_lives(volume: Path, flags: list[str]) -> None:
    """Inside the image the data is the mounted volume: the refusal points at the host, never at a command
    that refuses in here (`main` told the person to run `hermes uninstall --data`, which refuses)."""
    (volume / "config.yaml").write_text("model:\n  default: some/model\n")
    done = _run("uninstall", *flags, volume=volume, env=_ids())
    assert done.returncode == 1, done.stdout + done.stderr
    assert "is in /opt/data, the volume this container" in done.stdout, done.stdout
    assert "docker rm -v <container>" in done.stdout and "docker volume rm <volume>" in done.stdout
    assert "hermes uninstall --data" not in done.stdout + done.stderr
    assert (volume / "config.yaml").read_text() == "model:\n  default: some/model\n"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _healthy(name: str, since: str, deadline: float = 180) -> None:
    """Wait for the container's health check (the gateway's `/health`, authorized) to turn healthy after
    `since`: docker reports the transition as an event, so nothing here polls."""
    events = subprocess.Popen(
        ["docker", "events", "--since", since, "--filter", f"container={name}", "--filter", "event=health_status",
         "--format", "{{.Action}}"], stdout=subprocess.PIPE, text=True)
    assert events.stdout is not None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(events.stdout, selectors.EVENT_READ)
            end = time.monotonic() + deadline
            while (left := end - time.monotonic()) > 0 and selector.select(left):
                if events.stdout.readline().strip() == "health_status: healthy":
                    return
    finally:
        events.kill()
        events.wait()
    raise AssertionError(f"the gateway never turned healthy: {_docker('logs', name).stdout[-3000:]}")


def _now() -> str:
    """The daemon's clock (docker events reads `--since` against it)."""
    now = _docker("info", "--format", "{{.SystemTime}}").stdout.strip()
    assert now, "docker info gave no daemon time"
    return now


@pytest.fixture
def gateway(volume: Path) -> Iterator[tuple[str, int, Path]]:
    port = _free_port()
    (volume / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nAPI_SERVER_KEY={KEY}\nAPI_SERVER_PORT={port}\n")
    name = f"hermes-image-e2e-{uuid.uuid4().hex[:8]}"
    probe = f"curl -sf -H 'Authorization: Bearer {KEY}' http://127.0.0.1:{port}/health"
    since = _now()
    started = _docker("run", "-d", "--name", name, "--network", "host", "-v", f"{volume}:/opt/data",
                      "--health-cmd", probe, "--health-interval", "2s", "--health-start-period", "120s",
                      "--health-start-interval", "1s",
                      *[f"-e{k}={v}" for k, v in _ids().items()], IMAGE, "gateway", "run")
    assert started.returncode == 0, started.stderr
    try:
        _healthy(name, since)
        yield name, port, volume
    finally:
        _docker("rm", "-f", "-v", name)


def test_gateway_answers_again_after_a_restart_with_its_home_intact(gateway: tuple[str, int, Path]) -> None:
    name, _port, volume = gateway
    marker = volume / "memories" / "kept.md"
    marker.parent.mkdir(exist_ok=True)
    marker.write_text("kept across restarts\n")
    since = _now()
    restarted = _docker("restart", name)
    assert restarted.returncode == 0, restarted.stderr
    _healthy(name, since)
    assert marker.read_text() == "kept across restarts\n"
    logs = _docker("logs", name)
    assert "Directory not empty" not in logs.stdout + logs.stderr
    assert "Traceback" not in logs.stdout + logs.stderr
    assert (volume / "config.yaml").stat().st_uid == os.getuid()
