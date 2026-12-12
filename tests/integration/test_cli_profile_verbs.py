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
    "create on a named endpoint": ("h/config.yaml", "model: {default: m, provider: lab}\nproviders: {lab: {}}\n",
                                   ["profile", "create", "job"]),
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
