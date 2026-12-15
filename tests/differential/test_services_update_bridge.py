"""A real `main` install runs `hermes update` onto this tree, offline: it ends on this tree working, or
back on `main` working with a message saying why. Either way the user's home keeps its data.

The install, and how commands run as its user with no network, is `main_install.py`'s.
"""

import json
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from main_install import MAIN_COMMIT, REPO, Install, changed, publish, user_data


@pytest.fixture
def install(tmp_path: Path) -> Iterator[Install]:
    made = Install.fresh(tmp_path)
    yield made
    made.remove()


def test_main_update_ends_on_this_tree(install: Install, tmp_path: Path) -> None:
    short = publish(install, tmp_path, break_lock=False)
    before = user_data(install.home)
    update = install.hermes("update", "-y")
    assert update.returncode == 0, update.stdout + update.stderr
    assert "Hermes now runs the new codebase" in update.stdout
    version = install.hermes("--version", timeout=120)
    assert version.returncode == 0 and f"vgit.{short}" in version.stdout, version.stdout + version.stderr
    launcher = (install.checkout / ".hermes/bin/hermes").read_text(encoding="utf-8")
    assert "pm.environments.boot" in launcher
    assert changed(before, user_data(install.home)) == []


def test_failed_install_puts_main_back(install: Install, tmp_path: Path) -> None:
    publish(install, tmp_path, break_lock=True)
    before = user_data(install.home)
    update = install.hermes("update", "-y")
    assert update.returncode == 1, update.stdout + update.stderr
    assert f"Hermes is back on git.{MAIN_COMMIT[:7]}" in update.stdout, update.stdout
    assert "certifi" in update.stdout  # the cause is named
    assert install.head().startswith(MAIN_COMMIT)
    assert "pm.environments.boot" not in (install.checkout / ".hermes/bin/hermes").read_text(encoding="utf-8")
    # Taken before `main` runs again: `main`'s own commands then keep its machine-wide process ledger.
    assert changed(before, user_data(install.home)) == []
    answered = install.hermes("config", "path", timeout=600)
    assert answered.returncode == 0, answered.stdout + answered.stderr


def _desktop_reads(home: Path, since_ms: int, check_stdout: str) -> dict[str, object]:
    """What the desktop app makes of our output: its own `parseCheck` and `handoffOutcome`, run by bun."""
    desktop = REPO / "apps/desktop/main"
    script = (
        f"import {{ parseCheck }} from '{desktop}/updates/handoff.ts'\n"
        f"import {{ handoffOutcome }} from '{desktop}/updates/report.ts'\n"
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
    return json.loads(run.stdout)


def _desktop_hands_off(install: Install) -> subprocess.CompletedProcess[str]:
    """The desktop's two calls as its main process makes them: `--check --json`, then the detached hand-off
    with output appended to `logs/desktop-update-handoff.log`, waiting on the app's pid (a `sleep` here)."""
    live = install.mounted
    hermes = live / "user/.local/bin/hermes"
    log = live / "home/logs/desktop-update-handoff.log"
    app = install.root / "app.sh"
    app.write_text(f'#!/bin/sh\necho "$@" > {live}/relaunched\n', encoding="utf-8")
    app.chmod(0o755)
    script = (
        f"{hermes} update --check --json > {live}/check.out 2>&1; echo $? > {live}/check.code; "
        f"sleep 2 & app=$!; mkdir -p {log.parent}; "
        f"{hermes} update --desktop-handoff --desktop-pid $app --relaunch {live}/app.sh --relaunch-arg=--after "
        f">> {log} 2>&1; echo $? > {live}/handoff.code; "
        f"for i in 1 2 3 4 5 6 7 8 9 10; do [ -f {live}/relaunched ] && break; sleep 0.5; done"
    )
    return install.run("sh", "-c", script, timeout=1800)


@pytest.mark.parametrize("target", ["installs", "breaks"])
def test_desktop_update_through_the_real_command(install: Install, tmp_path: Path, target: str) -> None:
    """`plans/desktop-main.md`'s hand-off, end to end: a `main` install crosses to this tree, a newer commit
    appears upstream, and the desktop's own parsers read our `--check --json` and the hand-off's receipt."""
    publish(install, tmp_path / "first", break_lock=False)
    assert install.hermes("update", "-y").returncode == 0
    newer = publish(install, tmp_path / "second", break_lock=target == "breaks", on_top=True)
    since_ms = int(time.time() * 1000)
    ran = _desktop_hands_off(install)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    live = install.root
    check_out = (live / "check.out").read_text(encoding="utf-8")
    assert (live / "check.code").read_text().strip() == "0", check_out
    seen = _desktop_reads(install.home, since_ms, check_out)
    check = seen["check"]
    assert isinstance(check, dict) and check["available"] is True, check_out
    assert str(check["latest"]).startswith(newer), check_out
    assert (live / "relaunched").read_text().strip() == "--after"
    log = (install.home / "logs/desktop-update-handoff.log").read_text(encoding="utf-8")
    head = install.head()
    if target == "installs":
        assert (live / "handoff.code").read_text().strip() == "0", log
        assert seen["outcome"] == {"ok": True, "detail": None}, log
        assert head.startswith(newer)
    else:
        assert (live / "handoff.code").read_text().strip() == "1", log
        outcome = seen["outcome"]
        assert isinstance(outcome, dict) and outcome["ok"] is False and "certifi" in str(outcome["detail"]), log
        assert not head.startswith(newer)
    version = install.hermes("--version", timeout=120)
    assert version.returncode == 0, version.stdout + version.stderr


def test_main_launcher_left_over_a_moved_checkout_finishes_the_move(install: Install, tmp_path: Path) -> None:
    """The crossing was interrupted after git moved the tree (killed, power lost): the next `hermes`,
    still `main`'s launcher, installs this tree and runs the command on it (`hermes_bootstrap.py`)."""
    short = publish(install, tmp_path, break_lock=False)
    checkout = str(install.inside(install.checkout))
    moved = install.run("sh", "-c", f"git -C {checkout} fetch -q origin && git -C {checkout} merge -q --ff-only "
                        "origin/main", timeout=300)
    assert moved.returncode == 0, moved.stdout + moved.stderr
    version = install.hermes("--version")
    assert version.returncode == 0, version.stdout + version.stderr
    assert "Finishing the update to the new Hermes" in version.stdout
    assert f"vgit.{short}" in version.stdout
    acp = install.run(str(install.mounted / "user/.local/bin/hermes-acp"), "--version", timeout=120)
    assert acp.returncode == 0 and acp.stdout.strip() == f"git.{short}", acp.stdout + acp.stderr
