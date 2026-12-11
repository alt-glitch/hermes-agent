"""A real `main` install runs `hermes update` onto this tree, offline: it ends on this tree working, or
back on `main` working with a message saying why. Either way the user's home keeps its data.

Needs a prepared sandbox (`HERMES_BRIDGE_SANDBOX`, skipped without it), built once with network:
- `upstream.git`: a bare clone of this repository (it holds `main`'s commit 770108ef16 and this tree);
- `s1-pristine/{home,user,store}`: `main` installed from `upstream.git` into `home/hermes-agent` by
  `main`'s own steps (`python -m pm.cli install`, then `hermes_cli/source_completion.py`), `HOME=user`,
  `HERMES_RUNTIME_DIR=store`. Its launchers hold absolute paths, so runs happen in `s1/` beside it;
- `sbx.sh CMD...`: CMD as that user with no network (a new network namespace with loopback only);
- `links/`: wheels for the build backend (`setuptools`, `wheel`) uv resolves without an index.
The one at `_refs/tmp/services/bridge/` was built that way (see `plans/services.md`, slice U).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SANDBOX = Path(os.environ.get("HERMES_BRIDGE_SANDBOX", "/nonexistent"))
MAIN_COMMIT = "770108ef16"
REPO = Path(__file__).resolve().parents[2]
#: What `main`'s updater and the install itself own and rewrite; everything else in the home is the user's.
_NOT_USER_DATA = (
    "hermes-agent",
    "installs",
    "cache",
    "logs",
    "state-snapshots",
    "source-checks",
    "backups",
    ".hermes-update-in-progress",
    ".update_exit_code",
)

pytestmark = pytest.mark.skipif(not (SANDBOX / "s1-pristine").is_dir(), reason="HERMES_BRIDGE_SANDBOX not prepared")


def _reset() -> Path:
    live, pristine = SANDBOX / "s1", SANDBOX / "s1-pristine"
    for part in ("home", "user", "store"):
        if (live / part).exists():
            shutil.rmtree(live / part)
    # Real copies: `main`'s update lock refuses a hard-linked lock file. The store's entries never change.
    shutil.copytree(pristine / "home", live / "home", symlinks=True)
    shutil.copytree(pristine / "user", live / "user", symlinks=True)
    subprocess.run(["cp", "-al", str(pristine / "store"), str(live / "store")], check=True)
    return live


def _publish(tmp_path: Path, *, break_lock: bool, on_top: bool = False) -> str:
    """Make this tree (its HEAD plus the working copy of the update package) upstream's `main`; `on_top`: one
    more commit on upstream's current `main` instead (a release after the one already installed)."""
    clone = tmp_path / "target"
    subprocess.run(["git", "clone", "-q", "--no-checkout", str(SANDBOX / "upstream.git"), str(clone)], check=True)
    git = ["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@t"]
    if on_top:
        subprocess.run([*git, "checkout", "-q", "main"], check=True)
    else:
        subprocess.run([*git, "fetch", "-q", str(REPO), "HEAD"], check=True)
        subprocess.run([*git, "checkout", "-q", "-B", "main", "FETCH_HEAD"], check=True)
    for relative in ("hermes_cli/update_completion.py", "hermes_bootstrap.py", "src/hermes/services/update"):
        source, target = REPO / relative, clone / relative
        if source.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(source, target)
    if break_lock:  # a locked wheel at a version no cache here holds: an offline user meeting new deps
        lock = clone / "uv.lock"
        text = lock.read_text(encoding="utf-8")
        text = text.replace('name = "certifi"\nversion = "2026.10.19"', 'name = "certifi"\nversion = "2099.1.1"', 1)
        lock.write_text(text.replace("certifi-2026.10.19", "certifi-2099.1.1"), encoding="utf-8")
    subprocess.run([*git, "add", "-A", "."], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "test target"], check=True)
    subprocess.run([*git, "push", "-q", "-f", str(SANDBOX / "upstream.git"), "HEAD:main"], check=True)
    return subprocess.run(
        [*git, "rev-parse", "--short=7", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def _hermes(live: Path, *args: str, timeout: float = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SANDBOX / "sbx.sh"), str(live / "user/.local/bin/hermes"), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "S": "s1"},
    )


def _user_data(home: Path) -> dict[str, str]:
    digests = {}
    for path in sorted(home.rglob("*")):
        relative = path.relative_to(home)
        if relative.parts[0] in _NOT_USER_DATA or not path.is_file() or path.is_symlink():
            continue
        if path.suffix in (".lock", ".pid") or path.name.endswith(("-wal", "-shm")):
            continue
        digests[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digests


def _changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))


def test_main_update_ends_on_this_tree(tmp_path: Path) -> None:
    short = _publish(tmp_path, break_lock=False)
    live = _reset()
    before = _user_data(live / "home")
    update = _hermes(live, "update", "-y")
    assert update.returncode == 0, update.stdout + update.stderr
    assert "Hermes now runs the new codebase" in update.stdout
    version = _hermes(live, "--version", timeout=120)
    assert version.returncode == 0 and f"vgit.{short}" in version.stdout, version.stdout + version.stderr
    launcher = (live / "home/hermes-agent/.hermes/bin/hermes").read_text(encoding="utf-8")
    assert "pm.environments.boot" in launcher
    assert _changed(before, _user_data(live / "home")) == []


def test_failed_install_puts_main_back(tmp_path: Path) -> None:
    _publish(tmp_path, break_lock=True)
    live = _reset()
    before = _user_data(live / "home")
    update = _hermes(live, "update", "-y")
    assert update.returncode == 1, update.stdout + update.stderr
    assert f"Hermes is back on git.{MAIN_COMMIT[:7]}" in update.stdout, update.stdout
    assert "certifi" in update.stdout  # the cause is named
    head = subprocess.run(
        ["git", "-C", str(live / "home/hermes-agent"), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout
    assert head.startswith(MAIN_COMMIT)
    answered = _hermes(live, "config", "path", timeout=600)
    assert answered.returncode == 0, answered.stdout + answered.stderr
    assert "pm.environments.boot" not in (live / "home/hermes-agent/.hermes/bin/hermes").read_text(encoding="utf-8")
    assert _changed(before, _user_data(live / "home")) == []


def _desktop_reads(home: Path, since_ms: int, check_stdout: str) -> dict[str, object]:
    """What the desktop app makes of our output: its own `parseCheck` and `handoffOutcome`, run by bun."""
    desktop = REPO / "apps/desktop/main"
    script = (
        f"import {{ parseCheck }} from '{desktop}/update-handoff.ts'\n"
        f"import {{ handoffOutcome }} from '{desktop}/update-report.ts'\n"
        f"const check = parseCheck(await Bun.stdin.text())\n"
        f"console.log(JSON.stringify({{ check, outcome: handoffOutcome({str(home)!r}, {since_ms}) }}))\n"
    )
    run = subprocess.run(
        ["bun", "--no-install", "-e", script],
        input=check_stdout,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO / "apps/desktop",
    )
    assert run.returncode == 0, run.stderr
    import json

    return json.loads(run.stdout)


def _desktop_hands_off(live: Path) -> subprocess.CompletedProcess[str]:
    """The desktop's two calls as its main process makes them: `--check --json`, then the detached hand-off
    with output appended to `logs/desktop-update-handoff.log`, waiting on the app's pid (a `sleep` here)."""
    hermes = live / "user/.local/bin/hermes"
    log = live / "home/logs/desktop-update-handoff.log"
    app = live / "app.sh"
    app.write_text(f'#!/bin/sh\necho "$@" > {live}/relaunched\n', encoding="utf-8")
    app.chmod(0o755)
    script = (
        f"{hermes} update --check --json > {live}/check.out 2>&1; echo $? > {live}/check.code; "
        f"sleep 2 & app=$!; mkdir -p {log.parent}; "
        f"{hermes} update --desktop-handoff --desktop-pid $app --relaunch {app} --relaunch-arg=--after "
        f">> {log} 2>&1; echo $? > {live}/handoff.code; "
        f"for i in 1 2 3 4 5 6 7 8 9 10; do [ -f {live}/relaunched ] && break; sleep 0.5; done"
    )
    return subprocess.run(
        [str(SANDBOX / "sbx.sh"), "sh", "-c", script],
        capture_output=True,
        text=True,
        timeout=1800,
        stdin=subprocess.DEVNULL,
        env={**os.environ, "S": "s1"},
    )


@pytest.mark.parametrize("target", ["installs", "breaks"])
def test_desktop_update_through_the_real_command(tmp_path: Path, target: str) -> None:
    """`plans/desktop-main.md`'s hand-off, end to end: a `main` install crosses to this tree, a newer commit
    appears upstream, and the desktop's own parsers read our `--check --json` and the hand-off's receipt."""
    import time

    _publish(tmp_path / "first", break_lock=False)
    live = _reset()
    assert _hermes(live, "update", "-y").returncode == 0
    for name in ("check.out", "check.code", "handoff.code", "relaunched"):
        (live / name).unlink(missing_ok=True)
    newer = _publish(tmp_path / "second", break_lock=target == "breaks", on_top=True)
    since_ms = int(time.time() * 1000)
    ran = _desktop_hands_off(live)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    check_out = (live / "check.out").read_text(encoding="utf-8")
    assert (live / "check.code").read_text().strip() == "0", check_out
    seen = _desktop_reads(live / "home", since_ms, check_out)
    check = seen["check"]
    assert isinstance(check, dict) and check["available"] is True, check_out
    assert str(check["latest"]).startswith(newer), check_out
    assert (live / "relaunched").read_text().strip() == "--after"
    log = (live / "home/logs/desktop-update-handoff.log").read_text(encoding="utf-8")
    head = subprocess.run(
        ["git", "-C", str(live / "home/hermes-agent"), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if target == "installs":
        assert (live / "handoff.code").read_text().strip() == "0", log
        assert seen["outcome"] == {"ok": True, "detail": None}, log
        assert head.startswith(newer)
    else:
        assert (live / "handoff.code").read_text().strip() == "1", log
        outcome = seen["outcome"]
        assert isinstance(outcome, dict) and outcome["ok"] is False and "certifi" in str(outcome["detail"]), log
        assert not head.startswith(newer)
    version = _hermes(live, "--version", timeout=120)
    assert version.returncode == 0, version.stdout + version.stderr


def test_main_launcher_left_over_a_moved_checkout_finishes_the_move(tmp_path: Path) -> None:
    """The crossing was interrupted after git moved the tree (killed, power lost): the next `hermes`,
    still `main`'s launcher, installs this tree and runs the command on it (`hermes_bootstrap.py`)."""
    short = _publish(tmp_path, break_lock=False)
    live = _reset()
    checkout = ["git", "-C", str(live / "home/hermes-agent")]
    subprocess.run([*checkout, "fetch", "-q", "origin"], check=True)
    subprocess.run([*checkout, "merge", "-q", "--ff-only", "origin/main"], check=True)
    version = _hermes(live, "--version")
    assert version.returncode == 0, version.stdout + version.stderr
    assert "Finishing the update to the new Hermes" in version.stdout
    assert f"vgit.{short}" in version.stdout
    acp = subprocess.run(
        [str(SANDBOX / "sbx.sh"), str(live / "user/.local/bin/hermes-acp"), "--version"],
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    assert acp.returncode == 0 and acp.stdout.strip() == f"git.{short}", acp.stdout + acp.stderr
