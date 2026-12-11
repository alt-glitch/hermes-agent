"""The terminal on the ssh backend against a real sshd run by this user on a loopback port (no root).
The `ssh` on PATH is a stand-in that adds only a private known_hosts file and an empty client config,
so the test never writes under the user's real ~/.ssh."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.exec.process_manage import process_manage
from hermes.tools.exec.terminal import terminal
from hermes.tools.types import ConversationState, ToolContext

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
        "KbdInteractiveAuthentication no\nUsePAM no\nAcceptEnv *\n")  # a server that takes any SendEnv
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


def _context(tmp: Path, base: Path, port: int, host: str = "127.0.0.1") -> ToolContext:
    home_dir = tmp / "home"
    home_dir.mkdir(exist_ok=True)
    user = os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    (home_dir / "config.yaml").write_text(
        f"terminal:\n  backend: ssh\n  ssh_host: {host}\n  ssh_user: {user}\n  ssh_port: {port}\n"
        f"  ssh_key: {base / 'user_key'}\n", encoding="utf-8")
    environ = {"PATH": f"{base / 'bin'}:{os.environ['PATH']}", "HOME": str(tmp), "TMPDIR": str(tmp)}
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


def test_an_unreachable_host_is_degraded(server: tuple[Path, int], tmp_path: Path) -> None:
    ctx = _context(tmp_path, server[0], _port())
    try:
        answer = run(ctx, command="true")
        assert answer["status"] == "degraded"
        assert answer["error"].startswith("Terminal backend degraded: SSH connection")
    finally:
        ctx.state.close()


def test_no_credential_reaches_the_remote_shell_or_a_file(server: tuple[Path, int], tmp_path: Path) -> None:
    """TS12 on ssh: the session's credentials never reach the remote shell (foreground, background) or a file."""
    canaries = {"OPENROUTER_API_KEY": "canary-or-ssh-21", "ANTHROPIC_AUTH_TOKEN": "canary-ant-ssh-22",
                "GITHUB_TOKEN": "canary-gh-ssh-23", "LC_SECRET_TOKEN": "canary-lc-ssh-24"}
    ctx = _context(tmp_path, *server)
    ctx = ToolContext(home=ctx.home, cwd=ctx.cwd, environ={**ctx.environ, **canaries}, config=ctx.config,
                      session_id=ctx.session_id, platform=ctx.platform, state=ctx.state)
    try:
        fg = run(ctx, command="export KEEP=1; env")["output"]
        again = run(ctx, command="echo $KEEP; env")["output"]
        sid = run(ctx, command="env", background=True)["session_id"]
        bg = json.loads(process_manage({"action": "wait", "session_id": sid, "timeout": 30}, ctx))["output"]
        assert again.startswith("1") and "PATH=" in fg and "PATH=" in bg
        for text in (fg, again, bg):
            assert not [n for n, v in canaries.items() if v in text or f"{n}=" in text], text[:600]
        files = [p for p in tmp_path.rglob("*") if p.is_file() and not p.is_symlink()]
        assert not [p for p in files if any(v in p.read_bytes().decode("utf-8", "replace") for v in canaries.values())]
    finally:
        ctx.state.close()
