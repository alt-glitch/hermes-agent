"""`hermes update` on a real git checkout with a local origin: every run ends on the new code answering or
back on the old one, local edits survive, one update at a time.

The checkout's `pm` is a stand-in (another package, outside this one): its `install` writes a launcher whose
`config path` answers or fails as a `MODE` file in the commit says, so each commit decides how its own install
goes, as a real tree's `pm install` does.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from hermes.core.fs import FileLock
from hermes.services.update import EXIT_HELD, Run, Tree, check, hand_off, update

_PM = """
import pathlib, sys
def main(argv):
    root = pathlib.Path(__file__).resolve().parents[2]
    mode = (root / "MODE").read_text().strip()
    if mode == "fail-install":
        print("error: the environment could not be built")
        return 1
    launcher = root / ".hermes" / "bin" / "hermes"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    code = 1 if mode == "fail-verify" else 0
    calls = root / ".hermes" / "calls"
    launcher.write_text(
        f"#!/bin/sh\\n# pm._boot\\necho \\"$HERMES_HOME $*\\" >> {calls}\\necho {mode}\\nexit {code}\\n"
    )
    launcher.chmod(0o755)
    print("✓ venv")
    return 0
"""


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(work: Path, mode: str, note: str) -> str:
    (work / "MODE").write_text(mode + "\n")
    (work / "NOTES").write_text((work / "NOTES").read_text() + note + "\n" if (work / "NOTES").exists() else note)
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", note)
    _git(work, "push", "-q", "origin", "HEAD:main")
    return _git(work, "rev-parse", "HEAD")


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, Path, Tree]:
    origin, work, user = tmp_path / "origin.git", tmp_path / "work", tmp_path / "home" / "hermes-agent"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    (work / "src" / "pm").mkdir(parents=True)
    (work / "src" / "pm" / "__init__.py").write_text("")
    (work / "src" / "pm" / "cli.py").write_text(_PM)
    (work / ".gitignore").write_text("/.hermes/\n__pycache__/\n")
    (work / "tracked.txt").write_text("line one\n")
    _commit(work, "ok", "first")
    _git(tmp_path, "clone", "-q", str(origin), str(user))
    tree = Tree(user)
    assert tree.install(sys.executable, {"PATH": "/usr/bin:/bin"}, lambda _: None).ok
    return work, tmp_path / "home", tree


def _run(tree: Tree, home: Path, channel: str = "main", snapshot: Callable[[], str | None] | None = None) -> Run:
    run = Run(
        tree=tree,
        home=home,
        root=home,
        channel="main",
        branch="main",
        origin="o",
        official=False,
        keep_stash=False,
        restart_gateway=True,
        python=sys.executable,
        environ={"PATH": "/usr/bin:/bin"},
        label=lambda: tree.short(),
        argv=("update",),
    )
    return run._replace(channel=channel, snapshot=snapshot)


def _update(
    tree: Tree,
    home: Path,
    channel: str = "main",
    snapshot: Callable[[Callable[[str], None]], str | None] | None = None,
) -> tuple[int, str]:
    lines: list[str] = []
    code = update(_run(tree, home, channel, snapshot), lines.append)
    return code, "\n".join(lines)


def test_moves_forward_and_installs(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert tree.head() == target and "✓ Update complete!" in out
    assert "→ Found 1 new commit(s)" in out
    receipts = list((home / "logs" / "update_receipts").glob("update_*.json"))
    assert len(receipts) == 1 and '"outcome": "success"' in receipts[0].read_text()
    assert not (home / ".hermes-update-in-progress").exists()
    again, out = _update(tree, home)
    assert again == 0 and "Up to date with your fork" in out


@pytest.mark.parametrize("mode", ["fail-install", "fail-verify"])
def test_a_target_that_does_not_install_puts_the_old_code_back(setup: tuple[Path, Path, Tree], mode: str) -> None:
    work, home, tree = setup
    before = tree.head()
    _commit(work, mode, "broken")
    code, out = _update(tree, home)
    assert code == 1, out
    assert tree.head() == before
    assert tree.answers({"PATH": "/usr/bin:/bin"}).ok  # the old launcher, reinstalled, answers
    assert "is back on" in out


def test_a_running_gateway_is_restarted_on_the_new_code(setup: tuple[Path, Path, Tree]) -> None:
    """The call agreed with the gateway lead: the new launcher's `gateway restart --detach`, with the home, once."""
    work, home, tree = setup
    gateway = subprocess.Popen(["sleep", "30"])
    try:
        (home / "gateway_state.json").write_text(f'{{"gateway_state": "running", "pid": {gateway.pid}}}')
        _commit(work, "ok", "second")
        code, out = _update(tree, home)
        assert code == 0, out
        calls = (tree.root / ".hermes" / "calls").read_text().splitlines()
        assert calls.count(f"{home} gateway restart --detach") == 1, calls
        assert "Gateway restarted on the new version" in out
    finally:
        gateway.kill()
        gateway.wait()
    (tree.root / ".hermes" / "calls").unlink()
    _commit(work, "ok", "third")
    code, out = _update(tree, home)  # its pid is gone: nothing to restart
    assert code == 0 and "gateway restart" not in (tree.root / ".hermes" / "calls").read_text()


def test_local_edits_ride_along_or_stay_in_the_stash(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    (tree.root / "tracked.txt").write_text("line one\nmy edit\n")
    _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert (tree.root / "tracked.txt").read_text() == "line one\nmy edit\n"
    (work / "tracked.txt").write_text("upstream rewrote it\n")
    _commit(work, "ok", "third")
    code, out = _update(tree, home)
    assert code == 1, out  # partial: the code moved, the edits wait in the stash
    assert (tree.root / "tracked.txt").read_text() == "upstream rewrote it\n"
    assert "saved in git stash" in out
    assert "my edit" in _git(tree.root, "stash", "show", "-p")
    assert "Update complete" not in out


def test_one_update_at_a_time(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _commit(work, "ok", "second")
    with FileLock(tree.root / ".git" / "hermes-update.lock"):  # held here; the update runs in another process
        held = _held_in_child(tree, home)
    assert held == EXIT_HELD
    assert _update(tree, home)[0] == 0  # free again


def _held_in_child(tree: Tree, home: Path) -> int:
    script = (
        "import sys; from pathlib import Path; from hermes.services.update import Run, Tree, update\n"
        f"t = Tree(Path({str(tree.root)!r}))\n"
        f"r = Run(tree=t, home=Path({str(home)!r}), root=Path({str(home)!r}), channel='main', branch='main', "
        "origin='o', official=False, keep_stash=False, restart_gateway=False, python=sys.executable, "
        "environ={}, label=lambda: '', argv=())\n"
        "sys.exit(update(r, print))\n"
    )
    return subprocess.run([sys.executable, "-c", script], capture_output=True, text=True).returncode


def test_local_commits_stay_reachable(setup: tuple[Path, Path, Tree]) -> None:
    """The update moves past local commits (as `main` does) but never loses them: a ref still reaches them."""
    work, home, tree = setup
    (tree.root / "mine.txt").write_text("x")
    _git(tree.root, "add", "mine.txt")
    _git(tree.root, "commit", "-qm", "mine")
    mine = tree.head()
    _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert _git(tree.root, "for-each-ref", "--contains", mine, "--format=%(refname)").startswith(
        "refs/hermes-update-backups/diverged-main-"
    )


def test_check_and_stable_channel(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    released = _commit(work, "ok", "release")
    _git(work, "tag", "v1.2.0")
    _git(work, "tag", "v1.10.0", released)
    _git(work, "push", "-q", "origin", "--tags")
    _commit(work, "ok", "unreleased")
    lines: list[str] = []
    assert check(tree, "main", "main", "git.x", lines.append, as_json=False) == 0
    assert "⚕ Update available: 2 commits behind origin/main." in lines
    code, out = _update(tree, home, channel="stable")
    assert code == 0, out
    assert tree.head() == released  # v1.10.0 > v1.2.0, and never the unreleased tip


def test_desktop_hand_off_waits_for_the_app_then_starts_it_again(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    target = _commit(work, "ok", "second")
    # The app is not this process's child (as in life: a zombie child would look alive to the wait).
    app_pid = int(
        subprocess.run(
            ["sh", "-c", "sleep 0.5 >/dev/null 2>&1 & echo $!"], capture_output=True, text=True, check=True
        ).stdout
    )
    relaunched = home / "relaunched"
    script = home / "app.sh"
    script.write_text(f'#!/bin/sh\necho "$@" > {relaunched}\n')
    script.chmod(0o755)
    lines: list[str] = []
    code = hand_off(_run(tree, home), app_pid, str(script), ("--after-update",), lines.append)
    assert code == 0 and tree.head() == target, lines
    for _ in range(100):
        if relaunched.exists():
            break
        time.sleep(0.05)
    assert relaunched.read_text().strip() == "--after-update"


def test_the_pre_update_snapshot_keeps_one_and_never_the_users_own(setup: tuple[Path, Path, Tree]) -> None:
    from hermes.services.backup import take_snapshot

    work, home, tree = setup
    (home / "config.yaml").write_text("model:\n  default: x\n")
    (home / "state.db").write_bytes(b"x" * 2048)  # over this test's cap: skipped, named in the manifest
    mine = take_snapshot(home, "mine")
    assert mine is not None

    def snap(say: Callable[[str], None]) -> str | None:
        taken = take_snapshot(home, "pre-update", keep=1, max_file_size=1024, prune_label_only=True)
        if taken:
            say(f"◆ Pre-update snapshot: {taken.id}")
        return taken.id if taken else None

    _commit(work, "ok", "second")
    code, out = _update(tree, home, snapshot=snap)
    assert code == 0 and "◆ Pre-update snapshot: " in out, out
    first = out.split("◆ Pre-update snapshot: ")[1].splitlines()[0]
    _commit(work, "ok", "third")
    time.sleep(1.1)  # snapshot ids are stamped to the second
    code, out = _update(tree, home, snapshot=snap)
    second = out.split("◆ Pre-update snapshot: ")[1].splitlines()[0]
    kept = sorted(p.name for p in (home / "state-snapshots").iterdir() if not p.name.startswith("."))
    assert kept == sorted([mine.id, second]) and first not in kept
    manifest = (home / "state-snapshots" / second / "manifest.json").read_text()
    assert '"state.db"' in manifest.split('"oversized_skipped"')[1]


def test_a_full_pre_update_backup_saves_every_profile_and_a_zip(setup: tuple[Path, Path, Tree]) -> None:
    """`updates.pre_update_backup: full`: a snapshot of the invoking home and of each sibling profile, then a zip
    of the root under `backups/` (restorable with `hermes import`), the newest `backup_keep` kept."""
    from hermes.services.update.backups import Mode, save

    work, home, tree = setup
    (home / "config.yaml").write_text("model:\n  default: x\n")
    for name in ("alpha", "beta"):
        (home / "profiles" / name).mkdir(parents=True)
        (home / "profiles" / name / "config.yaml").write_text(f"model:\n  default: {name}\n")
    zips = home / "backups"
    zips.mkdir()
    for stamp in ("2020-01-01-000000", "2020-01-02-000000"):
        (zips / f"pre-update-{stamp}.zip").write_bytes(b"old")
    _commit(work, "ok", "second")
    code, out = _update(tree, home, snapshot=lambda say: save(home, home, Mode.FULL, 2, say).snapshot)
    assert code == 0, out
    assert "◆ Pre-update snapshot: " in out and "◆ Sibling profile snapshot(s): alpha=" in out, out
    for name in ("alpha", "beta"):
        assert any((home / "profiles" / name / "state-snapshots").iterdir())
    kept = sorted(p.name for p in zips.glob("pre-update-*.zip"))
    assert len(kept) == 2 and kept[0] == "pre-update-2020-01-02-000000.zip", kept
    newest = zips / kept[1]
    import zipfile

    with zipfile.ZipFile(newest) as archive:
        names = archive.namelist()
    assert "config.yaml" in names and "profiles/alpha/config.yaml" in names
    assert f"Restore:  hermes import {newest}" in out


def _local_commit(tree: Tree, name: str) -> str:
    (tree.root / name).write_text(name + "\n")
    _git(tree.root, "add", name)
    _git(tree.root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", f"local {name}")
    return _git(tree.root, "rev-parse", "HEAD")


def test_local_commits_on_the_update_branch_are_kept_behind_a_rescue_ref(setup: tuple[Path, Path, Tree]) -> None:
    """`main`'s reconcile on the update branch itself: the old HEAD behind `refs/hermes-update-backups/diverged-
    main-*`, the commits counted and named, then the checkout reset to the target."""
    work, home, tree = setup
    mine = _local_commit(tree, "local.txt")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert tree.head() == target
    refs = _git(tree.root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/hermes-update-backups/")
    assert refs.startswith("refs/hermes-update-backups/diverged-main-") and refs.endswith(mine), refs
    assert "1 commit(s) not on origin/main leave the branch" in out, out
    assert "resetting to match remote" in out


def test_local_commits_on_a_branch_of_their_own_are_merged(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _git(tree.root, "checkout", "-q", "-b", "mine", "--track", "origin/main")
    mine = _local_commit(tree, "local.txt")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    head = tree.head()
    assert head not in (mine, target)
    parents = _git(tree.root, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    assert sorted(parents) == sorted([mine, target]), parents
    assert "Checkout is on custom branch 'mine'" in out
    assert _git(tree.root, "tag", "--list", "pre-update-*")


def test_a_merge_conflict_stops_with_nothing_changed(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _git(tree.root, "checkout", "-q", "-b", "mine", "--track", "origin/main")
    (tree.root / "NOTES").write_text("mine\n")
    _git(tree.root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "local notes")
    mine = _git(tree.root, "rev-parse", "HEAD")
    _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 1 and "Merge conflict between local commits and upstream" in out, out
    assert tree.head() == mine and not _git(tree.root, "status", "--porcelain", "--untracked-files=no")
