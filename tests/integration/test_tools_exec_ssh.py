"""The terminal on the ssh backend against a real sshd run by this user on a loopback port (no root).
The `ssh` on PATH is a stand-in that adds only a private known_hosts file and an empty client config,
so the test never writes under the user's real ~/.ssh. The sshd gives its sessions a home of their own (`SetEnv
HOME=`), so what the backend copies to the remote `~/.hermes` lands in the test's directory, never the user's."""

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import replace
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
        "KbdInteractiveAuthentication no\nAcceptEnv DEMO_STAGE DEMO_SECRET\nUsePAM no\n"
        f"SetEnv HOME={base / 'remote-home'}\n")
    (base / "remote-home").mkdir()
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
        assert run(ctx, command="pwd")["output"] == str(server[0] / "remote-home")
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


def test_the_profiles_skills_and_staged_files_reach_the_remote_home(server: tuple[Path, int], tmp_path: Path) -> None:
    """Item 51 (`main` terminal_backends/file_sync.py): the profile's skills and what the agent was handed
    (attachments, caches) are copied to the remote `~/.hermes` before the first command, kept in step after a change
    or a removal, and a host path to a staged file opens there through the file tools. Trees discovery skips
    (`node_modules`) and symlinks stay behind."""
    from hermes.tools.exec.backends.contract import FileJobs
    from hermes.tools.exec.environment import active
    from hermes.tools.files.read import read_file

    ctx = _context(tmp_path, *server)
    home, remote = Path(os.fspath(ctx.home)), server[0] / "remote-home" / ".hermes"
    skill = home / "skills" / "demo"
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\n---\nfirst\n")
    (skill / "scripts" / "go.sh").write_text("echo go\n")
    (skill / "node_modules").mkdir()
    (skill / "node_modules" / "big.js").write_text("x")
    (skill / "linked").symlink_to(tmp_path)
    (home / "attachments").mkdir()
    (attached := home / "attachments" / "notes.txt").write_text("ATTACHED\n")
    try:
        shown = run(ctx, command="cat ~/.hermes/skills/demo/SKILL.md ~/.hermes/attachments/notes.txt; "
                                 "bash ~/.hermes/skills/demo/scripts/go.sh")
        assert shown["output"] == "---\nname: demo\n---\nfirst\nATTACHED\ngo", shown
        assert not (remote / "skills" / "demo" / "node_modules").exists()
        assert not (remote / "skills" / "demo" / "linked").exists()
        assert (remote / "skills" / "demo" / "scripts" / "go.sh").read_text() == "echo go\n"
        assert "ATTACHED" in json.loads(read_file({"path": str(attached)}, ctx))["content"]
        (skill / "SKILL.md").write_text("---\nname: demo\n---\nsecond, longer\n")
        attached.unlink()
        env = active(ctx.state)
        assert env is not None and isinstance(env.backend, FileJobs) and env.backend.staging is not None
        env.backend.staging.sync(force=True)   # the next round, without waiting out its 5 s
        assert (remote / "skills" / "demo" / "SKILL.md").read_text().endswith("second, longer\n")
        assert not (remote / "attachments" / "notes.txt").exists()
    finally:
        ctx.state.close()


def test_credential_files_go_only_when_listed_or_declared_and_never_the_stores(server: tuple[Path, int],
                                                                              tmp_path: Path) -> None:
    """Item 51 (`main` terminal_backends/credential_files.py): a file `terminal.credential_files` lists, and one a
    loaded skill declares in `required_credential_files`, reach the remote `~/.hermes`; a store the agent may not read
    (`.env`) never does, and a skill may not name Hermes' own state (`config.yaml`): skill_view reports both missing,
    as `main`'s `register_credential_files` does."""
    from hermes.tools.knowledge.skills.tools import skill_view

    ctx = _context(tmp_path, *server)
    home, remote = Path(os.fspath(ctx.home)), server[0] / "remote-home" / ".hermes"
    config = home / "config.yaml"
    config.write_text(config.read_text() + "  credential_files: [google_token.json, .env]\n")
    ctx = replace(ctx, config=ConfigStore(home).load(lookup=ctx.environ.get))   # the config as written now
    (home / "google_token.json").write_text('{"token": "t"}')
    (home / ".env").write_text("OPENAI_API_KEY=sk-not-for-sandboxes\n")
    (home / "secrets").mkdir()
    (home / "secrets" / "svc.json").write_text('{"svc": 1}')
    skill = home / "skills" / "cloud"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: cloud\ndescription: d\nrequired_credential_files:\n"
                                    "  - secrets/svc.json\n  - path: config.yaml\n  - nowhere.json\n---\nbody\n")
    try:
        viewed = json.loads(skill_view({"name": "cloud"}, ctx))
        assert viewed["missing_credential_files"] == ["config.yaml", "nowhere.json"], viewed
        shown = run(ctx, command="cat ~/.hermes/google_token.json ~/.hermes/secrets/svc.json; "
                                 "test -e ~/.hermes/.env && echo LEAKED; test -e ~/.hermes/config.yaml && echo LEAKED;"
                                 " true")
        assert shown["output"] == '{"token": "t"}{"svc": 1}', shown
        assert not (remote / ".env").exists() and not (remote / "config.yaml").exists()
    finally:
        ctx.state.close()


def test_skills_written_inside_the_remote_come_back_when_it_closes(server: tuple[Path, int], tmp_path: Path) -> None:
    """Item 51 (`main` file_sync.py `sync_back`): closing the conversation brings back a skill edited or written in
    the remote `~/.hermes/skills`; a file left as it was sent is not rewritten, and a tree discovery skips
    (`node_modules`) or a link stays behind."""
    ctx = _context(tmp_path, *server)
    home = Path(os.fspath(ctx.home))
    skill = home / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\n---\nfirst\n")
    (skill / "kept.md").write_text("as sent\n")
    os.utime(skill / "kept.md", (1_000_000_000, 1_000_000_000))
    try:
        done = run(ctx, command="cd ~/.hermes/skills && printf 'edited remotely\\n' >> demo/SKILL.md && "
                                "mkdir -p demo/references fresh demo/node_modules && "
                                "printf 'new ref\\n' > demo/references/r.md && "
                                "printf 'brand new\\n' > fresh/SKILL.md && "
                                "printf x > demo/node_modules/dep.js && ln -s /etc/hostname demo/link && echo ok")
        assert done["output"] == "ok", done
    finally:
        ctx.state.close()
    assert (skill / "SKILL.md").read_text() == "---\nname: demo\n---\nfirst\nedited remotely\n"
    assert (skill / "references" / "r.md").read_text() == "new ref\n"
    assert (home / "skills" / "fresh" / "SKILL.md").read_text() == "brand new\n"
    assert (skill / "kept.md").stat().st_mtime == 1_000_000_000
    assert not (skill / "node_modules").exists() and not (skill / "link").exists()


def test_staged_caches_written_inside_the_remote_come_back_when_it_closes(server: tuple[Path, int],
                                                                          tmp_path: Path) -> None:
    """Item 51 (`main` file_sync.py `sync_back`, `mapped_dirs`): closing brings back a staged cache file changed in the
    sandbox and a new file beside one that was sent; a cache directory nothing was sent into, a link, and a credential
    file (upload-only, even inside a cache directory) stay behind."""
    ctx = _context(tmp_path, *server)
    home = Path(os.fspath(ctx.home))
    config = home / "config.yaml"
    config.write_text(config.read_text() + "  credential_files: [cache/documents/cred.txt]\n")
    ctx = replace(ctx, config=ConfigStore(home).load(lookup=ctx.environ.get))
    documents = home / "cache" / "documents"
    (documents / "deep").mkdir(parents=True)
    (documents / "report.txt").write_text("v1\n")
    (documents / "deep" / "kept.txt").write_text("as sent\n")
    os.utime(documents / "deep" / "kept.txt", (1_000_000_000, 1_000_000_000))
    (documents / "cred.txt").write_text("secret v1\n")
    try:
        done = run(ctx, command="cd ~/.hermes/cache/documents && printf 'v2\\n' > report.txt && "
                                "printf 'made\\n' > made.txt && printf 'deeper\\n' > deep/new.txt && "
                                "printf 'changed\\n' > cred.txt && mkdir -p ../images && printf img > ../images/x.png "
                                "&& ln -s /etc/hostname link && echo ok")
        assert done["output"] == "ok", done
    finally:
        ctx.state.close()
    assert (documents / "report.txt").read_text() == "v2\n"
    assert (documents / "made.txt").read_text() == "made\n"
    assert (documents / "deep" / "new.txt").read_text() == "deeper\n"
    assert (documents / "deep" / "kept.txt").stat().st_mtime == 1_000_000_000
    assert (documents / "cred.txt").read_text() == "secret v1\n"
    assert not (home / "cache" / "images").exists()
    assert not (documents / "link").exists()


def test_caches_over_the_sync_back_cap_stay_behind_and_skills_still_come_back(server: tuple[Path, int],
                                                                               tmp_path: Path) -> None:
    """`terminal.sync_back_max_bytes` (`main` file_sync.py: an archive larger than it is not extracted): staged caches
    whose archive is over it are left in the sandbox, with a warning, and the skills, read back on their own, still
    come back."""
    ctx = _context(tmp_path, *server)
    home = Path(os.fspath(ctx.home))
    config = home / "config.yaml"
    config.write_text(config.read_text() + "  sync_back_max_bytes: 16384\n")
    ctx = replace(ctx, config=ConfigStore(home).load(lookup=ctx.environ.get))
    skill = home / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\n---\nfirst\n")
    documents = home / "cache" / "documents"
    documents.mkdir(parents=True)
    (documents / "seed.bin").write_bytes(b"seed")
    try:
        done = run(ctx, command="printf 'edited\\n' >> ~/.hermes/skills/demo/SKILL.md && "
                                "head -c 65536 /dev/urandom > ~/.hermes/cache/documents/big.bin && echo ok")
        assert done["output"] == "ok", done
    finally:
        ctx.state.close()
    assert (skill / "SKILL.md").read_text() == "---\nname: demo\n---\nfirst\nedited\n"
    assert not (documents / "big.bin").exists()


def test_the_remote_login_profile_reaches_the_commands(server: tuple[Path, int], tmp_path: Path) -> None:
    """`main`'s ssh environment seeds its snapshot from a `bash -l` on the remote host (`init_session`): what the
    remote user's ~/.profile exports (a PATH entry, a variable) is there in every command."""
    remote_home = server[0] / "remote-home"
    (remote_home / "rbin").mkdir(parents=True, exist_ok=True)
    (remote_home / "rbin" / "remote-hello").write_text("#!/bin/sh\necho remote-bin\n")
    (remote_home / "rbin" / "remote-hello").chmod(0o755)
    profile = remote_home / ".profile"
    profile.write_text('export REMOTE_MARK=from-remote-profile\nexport PATH="$HOME/rbin:$PATH"\n')
    ctx = _context(tmp_path, *server)
    try:
        assert run(ctx, command='echo "$REMOTE_MARK"; remote-hello')["output"] == "from-remote-profile\nremote-bin"
        assert run(ctx, command='cd /tmp && echo "$REMOTE_MARK"')["output"] == "from-remote-profile"
    finally:
        ctx.state.close()
        profile.unlink()
