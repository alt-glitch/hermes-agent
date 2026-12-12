"""Exercise profile mutation guards and failed operations through the real CLI."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERMES = Path(sys.executable).parent / "hermes"


def _create(tmp_path: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin"}
    return subprocess.run([HERMES, *argv, "--no-alias"], cwd=tmp_path, env=env, timeout=30,
                          capture_output=True, text=True, check=False)


@pytest.mark.parametrize("args", [
    ["--clone-all"], ["--clone", "--isolated-auth"], ["--clone-from", "lab"],
])
def test_clone_never_duplicates_a_refresh_token(tmp_path: Path, args: list[str]) -> None:
    from hermes.model.credentials import AuthStore

    root = tmp_path / "h"
    source = root / "profiles" / "lab" if "lab" in args else root
    write(root / "config.yaml", "model: local\n")
    write(source / "config.yaml", "model: local\n")
    write(source / ".anthropic_oauth.json", '{"refresh_token":"private-anthropic"}')
    write(source / "auth.json.bak", '{"refresh_token":"private-backup"}')
    original = {"providers": {"openai-codex": {"tokens": {"refresh_token": "private-codex"}}},
                "credential_pool": {"anthropic": [{"id": "key", "access_token": "static-credential"},
                                                   {"id": "old", "access_token": "sk-ant-oat-private"}]}}
    auth = source / "auth.json"
    write(auth, json.dumps(original))
    auth.chmod(0o664)
    before = auth.read_bytes()
    result = _create(tmp_path, "profile", "create", "work", *args)
    assert result.returncode == 0 and not result.stderr
    assert "private" not in result.stdout and "static-credential" not in result.stdout
    destination = root / "profiles" / "work"
    copied = destination / "auth.json"
    assert "static-credential" in copied.read_text() and "private" not in copied.read_text()
    assert os.name == "nt" or copied.stat().st_mode & 0o777 == 0o600
    assert not (destination / ".anthropic_oauth.json").exists()
    assert not (destination / "auth.json.bak").exists()
    assert not AuthStore(copied).read().provider_state("openai-codex")
    assert before == auth.read_bytes()


@pytest.mark.platforms("posix")
def test_copy_permissions_cover_the_first_byte_and_no_unfiltered_store_is_staged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hermes.core.home import Home
    from hermes.core.profiles import clone
    from hermes.model.credentials import AuthStore

    source = Home.at(tmp_path / "h")
    staging = tmp_path / "hidden"
    staging.mkdir()
    auth = source.path / "auth.json"
    write(auth, '{"providers":{"openrouter":{"api_key":"synthetic-private"}}}')
    auth.chmod(0o664)
    write(source.path / ".env", "OPENROUTER_API_KEY=synthetic-private\n")
    (source.path / ".env").chmod(0o664)
    write(source.path / ".anthropic_oauth.json", "never-copied")
    write(source.path / "auth.json.bak", "never-copied")
    modes = []
    raw_write = os.write

    def observe(fd: int, payload: bytes) -> int:
        if b"synthetic-private" in bytes(payload):
            modes.append(os.fstat(fd).st_mode & 0o777)
            assert not (staging / "auth.json").exists()
        return raw_write(fd, payload)

    def copy_logins(path: Path, directory: Path) -> None:
        for name in ("auth.json", ".anthropic_oauth.json", "auth.json.bak"):
            assert not (directory / name).exists()
        AuthStore(path).copy_logins(directory)

    monkeypatch.setattr(os, "write", observe)
    request = clone.CloneRequest(source=source, launch=source, mode=clone.CloneMode.CLONE_ALL, soul="new",
                                 copy_logins=copy_logins)
    clone.build(staging, clone.prepare(request))
    assert modes == [0o600, 0o600]
    assert (staging / "auth.json").read_bytes() == auth.read_bytes()
    assert (staging / "auth.json").stat().st_mode & 0o777 == 0o600
    assert auth.stat().st_mode & 0o777 == 0o664
    assert (staging / ".env").stat().st_mode & 0o777 == 0o600


def test_full_clone_preserves_an_empty_login_store_without_borrowing(tmp_path: Path) -> None:
    write(tmp_path / "h" / "config.yaml", "model: m\n")
    write(tmp_path / "h" / "profiles" / "work" / "config.yaml", "model: w\n")
    source = tmp_path / "h" / "auth.json"
    write(source, "{}")
    result = _create(tmp_path, "profile", "create", "job", "--clone-all")
    assert result.returncode == 0 and not result.stderr
    assert "Full copy from default" in result.stdout and "Logins and subscriptions are shared" not in result.stdout
    target = tmp_path / "h" / "profiles" / "job" / "auth.json"
    assert target.read_bytes() == source.read_bytes() == b"{}"
    assert not target.samefile(source)


def test_profile_creation_carries_static_keys_and_names_the_subscription_fallback(tmp_path: Path) -> None:
    from hermes.model.credentials import AuthStore

    root = tmp_path / "h"
    local = root / "profiles" / "lab"
    write(local / "config.yaml", "model: local\n")
    write(root / "auth.json", '{"providers":{"openai-codex":{"tokens":{"refresh_token":"root-private"}}}}')
    source = local / "auth.json"
    document = {"version": 1, "providers": {"openai-codex": {"tokens": {"refresh_token": "local-private"}}},
                "credential_pool": {"anthropic": [{"id": "key", "access_token": "synthetic-static"},
                                                   {"id": "legacy", "access_token": "sk-ant-oat-synthetic"}]}}
    write(source, json.dumps(document))
    before = (root / "auth.json").read_bytes(), source.read_bytes()
    result = _create(tmp_path, "-p", "lab", "profile", "create", "work", "--isolated-auth")
    assert result.returncode == 0 and not result.stderr
    assert "Copied logins from 'lab'" in result.stdout
    assert "(openai-codex): the profile uses the default profile's login" in result.stdout
    assert "(anthropic): the profile uses the credential copied with it" in result.stdout
    assert "private" not in result.stdout and "synthetic" not in result.stdout
    destination = root / "profiles" / "work" / "auth.json"
    assert os.name == "nt" or destination.stat().st_mode & 0o077 == 0
    raw = destination.read_text()
    assert "private" not in raw and "sk-ant-oat" not in raw and "synthetic-static" in raw
    assert AuthStore.at(destination.parent).read().borrows("openai-codex")
    assert before == ((root / "auth.json").read_bytes(), source.read_bytes())


@pytest.mark.parametrize("kind", ["broken", "link", "fifo", "duplicate"])
def test_failed_login_copy_keeps_source_and_never_publishes_the_profile(tmp_path: Path, kind: str) -> None:
    root = tmp_path / "h"
    write(root / "config.yaml", "model: local\n")
    source = root / "auth.json"
    if kind == "link" and os.name != "nt":
        write(root / "source", '{"providers":{"nous":{"agent_key":"synthetic-secret"}}}')
        source.symlink_to(root / "source")
    elif kind == "fifo" and hasattr(os, "mkfifo"):
        os.mkfifo(source)
    elif kind == "duplicate":
        write(source, '{"providers":{"nous":{"refresh_token":"synthetic-secret"}},"providers":{}}')
    else:
        write(source, '{"synthetic-secret":')
    before = source.lstat()
    result = _create(tmp_path, "profile", "create", "work", "--isolated-auth")
    assert result.returncode == 1 and "could not be copied safely" in result.stdout
    assert "synthetic-secret" not in result.stdout + result.stderr
    assert not (root / "profiles" / "work").exists()
    after = source.lstat()
    assert (after.st_ino, after.st_size, after.st_mtime_ns) == (before.st_ino, before.st_size, before.st_mtime_ns)


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): (p.read_bytes() if p.is_file() else b"") for p in sorted(folder.rglob("*"))}


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


CASES = {
    "delete with a session store": ("h/state.db", "", ["profile", "delete", "work", "-y"]),
    "rename with a session store": ("h/profiles/work/state.db", "", ["profile", "rename", "work", "job"]),
    "rename with a gateway service": ("u/.config/systemd/user/hermes-gateway-work.service", "[Unit]\n",
                                      ["profile", "rename", "work", "job"]),
}


@pytest.mark.parametrize("name", CASES)
def test_unfinished_form_says_so_and_writes_nothing(name: str, tmp_path: Path) -> None:
    relative, text, argv = CASES[name]
    write(tmp_path / "h" / "config.yaml", "model: m\n")
    write(tmp_path / "h" / "profiles" / "work" / "config.yaml", "model: w\n")
    write(tmp_path / relative, text)
    before = files(tmp_path)
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([str(HERMES), *argv], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert (done.returncode, done.stdout) == (69, "")
    assert "not in this build" in done.stderr
    assert files(tmp_path) == before


def test_auto_description_without_a_model_route_fails_without_writing(tmp_path: Path) -> None:
    write(tmp_path / "h/config.yaml", "model: m\n")
    write(tmp_path / "h/profiles/work/config.yaml", "model: w\n")
    write(tmp_path / "h/SOUL.md", "soul\n")
    before = files(tmp_path)
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([HERMES, "profile", "describe", "work", "--auto"], env=env,
                          capture_output=True, text=True, timeout=60)
    assert (done.returncode, done.stdout) == (1, "")
    assert done.stderr == "profile describe work: LLM error: RouteError\n"
    assert files(tmp_path) == before


@pytest.mark.skipif(not Path("/proc/self/environ").is_file(), reason="Linux process inspection")
@pytest.mark.parametrize("binding", [None, "profiles/work", " $HOME/active/profiles/work "],
                         ids=["selector", "relative", "expanded"])
def test_same_named_backend_only_blocks_its_own_profile_store(tmp_path: Path, binding: str | None) -> None:
    """Two independent installations can both have a profile named work."""
    source = tmp_path / "hermes"
    source.write_text("import sys\nprint('ready', flush=True)\nsys.stdin.readline()\n")
    roots = (tmp_path / "active", tmp_path / "other")
    for root in roots:
        write(root / "config.yaml", "model: base\n")
        write(root / "profiles/work/config.yaml", "model: w\n")
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(roots[0]), "PATH": "/usr/bin:/bin"}
    selector = ["-p", "work"] if binding is None else []
    command = [sys.executable, str(source), *selector, "gateway", "run"]
    bound = {**env, "HERMES_HOME": binding} if binding else env
    with subprocess.Popen(command, env=bound, cwd=roots[0], text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as backend:
        try:
            assert backend.stdout is not None and backend.stdout.readline().strip() == "ready"
            rename = [HERMES, "profile", "rename", "work", "studio"]
            blocked = subprocess.run(rename, env=env, capture_output=True, text=True, timeout=60)
            assert blocked.returncode == 69 and "running backends" in blocked.stderr
            moved = subprocess.run(rename, env={**env, "HERMES_HOME": str(roots[1])},
                                   capture_output=True, text=True, timeout=60)
            assert moved.returncode == 0, moved.stderr
            assert (roots[1] / "profiles/studio/config.yaml").is_file()
            assert (roots[0] / "profiles/work/config.yaml").is_file()
            assert backend.poll() is None
        finally:
            backend.communicate("\n", timeout=10)


def test_profile_commands_follow_lease_ownership_not_stale_host_snapshots(tmp_path: Path) -> None:
    from hermes.core import proc

    root = tmp_path / "h"
    work = root / "profiles" / "work"
    parked = root / "profiles" / "parked"
    for home in (root, work, parked):
        write(home / "config.yaml", "model: fox\n")
    write(root / "gateway_state.json", json.dumps({"gateway_state": "running", "pid": os.getpid(),
                                                   "served_profiles": ["default", "parked"]}))

    def invoke(*args: str) -> str:
        env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
        return subprocess.run([HERMES, *args], env=env, cwd=tmp_path, capture_output=True, text=True,
                              timeout=15, check=True).stdout

    def listing() -> dict[str, str]:
        rows = invoke("profile", "list").splitlines()[3:6]
        return {words[0].removeprefix("◆"): words[2] for words in map(str.split, rows)}

    host, peer = proc.acquire(root / "gateway.lock"), proc.acquire(work / "gateway.lock")
    assert isinstance(host, proc.Lease) and isinstance(peer, proc.Lease)
    with peer:
        with host:
            before = files(tmp_path)
            assert listing() == {"default": "running", "work": "running", "parked": "stopped"}
            assert "Gateway:        running" in invoke("-p", "work", "profile")
            assert "Gateway: running" in invoke("profile", "show", "work")
            assert "Gateway: stopped" in invoke("profile", "show", "parked")
            assert files(tmp_path) == before
        assert listing() == {"default": "stopped", "work": "running", "parked": "stopped"}
    assert listing() == {"default": "stopped", "work": "stopped", "parked": "stopped"}


@pytest.mark.platforms("posix")
def test_full_clone_skips_runtime_files_without_following_parent_links(tmp_path: Path) -> None:
    root, elsewhere = tmp_path / "h", tmp_path / "elsewhere"
    write(root / "config.yaml", "model: fox\n")
    write(elsewhere / "env", "belongs to the source")
    (root / "bot-desktop").symlink_to(elsewhere, target_is_directory=True)
    write(root / "workspace" / "rpc" / "endpoint.json", "unrelated")
    write(root / "rpc" / "readme.md", "kept")
    launch_files = ("gateway.lock", "gateway.lock.lock", "gateway.lock.lease", "gateway/loopback.json",
                    "gateway.parked", "gateway.restart", "rpc/endpoint.json", "rpc/busy/a", "Rpc/Endpoint.JSON.lock")
    for name in launch_files:
        write(root / name, "source identity")
    added = _create(tmp_path, "profile", "create", "copy", "--clone-all", "--clone-channels")
    assert added.returncode == 0, added.stderr
    assert files(elsewhere) == {"env": b"belongs to the source"}
    destination = root / "profiles" / "copy"
    assert not (destination / "bot-desktop").is_symlink()
    assert (destination / "workspace" / "rpc" / "endpoint.json").read_text() == "unrelated"
    assert (destination / "rpc" / "readme.md").read_text() == "kept"
    for name in launch_files:
        assert (root / name).read_text() == "source identity"
        assert not (destination / name).exists(), name


def test_profile_adoption_requires_the_same_host_and_a_published_peer(tmp_path: Path) -> None:
    from hermes.core import proc
    from hermes.core.home import Home
    from hermes.gateway.ondemand import wait_for_adoption

    root = tmp_path / "h"
    work = Home.at(root / "profiles" / "work")
    write(work.path / "config.yaml", "model: fox\n")
    owner = proc.ProcessId.current()
    host, peer = proc.acquire(root / "gateway.lock"), proc.acquire(work.path / "gateway.lock")
    assert isinstance(host, proc.Lease) and isinstance(peer, proc.Lease)
    with host:
        with peer:
            assert wait_for_adoption(work, {}, owner, timeout=0) is False
            state = {"start_time": owner.start_ticks, "served_profiles": ["work"]}
            write(root / "gateway_state.json", json.dumps({**state, "pid": owner.pid + 1}))
            assert wait_for_adoption(work, {}, owner, timeout=0) is False
            write(root / "gateway_state.json", json.dumps({**state, "pid": owner.pid}))
            assert wait_for_adoption(work, {}, owner, timeout=0) is True
        assert wait_for_adoption(work, {}, owner, timeout=0) is False
        write(work.path / "config.yaml", "gateway: {standalone: true}\n")
        assert wait_for_adoption(work, {}, owner, timeout=0) is None
    write(work.path / "config.yaml", "model: fox\n")
    assert wait_for_adoption(work, {}, owner, timeout=0) is None


@pytest.mark.parametrize("args", [("rename", "work", "new"), ("delete", "work", "-y")])
def test_cli_never_stops_a_standalone_gateway_to_change_its_profile(tmp_path: Path, args: tuple[str, ...]) -> None:
    from hermes.core import proc

    root = tmp_path / "h"
    work = root / "profiles" / "work"
    write(work / "config.yaml", "gateway: {standalone: true}\n")
    write(root / "active_profile", "work")
    lease = proc.acquire(work / "gateway.lock")
    assert isinstance(lease, proc.Lease)
    with lease:
        env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
        before = files(root)
        done = subprocess.run([HERMES, "profile", *args], cwd=tmp_path, capture_output=True, text=True,
                              env=env, timeout=15)
        assert done.returncode == 1
        assert "hermes -p work gateway stop" in done.stdout
        assert files(root) == before


@pytest.mark.parametrize("hosted", [False, True])
def test_confirmation_does_not_delete_a_replacement_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], hosted: bool,
) -> None:
    from contextlib import nullcontext
    from types import SimpleNamespace

    from hermes.cli.argv import scan
    from hermes.cli.commands.profile.manage import delete_profile
    from hermes.cli.context import Context
    from hermes.core import proc
    from hermes.core.home import Home

    home = Home.at(tmp_path / "h")
    work = home.root / "profiles" / "work"
    write(work / "config.yaml", "model: original\n")
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(home.path), "PATH": "/usr/bin:/bin"}
    ctx = Context(scan(["profile", "delete", "work"]), home, env,
                  SimpleNamespace(profile_name="work", profile_action="delete", yes=False))

    def replace(prompt: str) -> str:
        assert "work" in prompt
        work.rename(work.with_name("original"))
        write(work / "config.yaml", "model: replacement\n")
        return "work"

    monkeypatch.setattr("builtins.input", replace)
    host = proc.acquire(home.path / "gateway.lock") if hosted else nullcontext()
    assert not isinstance(host, proc.Held)
    with host:
        assert delete_profile(ctx) == 1
    assert "moved or replaced" in capsys.readouterr().out
    assert files(work) == {"config.yaml": b"model: replacement\n"}


def test_hosted_cli_refuses_a_route_collision_and_reserves_neither_name(tmp_path: Path) -> None:
    from contextlib import closing

    from hermes.core import liveness, proc
    from hermes.core.home import Home
    from hermes.store import open_state

    root = tmp_path / "h"
    work, new = root / "profiles" / "work", root / "profiles" / "studio"
    write(work / "config.yaml", "model: fox\n")
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin"}
    host = proc.acquire(root / "gateway.lock")
    assert isinstance(host, proc.Lease)
    with host, closing(open_state(root)) as db:
        keys = ["agent:studio:chat", "agent:work:chat"]
        db.write(lambda c: c.executemany("INSERT INTO gateway_routing VALUES ('',?,'{}',1)", [(k,) for k in keys]))
        done = subprocess.run([HERMES, "profile", "rename", "work", "studio"], env=env, cwd=tmp_path,
                              capture_output=True, text=True, timeout=15)
        assert done.returncode == 1 and "collision" in done.stdout
        assert work.is_dir() and not new.exists()
        assert not liveness.changing(Home.at(work)) and not liveness.changing(Home.at(new))
        query = "SELECT session_key FROM gateway_routing ORDER BY 1"
        assert db.read(lambda c: [r[0] for r in c.execute(query)]) == keys


@pytest.mark.parametrize("args", [[], ["--clone"], ["--clone-all"]])
@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_profile_channel_filter_removes_whole_dotenv_assignments(
        tmp_path: Path, args: list[str], encoding: str) -> None:
    from hermes.core.config.env import EnvFile

    home = tmp_path / "h"
    home.mkdir()
    (home / "config.yaml").write_text("model: demo\n")
    raw = (
        "# keep this comment\r\n\r\n"
        "NOTE='the next row is plain text\r\n"
        "TELEGRAM_BOT_TOKEN=example\r\n"
        "end of note'\r\n"
        "  export TELEGRAM_BOT_TOKEN=\"private-first\r\n"
        "DISGUISED=private-second\r\n"
        "private-third\" # bot\r\n"
        "export 'DISCORD_BOT_TOKEN'=private-quoted\r\n"
        "ALIAS=${NOTE}\r\n"
    ).encode(encoding)
    (home / ".env").write_bytes(raw)
    result = _create(tmp_path, "profile", "create", "copy", *args)
    assert result.returncode == 0
    assert (home / ".env").read_bytes() == raw
    env = EnvFile.parse((home / "profiles/copy/.env").read_bytes())
    assert "private-" not in env.text + result.stdout + result.stderr
    assert env.text.startswith("# keep this comment\n\n")
    assert env.raw == {"NOTE": "the next row is plain text\nTELEGRAM_BOT_TOKEN=example\nend of note",
                       "ALIAS": "${NOTE}"}
    if args:
        assert "discord, telegram" in result.stdout


@pytest.mark.parametrize("separator", ["\u2028", "\v", "\x85"])
def test_channel_filter_cannot_turn_embedded_text_into_an_assignment(separator: str) -> None:
    from hermes.core.config.env import EnvFile
    from hermes.core.profiles import channels

    value = "example" + separator + "TELEGRAM_BOT_TOKEN=embedded"
    raw = f"# heading{separator}DISCORD_BOT_TOKEN=embedded\nNOTE={value}\nSLACK_BOT_TOKEN=private\n".encode()
    assert EnvFile.parse(raw).raw == {"NOTE": value, "SLACK_BOT_TOKEN": "private"}
    assert EnvFile.parse(channels.strip_env(raw)).raw == {"NOTE": value}


@pytest.mark.parametrize("launch", ["default", "coder"])
def test_fresh_creation_does_not_copy_or_load_the_launch_plugins(tmp_path: Path, launch: str) -> None:
    root = tmp_path / "h"
    source = root if launch == "default" else root / "profiles/coder"
    installed = source / "plugins/example"
    installed.mkdir(parents=True)
    (installed / "plugin.yaml").write_text("name: example\n")
    marker = tmp_path / "imported"
    (installed / "__init__.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    (source / "plugins/.install-metadata.json").write_text("{}")
    (source / "config.yaml").write_text("model: m\nplugins:\n  enabled: [example]\n")
    (source / ".env").write_text("LAB=synthetic\nTELEGRAM_BOT_TOKEN=unused\n")
    args = [] if launch == "default" else ["-p", launch]
    result = _create(tmp_path, *args, "profile", "create", "fresh", "--no-skills")
    assert result.returncode == 0, result.stderr
    created = root / "profiles/fresh"
    assert not (created / "plugins/example").exists()
    assert not marker.exists()
    assert (created / ".env").read_text() == "LAB=synthetic\n"
    assert (installed / "plugin.yaml").read_text() == "name: example\n"
