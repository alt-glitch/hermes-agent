"""`packaging/install.sh` as users run it: a real sh, real git, real files.

Always: the scripts parse (sh, dash, bash; shellcheck when present), Hermes-Setup's stage
protocol answers in both installers' shape, and a stage that fails says why in its JSON frame.

With HERMES_TEST_NETWORK=1 (pm downloads the pinned tools): a fresh install from a git snapshot
of this tree into a temp home links a `hermes` that runs; a second run converges without
downloading or relinking; a new commit whose dependencies cannot install leaves the checkout at
the code that was installed, and `hermes` still runs. Temp homes live under
HERMES_PACKAGING_TMP (default: pytest's tmp_path).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGING = REPO / "packaging"
INSTALL_SH = PACKAGING / "install.sh"
SHELL_SCRIPTS = [INSTALL_SH, PACKAGING / "termux" / "build-deb.sh", PACKAGING / "bundle" / "build.sh",
                 *sorted((PACKAGING / "docker").glob("*.sh")), PACKAGING / "docker" / "hermes"]
network = pytest.mark.skipif(os.environ.get("HERMES_TEST_NETWORK") != "1",
                             reason="downloads the pinned tools; set HERMES_TEST_NETWORK=1")


def _sh(*args: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", str(INSTALL_SH), *args], capture_output=True, text=True, env=env, cwd=cwd)


@pytest.mark.parametrize("shell", ["sh", "dash", "bash"])
def test_scripts_parse(shell: str) -> None:
    if shutil.which(shell) is None:
        pytest.skip(f"no {shell}")
    for script in SHELL_SCRIPTS:
        subprocess.run([shell, "-n", str(script)], check=True)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="no shellcheck")
def test_shellcheck_is_clean() -> None:
    subprocess.run(["shellcheck", "-s", "sh", *map(str, SHELL_SCRIPTS)], check=True)
    subprocess.run(["shellcheck", str(PACKAGING / "activate")], check=True)


def test_manifest_lists_the_same_stages_as_install_ps1() -> None:
    manifest = json.loads(_sh("--manifest").stdout)
    assert manifest["protocol_version"] == 1
    names = [stage["name"] for stage in manifest["stages"]]
    ps1 = (PACKAGING / "install.ps1").read_text(encoding="utf-8")
    declared = re.search(r"^\$Stages = @\((.*)\)$", ps1, re.M)
    assert declared, "install.ps1 lost its $Stages line"
    ps1_names = re.findall(r"'([a-z-]+)'", declared.group(1))
    assert names == ps1_names
    assert {s["name"] for s in manifest["stages"] if s["needs_user_input"]} == {"setup", "gateway"}


def test_a_stage_answers_with_one_json_frame() -> None:
    skipped = _sh("-Stage", "setup", "-NonInteractive", "-Json")
    assert skipped.returncode == 0
    assert json.loads(skipped.stdout.splitlines()[-1]) == {
        "ok": True, "stage": "setup", "skipped": True, "reason": "needs user input"}
    unknown = _sh("--stage", "nope", "--json")
    assert unknown.returncode == 1
    assert json.loads(unknown.stdout.splitlines()[-1]) == {
        "ok": False, "stage": "nope", "skipped": False, "reason": "unknown stage: nope"}


def _snapshot(dest: Path) -> Path:
    """This tree as it is now (tracked and untracked, not ignored) committed to a new repository."""
    files = subprocess.run(["git", "-C", str(REPO), "ls-files", "-co", "--exclude-standard", "-z"],
                           capture_output=True, check=True).stdout.split(b"\0")
    for name in filter(None, files):
        source = REPO / os.fsdecode(name)
        if source.is_file():
            target = dest / os.fsdecode(name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)
    _git(dest, "init", "-q", "-b", "main")
    _git(dest, "add", "-A")
    _git(dest, "commit", "-q", "-m", "snapshot")
    return dest


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True)


@pytest.fixture
def place(tmp_path: Path) -> Path:
    base = os.environ.get("HERMES_PACKAGING_TMP")
    if not base:
        return tmp_path
    path = Path(base) / f"pkg-test-{os.getpid()}"
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


@network
def test_install_twice_then_survive_a_broken_update(place: Path) -> None:
    source = _snapshot(place / "source")
    home = place / "home"
    home.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "SHELL": "/bin/bash", "HERMES_REPO_URL": str(source),
           "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", str(place / "uv-cache")),
           "XDG_CACHE_HOME": str(place / "cache")}
    checkout = home / ".hermes" / "hermes-agent"
    link = home / ".local" / "bin" / "hermes"

    first = _sh("--non-interactive", "--skip-browser", env=env, cwd=place)
    assert first.returncode == 0, first.stdout + first.stderr
    assert link.resolve() == (checkout / ".hermes" / "bin" / "hermes").resolve()
    assert subprocess.run([str(link), "--version"], env=env, capture_output=True).returncode == 0

    store = home / ".hermes" / "tools"
    # Entries and store.json; pm's lock files are touched by every run that takes them.
    before = {p.name: p.stat().st_mtime_ns for p in store.iterdir() if not p.name.startswith(".")}
    link_stat, marker = link.lstat(), (checkout / ".hermes-bootstrap-complete").stat()
    second = _sh("--non-interactive", "--skip-browser", env=env, cwd=place)
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Downloading" not in second.stdout
    assert {p.name: p.stat().st_mtime_ns for p in store.iterdir() if p.name in before} == before
    assert link.lstat().st_ino == link_stat.st_ino
    assert (checkout / ".hermes-bootstrap-complete").stat().st_mtime_ns == marker.st_mtime_ns

    installed = subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                               capture_output=True, text=True, check=True).stdout
    with (source / "uv.lock").open("a", encoding="utf-8") as lock:
        lock.write('\n[[package]]\nname = "broken"\n')
    _git(source, "commit", "-q", "-am", "an update whose dependencies cannot install")
    broken = _sh("--non-interactive", "--skip-browser", env=env, cwd=place)
    assert broken.returncode == 1
    assert subprocess.run(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout == installed
    assert subprocess.run([str(link), "--version"], env=env, capture_output=True).returncode == 0
