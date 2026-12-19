"""`packaging/install.sh` as users run it: a real sh, real git, real files.

Always: the scripts parse (sh, dash, bash; shellcheck when present), Hermes-Setup's stage
protocol answers in both installers' shape, and a stage that fails says why in its JSON frame.

With HERMES_TEST_NETWORK=1 (pm downloads the pinned tools): a fresh install from a git snapshot
of this tree into a temp home links a `hermes` that runs; a second run converges without
downloading or relinking; a new commit whose dependencies cannot install leaves the checkout at
the code that was installed, and `hermes` still runs. Temp homes live under
HERMES_PACKAGING_TMP (default: pytest's tmp_path).
"""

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


def _holders(root: Path) -> str:
    """The processes whose working directory, executable or arguments are under `root`."""
    found = []
    for proc in Path("/proc").iterdir():
        try:
            cwd, exe = os.readlink(proc / "cwd"), os.readlink(proc / "exe")
            argv = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if str(root) in f"{cwd} {exe} {argv}":
            found.append(f"{proc.name} cwd={cwd} {argv[:300]}")
    return "\n".join(found)


def _survivors(root: Path, before: str) -> str:
    """What is left under `root` (with modification times), and who held it before and after."""
    if not root.exists():
        return ""
    left = [f"{p.relative_to(root)} {p.lstat().st_mtime_ns}" for p in sorted(root.rglob("*"))[:200]]
    return (f"\nleft behind:\n{chr(10).join(left)}\nprocesses before:\n{before}\nprocesses after:\n"
            f"{_holders(root)}")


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


@network
def test_hermes_update_on_a_parked_checkout_updates_main(place: Path) -> None:
    """The installed `hermes update` targets `main` whatever branch the checkout is parked on (`main`'s
    default and its parked-branch guard): a clean branch with work of its own is left alone and the checkout
    switches to `main`; `updates.parked_branch_strategy: update_in_place` merges into the branch instead, and
    `--switch-branch` switches for one run. Then the installed `hermes uninstall --yes` removes the code and
    keeps the data. Each update migrates every profile's config with the new code."""
    source = _snapshot(place / "source")
    home = place / "home"
    home.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "SHELL": "/bin/bash", "HERMES_REPO_URL": str(source),
           "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", str(place / "uv-cache")),
           "XDG_CACHE_HOME": str(place / "cache"), "GIT_CONFIG_NOSYSTEM": "1"}
    checkout = home / ".hermes" / "hermes-agent"
    link = home / ".local" / "bin" / "hermes"
    first = _sh("--non-interactive", "--skip-browser", env=env, cwd=place)
    assert first.returncode == 0, first.stdout + first.stderr
    # The person's own git identity: update_in_place writes a merge commit as them (as `main` does).
    (home / ".gitconfig").write_text("[user]\n\tname = Person\n\temail = person@example.com\n")

    def head(ref: str = "HEAD") -> str:
        return subprocess.run(["git", "-C", str(checkout), "rev-parse", ref], capture_output=True, text=True,
                              check=True).stdout.strip()

    def upstream(note: str) -> str:
        (source / "UPSTREAM.txt").write_text(note + "\n")
        _git(source, "add", "UPSTREAM.txt")
        _git(source, "commit", "-q", "-m", note)
        return subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True).stdout.strip()

    def update(*flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(link), "update", "--no-backup", "--yes", *flags], env=env, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=1800)

    # A profile still exporting traces through the variables Relay stopped reading: the update migrates it.
    (home / ".hermes" / ".env").write_text("HERMES_NEMO_RELAY_ATIF_ENABLED=true\n")
    # A sibling profile whose config an older Hermes wrote: the new code migrates it inside the update (main's
    # in-update config pass, before its safety nets and the gateway restart).
    work = home / ".hermes" / "profiles" / "work"
    work.mkdir(parents=True)
    (work / "config.yaml").write_text("_config_version: 40\nmodel:\n  default: work-model\n")
    _git(checkout, "checkout", "-q", "-b", "feature")
    (checkout / "FEATURE.txt").write_text("mine\n")
    _git(checkout, "add", "FEATURE.txt")
    _git(checkout, "commit", "-q", "-m", "work of my own")
    mine = head()
    target = upstream("second")
    switched = update()
    assert switched.returncode == 0, switched.stdout + switched.stderr
    assert "with 1 commit(s) not merged into origin/main" in switched.stdout
    assert head() == target and head("feature") == mine
    assert subprocess.run([str(link), "--version"], env=env, capture_output=True).returncode == 0
    assert "NeMo Relay exporter configuration migrated" in switched.stdout
    assert "→ Checking configuration for new options..." in switched.stdout
    assert "  ✓ Profile 'work': config format updated (v40 → v57)" in switched.stdout, switched.stdout
    assert "_config_version: 57" in (work / "config.yaml").read_text()
    assert (home / ".hermes" / "relay-plugins.toml").is_file()
    dotenv = (home / ".hermes" / ".env").read_text()
    assert "# migrated to relay-plugins.toml: HERMES_NEMO_RELAY_ATIF_ENABLED=true" in dotenv
    assert f"HERMES_NEMO_RELAY_PLUGINS_TOML={home / '.hermes' / 'relay-plugins.toml'}" in dotenv

    _git(checkout, "checkout", "-q", "feature")
    (home / ".hermes" / "config.yaml").write_text("updates:\n  parked_branch_strategy: update_in_place\n")
    target = upstream("third")
    merged = update()
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert "updating it in place from origin/main" in merged.stdout
    parents = subprocess.run(["git", "-C", str(checkout), "rev-list", "--parents", "-n", "1", "HEAD"],
                             capture_output=True, text=True, check=True).stdout.split()[1:]
    assert sorted(parents) == sorted([mine, target])

    target = upstream("fourth")
    once = update("--switch-branch")
    assert once.returncode == 0, once.stdout + once.stderr
    assert subprocess.run(["git", "-C", str(checkout), "branch", "--show-current"], capture_output=True, text=True,
                          check=True).stdout.strip() == "main"
    assert head() == target

    # The installed `hermes uninstall` removes the checkout it runs from, through its own launcher.
    def uninstall(*flags: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(link), "uninstall", *flags], env=env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=600)

    plan = uninstall("--dry-run")
    assert plan.returncode == 0 and f"Code checkout: {checkout}" in plan.stdout, plan.stdout + plan.stderr
    before = _holders(checkout)
    gone = uninstall("--yes")
    assert gone.returncode == 0, gone.stdout + gone.stderr + _survivors(checkout, before)
    assert "Traceback" not in gone.stdout + gone.stderr
    assert not checkout.exists() and not link.is_symlink(), gone.stdout + _survivors(checkout, before)
    assert (home / ".hermes" / "config.yaml").is_file() and (home / ".hermes" / "relay-plugins.toml").is_file()
    assert "Your configuration and data have been preserved:" in gone.stdout
