"""Exercise profile mutation guards and failed operations through the real CLI."""

import subprocess
import sys
from pathlib import Path

import pytest

HERMES = Path(sys.executable).parent / "hermes"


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
    "create as a clone of logins": ("h/auth.json", "{}", ["profile", "create", "job", "--clone-all"]),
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
