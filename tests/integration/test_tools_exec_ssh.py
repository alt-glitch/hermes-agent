"""The terminal on the ssh backend against a real sshd run by this user on a loopback port (no root).
The `ssh` on PATH is a stand-in that adds only a private known_hosts file and an empty client config,
so the test never writes under the user's real ~/.ssh."""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec.processes_tool import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.registry.types import ConversationState, ToolContext

SSHD = shutil.which("sshd") or ("/usr/sbin/sshd" if os.access("/usr/sbin/sshd", os.X_OK) else None)
pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(SSHD is None or shutil.which("ssh") is None, reason="no sshd/ssh here")]


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Path, int]]:
    base = tmp_path_factory.mktemp("sshd")
    for name in ("host_key", "user_key"):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(base / name)], check=True)
    (base / "authorized_keys").write_text((base / "user_key.pub").read_text())
    port = _port()
    (base / "sshd_config").write_text(
        f"Port {port}\nListenAddress 127.0.0.1\nHostKey {base / 'host_key'}\nPidFile {base / 'sshd.pid'}\n"
        f"AuthorizedKeysFile {base / 'authorized_keys'}\nStrictModes no\nPasswordAuthentication no\n"
        "KbdInteractiveAuthentication no\nAcceptEnv DEMO_STAGE DEMO_SECRET\nUsePAM no\n")
    daemon = subprocess.Popen([SSHD, "-D", "-e", "-f", str(base / "sshd_config")], stderr=subprocess.PIPE)
    bindir = base / "bin"
    bindir.mkdir()
    (bindir / "ssh").write_text(f"#!/bin/sh\nexec {shutil.which('ssh')} -F /dev/null -o UserKnownHostsFile="
                                f"{base / 'known_hosts'} -o GlobalKnownHostsFile=/dev/null \"$@\"\n")
    (bindir / "ssh").chmod(0o755)
    until = time.monotonic() + 10
    while time.monotonic() < until:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)
    if daemon.poll() is not None:
        pytest.skip(f"sshd would not start without root: {daemon.stderr.read().decode()[-300:]}")  # type: ignore[union-attr]
    yield base, port
    daemon.terminate()
    daemon.wait(10)


def _context(tmp: Path, base: Path, port: int, host: str = "127.0.0.1", *,
             forward: bool = False) -> ToolContext:
    home_dir = tmp / "home"
    home_dir.mkdir(exist_ok=True)
    user = os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    (home_dir / "config.yaml").write_text(
        f"terminal:\n  backend: ssh\n  ssh_host: {host}\n  ssh_user: {user}\n  ssh_port: {port}\n"
        f"  ssh_key: {base / 'user_key'}\n" + ("  env_passthrough: [DEMO_STAGE]\n" if forward else ""),
        encoding="utf-8")
    environ = {"PATH": f"{base / 'bin'}:{os.environ['PATH']}", "HOME": str(tmp), "TMPDIR": str(tmp),
               "DEMO_STAGE": "test"}
    home = Home.at(home_dir)
    return ToolContext(home=home, cwd=tmp, environ=environ, config=ConfigStore(Path(os.fspath(home))).load(
        lookup=environ.get), session_id="ssh-conv", platform="cli", state=ConversationState())


def run(ctx: ToolContext, **args: object) -> dict:
    return json.loads(terminal(args, ctx))


def test_remote_shell_keeps_directory_and_exports(server: tuple[Path, int], tmp_path: Path) -> None:
    ctx = _context(tmp_path, *server)
    try:
        assert run(ctx, command="pwd")["output"] == os.path.expanduser("~")
        moved = run(ctx, command=f"cd {tmp_path} && export REMOTE=yes")
        assert moved["cwd"] == str(tmp_path)
        assert run(ctx, command='echo "$REMOTE $PWD"')["output"] == f"yes {tmp_path}"
        late = run(ctx, command="sleep 20", timeout=2)
        assert (late["exit_code"], late["output"]) == (124, "[Command timed out after 2s]")
        sid = run(ctx, command="echo bg-out; exit 5", background=True)["session_id"]
        done = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 30}, ctx))
        assert (done["exit_code"], done["output"]) == (5, "bg-out\n")
    finally:
        ctx.state.close()


def test_deep_temp_root_still_allows_ssh(server: tuple[Path, int], tmp_path: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    deep = tmp_path / ("é" * 60)
    deep.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(deep))
    ctx = _context(tmp_path, *server)
    try:
        assert run(ctx, command="echo connected")["output"] == "connected"
    finally:
        ctx.state.close()


def test_each_home_owns_its_connection_and_environment(server: tuple[Path, int], tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", "/tmp")
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    first, second = _context(a, *server), _context(b, *server, forward=True)
    try:
        command = 'echo "$SSH_CONNECTION"'
        original = run(first, command=command)["output"]
        other = run(second, command=command)["output"]
        assert original and other and original != other
        assert run(first, command='echo "${DEMO_STAGE:-private}"')["output"] == "private"
        assert run(second, command='echo "$DEMO_STAGE"')["output"] == "test"
        first.state.close()
        assert run(second, command=command)["output"] == other
    finally:
        first.state.close()
        second.state.close()


def test_an_unreachable_host_is_degraded(server: tuple[Path, int], tmp_path: Path) -> None:
    ctx = _context(tmp_path, server[0], _port())
    try:
        answer = run(ctx, command="true")
        assert answer["status"] == "degraded"
        assert answer["error"].startswith("Terminal backend degraded: SSH connection")
    finally:
        ctx.state.close()

def test_skill_loaded_after_connect_forwards_only_to_its_conversation(server: tuple[Path, int],
                                                                      tmp_path: Path) -> None:
    from hermes.tools.exec.environment import grant

    ctx = _context(tmp_path, *server)
    try:
        assert run(ctx, command='echo "${DEMO_SECRET-unset}"')["output"] == "unset"
        grant(ctx.state, {"DEMO_SECRET": "synthetic-demo"})
        assert run(ctx, command='echo "$DEMO_SECRET"')["output"] == "«redacted-secret»"
    finally:
        ctx.state.close()


def test_a_command_that_exits_255_is_its_own_result(server: tuple[Path, int], tmp_path: Path) -> None:
    """Harness item 57: ssh exits 255 when the connection fails, and also passes on a command's own 255. A live
    connection (checked with a second, empty command) means the 255 was the command's: its output and exit code are
    the result, never "SSH connection failed", and the connection stays in use."""
    ctx = _context(tmp_path, *server)
    try:
        own = run(ctx, command="echo mine; exit 255")
        assert (own["exit_code"], own["output"], own.get("status")) == (255, "mine", None), own
        assert run(ctx, command="echo next")["output"] == "next"
    finally:
        ctx.state.close()
