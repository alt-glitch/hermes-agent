"""`hermes update` on a real git checkout with a local origin: every run ends on the new code answering or
back on the old one, local edits survive, one update at a time.

The checkout's `pm` is a stand-in (another package, outside this one): its `install` writes a launcher whose
every command (`config path` among them) answers or fails as a `MODE` file in the commit says, so each commit
decides how its own install goes, as a real tree's `pm install` does.
"""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from hermes.core.fs import FileLock
from hermes.services.update import EXIT_HELD, Run, Tree, check, hand_off, update
from hermes.services.update.parked import Policy, Strategy

SWITCH = Policy()  # main's defaults: auto-switch on, strategy `switch`

_PM = """
import pathlib, sys
def main(argv):
    root = pathlib.Path(__file__).resolve().parents[2]
    mode = (root / "MODE").read_text().strip()
    if mode == "fail-install":
        print("error: the environment could not be built")
        return 1
    if mode == "drop-jobs":  # a writer in the update window: the home's scheduled jobs emptied
        (root.parent / "cron" / "jobs.json").write_text('{"jobs": []}')
    launcher = root / ".hermes" / "bin" / "hermes"
    launcher.parent.mkdir(parents=True, exist_ok=True)
    code = 1 if mode == "fail-verify" else 0
    calls = root / ".hermes" / "calls"
    # gateway-busy: `gateway restart` answers 75, the gateway's live work outlasted the command's wait
    busy = "[ \\"$1\\" = gateway ] && exit 75\\n" if mode == "gateway-busy" else ""
    # the new code's config pass: drop-jobs-on-migrate empties the home's jobs (a migration that loses them),
    # owed-migration exits 1 (the invoking profile's config could not be written)
    migrate = "[ \\"$2\\" = --migrate-configs ] && "
    if mode == "drop-jobs-on-migrate":
        busy += migrate + "printf '{\\"jobs\\": []}' > \\"$HERMES_HOME/cron/jobs.json\\"\\n"
    if mode == "owed-migration":
        busy += migrate + "echo '  ⚠ Update follow-up' && exit 1\\n"
    launcher.write_text(
        f"#!/bin/sh\\n# pm.environments.boot\\necho \\"$HERMES_HOME $*\\" >> {calls}\\n"
        f"{busy}echo {mode}\\nexit {code}\\n"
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


def _run(tree: Tree, home: Path, channel: str = "main", snapshot: Callable[[], str | None] | None = None,
         parked: Policy = SWITCH) -> Run:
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
    return run._replace(channel=channel, snapshot=snapshot, parked=parked)


def _update(
    tree: Tree,
    home: Path,
    channel: str = "main",
    snapshot: Callable[[Callable[[str], None]], str | None] | None = None,
    parked: Policy = SWITCH,
) -> tuple[int, str]:
    lines: list[str] = []
    code = update(_run(tree, home, channel, snapshot, parked), lines.append)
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


def test_the_new_code_prepares_plugin_packages_before_the_gateway_restarts(setup: tuple[Path, Path, Tree]) -> None:
    """(plugins S6) The new launcher's `update --prepare-plugins`, once, after it answers and before the gateway
    restart, so the restarted gateway finds every enabled plugin's packages built (`main` built them inside its
    update). Its failure is a warning and a receipt step, never a failed update (`main`'s plugin_eviction rule)."""
    work, home, tree = setup
    gateway = subprocess.Popen(["sleep", "30"])
    try:
        (home / "gateway_state.json").write_text(f'{{"gateway_state": "running", "pid": {gateway.pid}}}')
        _commit(work, "ok", "second")
        code, out = _update(tree, home)
        assert code == 0, out
        calls = (tree.root / ".hermes" / "calls").read_text().splitlines()
        assert calls == [" --ignore-user-config config path", f"{home} update --sync-skills",
                         f"{home} update --migrate-configs", f"{home} update --prepare-plugins",
                         f"{home} gateway restart --detach"], calls
        receipt = json.loads(next((home / "logs" / "update_receipts").glob("update_*.json")).read_text())
        assert [s["ok"] for s in receipt["steps"] if s["name"] == "plugin_dependencies"] == [True]
        assert [s["name"] for s in receipt["steps"]].index("profile_sync") < [
            s["name"] for s in receipt["steps"]].index("config_migration")
    finally:
        gateway.kill()
        gateway.wait()


@pytest.mark.parametrize("state", ["running", "draining"])
def test_a_gateway_busy_with_live_work_restarts_once_idle_and_the_update_succeeds(
    setup: tuple[Path, Path, Tree], state: str
) -> None:
    """The gateway asked to restart while turns run says so with exit 75 and restarts itself once idle: `main`'s
    restart left pending (f7cd1f45b2), never "did not restart" and never a failed update. A gateway already
    draining toward a restart is still a running one, asked the same way."""
    work, home, tree = setup
    gateway = subprocess.Popen(["sleep", "30"])
    try:
        (home / "gateway_state.json").write_text(f'{{"gateway_state": "{state}", "pid": {gateway.pid}}}')
        _commit(work, "gateway-busy", "second")
        code, out = _update(tree, home)
        assert code == 0, out
        calls = (tree.root / ".hermes" / "calls").read_text().splitlines()
        assert calls.count(f"{home} gateway restart --detach") == 1, calls
        assert ("  ↻ Gateway still running live work — left running; it restarts itself on the new code once idle. "
                "`hermes update --force` stops it now.") in out.splitlines(), out
        assert "did not restart" not in out and "✓ Update complete!" in out
        receipt = json.loads(next((home / "logs" / "update_receipts").glob("update_*.json")).read_text())
        assert receipt["steps"][-1]["name"] == "restart" and receipt["steps"][-1]["ok"] is True
        assert receipt["steps"][-1]["pending"] is True  # restarts later: not done, not failed
    finally:
        gateway.kill()
        gateway.wait()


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
    account = {"HOME": str(home.parent)}
    code, out = _update(tree, home, snapshot=lambda say: save(home, home, Mode.FULL, 2, say, account).snapshot)
    assert code == 0, out
    # main prints the sibling profiles' names; their snapshot ids go to the receipt
    assert "◆ Pre-update snapshot: " in out and "◆ Sibling profile snapshot(s): alpha, beta\n" in out, out
    for name in ("alpha", "beta"):
        assert any((home / "profiles" / name / "state-snapshots").iterdir())
    kept = sorted(p.name for p in zips.glob("pre-update-*.zip"))
    assert len(kept) == 2 and kept[0] == "pre-update-2020-01-02-000000.zip", kept
    newest = zips / kept[1]
    import zipfile

    with zipfile.ZipFile(newest) as archive:
        names = archive.namelist()
    assert "config.yaml" in names and "profiles/alpha/config.yaml" in names
    assert f"  Saved:    ~/home/backups/{newest.name} (" in out and f"Restore:  hermes import {newest}" in out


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


IN_PLACE = Policy(strategy=Strategy.IN_PLACE)


def test_local_commits_on_a_branch_of_their_own_are_merged(setup: tuple[Path, Path, Tree]) -> None:
    """`updates.parked_branch_strategy: update_in_place`: the target is merged into the branch, tagged first."""
    work, home, tree = setup
    _git(tree.root, "checkout", "-q", "-b", "mine", "--track", "origin/main")
    mine = _local_commit(tree, "local.txt")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home, parked=IN_PLACE)
    assert code == 0, out
    head = tree.head()
    assert head not in (mine, target)
    parents = _git(tree.root, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    assert sorted(parents) == sorted([mine, target]), parents
    assert "Checkout is on custom branch 'mine'" in out
    assert "updating it in place from origin/main (no branch switch; local commits preserved)" in out
    assert _git(tree.root, "branch", "--show-current") == "mine"
    assert _git(tree.root, "tag", "--list", "pre-update-*")


def test_a_merge_conflict_stops_with_nothing_changed(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _git(tree.root, "checkout", "-q", "-b", "mine", "--track", "origin/main")
    (tree.root / "NOTES").write_text("mine\n")
    _git(tree.root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "local notes")
    mine = _git(tree.root, "rev-parse", "HEAD")
    _commit(work, "ok", "second")
    code, out = _update(tree, home, parked=IN_PLACE)
    assert code == 1 and "Merge conflict between local commits and upstream" in out, out
    assert tree.head() == mine and not _git(tree.root, "status", "--porcelain", "--untracked-files=no")


# A checkout parked on another branch (`main`'s `_apply_parked_branch_guard`; the update target is `main`).


def _park_on(tree: Tree, name: str) -> None:
    _git(tree.root, "checkout", "-q", "-b", name)


def _receipt(home: Path) -> str:
    return max((home / "logs" / "update_receipts").glob("update_*.json")).read_text()


def test_a_fully_merged_parked_branch_switches_back_and_updates(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _park_on(tree, "done-feature")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert "parked on 'done-feature' (fully merged) — switching back to main" in out
    assert _git(tree.root, "branch", "--show-current") == "main" and tree.head() == target
    assert "[main @ " in out.splitlines()[-1]


def test_unmerged_commits_stay_on_their_branch_and_the_checkout_switches(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _park_on(tree, "feature")
    mine = _local_commit(tree, "feature.txt")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert "parked on 'feature' with 1 commit(s) not merged into origin/main" in out
    assert "your commit(s) are safe on 'feature'" in out and "git checkout feature" in out
    assert ("To keep following 'feature' (a trial install of that branch), update with: "
            "hermes update --branch feature") in out
    assert _git(tree.root, "branch", "--show-current") == "main" and tree.head() == target
    assert _git(tree.root, "rev-parse", "feature") == mine  # never merged into, never moved


def test_switch_branch_overrides_update_in_place_for_one_run(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _park_on(tree, "feature")
    mine = _local_commit(tree, "feature.txt")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home, parked=IN_PLACE._replace(switch_branch=True))
    assert code == 0, out
    assert _git(tree.root, "branch", "--show-current") == "main" and tree.head() == target
    assert _git(tree.root, "rev-parse", "feature") == mine  # no merge commit written into its history
    assert "in place" not in out


def test_a_patch_equivalent_branch_counts_as_merged(setup: tuple[Path, Path, Tree]) -> None:
    """A branch whose commits landed upstream rebased or cherry-picked is merged (`git cherry`), so even
    update_in_place switches back instead of merging a duplicate."""
    work, home, tree = setup
    _park_on(tree, "landed")
    _local_commit(tree, "same.txt")
    (work / "same.txt").write_text("same.txt\n")
    _git(work, "add", "same.txt")
    _git(work, "commit", "-qm", "upstream took it")
    _git(work, "push", "-q", "origin", "HEAD:main")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home, parked=IN_PLACE)
    assert code == 0, out
    assert "(fully merged) — switching back to main" in out
    assert tree.head() == target


@pytest.mark.parametrize("why", ["dirty", "untracked", "disabled"])
def test_a_parked_branch_that_is_not_safe_to_switch_is_left_alone(setup: tuple[Path, Path, Tree], why: str) -> None:
    work, home, tree = setup
    _park_on(tree, "wip")
    before = tree.head()
    if why == "dirty":
        (tree.root / "tracked.txt").write_text("half done\n")
    elif why == "untracked":
        (tree.root / "notes.txt").write_text("mine\n")
    _commit(work, "ok", "second")
    code, out = _update(tree, home, parked=Policy(auto_switch=why != "disabled"))
    assert code == 1, out
    assert "CODE UPDATE SKIPPED — checkout is parked on 'wip'" in out
    expected = ("updates.auto_switch_parked_branch is set to false" if why == "disabled"
                else "the working tree has uncommitted changes")
    assert expected in out
    assert "1 commit(s) BEHIND origin/main" in out
    assert "update with: hermes update --branch wip" in out
    assert out.splitlines()[-1].startswith("⚠ Update finished — code update SKIPPED [wip @ ")
    assert _git(tree.root, "branch", "--show-current") == "wip" and tree.head() == before
    if why == "dirty":
        assert (tree.root / "tracked.txt").read_text() == "half done\n"
    assert not _git(tree.root, "stash", "list")
    assert '"outcome": "skipped"' in _receipt(home)


def test_a_detached_head_switches_to_main_and_keeps_its_commits(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _git(tree.root, "checkout", "-q", "--detach")
    orphan = _local_commit(tree, "detached.txt")
    target = _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 0, out
    assert "Currently on detached HEAD — switching to main for update" in out
    assert "1 commit(s) made on the detached HEAD are on no branch" in out
    refs = _git(tree.root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/hermes-update-backups/")
    assert refs.startswith("refs/hermes-update-backups/detached-main-") and refs.endswith(orphan), refs
    assert _git(tree.root, "branch", "--show-current") == "main" and tree.head() == target


def test_a_switch_whose_target_does_not_install_goes_back_to_the_branch(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    main_before = _git(tree.root, "rev-parse", "main")
    _park_on(tree, "feature")
    mine = _local_commit(tree, "feature.txt")
    _commit(work, "fail-install", "broken")
    code, out = _update(tree, home)
    assert code == 1, out
    assert _git(tree.root, "branch", "--show-current") == "feature" and tree.head() == mine
    assert _git(tree.root, "rev-parse", "main") == main_before  # the local update branch is where it was
    assert tree.answers({"PATH": "/usr/bin:/bin"}).ok
    assert "is back on" in out


def test_a_switch_that_creates_the_update_branch_removes_it_on_failure(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _park_on(tree, "feature")
    _git(tree.root, "branch", "-D", "main")
    _commit(work, "fail-install", "broken")
    code, out = _update(tree, home)
    assert code == 1, out
    assert _git(tree.root, "branch", "--show-current") == "feature"
    assert not _git(tree.root, "branch", "--list", "main")


def _release(work: Path, tag: str, mode: str = "ok") -> str:
    released = _commit(work, mode, f"release {tag}")
    _git(work, "tag", tag)
    _git(work, "push", "-q", "origin", "--tags")
    return released


def test_a_release_lands_detached_and_never_writes_to_a_branch(setup: tuple[Path, Path, Tree]) -> None:
    """The stable channel on a checkout parked on a branch with its own commits: `main` checks the release out
    detached at its commit; the branch is neither merged into nor reset, and the update branch does not move."""
    work, home, tree = setup
    main_before = _git(tree.root, "rev-parse", "main")
    _park_on(tree, "feature")
    mine = _local_commit(tree, "feature.txt")
    released = _release(work, "v1.0.0")
    _commit(work, "ok", "unreleased")
    code, out = _update(tree, home, channel="stable")
    assert code == 0, out
    assert tree.head() == released and _git(tree.root, "branch", "--show-current") == ""
    assert _git(tree.root, "rev-parse", "feature") == mine
    assert _git(tree.root, "rev-parse", "main") == main_before
    assert not _git(tree.root, "tag", "--list", "pre-update-*")
    assert "custom branch" not in out and "parked" not in out


def test_a_release_that_does_not_install_goes_back_to_the_branch(setup: tuple[Path, Path, Tree]) -> None:
    work, home, tree = setup
    _park_on(tree, "feature")
    mine = _local_commit(tree, "feature.txt")
    (tree.root / "tracked.txt").write_text("line one\nmy edit\n")
    _release(work, "v1.0.0", mode="fail-install")
    code, out = _update(tree, home, channel="stable")
    assert code == 1, out
    assert _git(tree.root, "branch", "--show-current") == "feature" and tree.head() == mine
    assert (tree.root / "tracked.txt").read_text() == "line one\nmy edit\n"  # back on the branch, then restored
    assert "is back on" in out


def test_a_merge_git_refuses_for_another_reason_is_not_called_a_conflict(
    setup: tuple[Path, Path, Tree], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person with no git identity configured, under update_in_place: git refuses to write the merge commit.
    `main` reports that as a merge conflict; the run says what git said and changes nothing."""
    work, home, tree = setup
    _git(tree.root, "checkout", "-q", "-b", "mine", "--track", "origin/main")
    mine = _local_commit(tree, "local.txt")
    _commit(work, "ok", "second")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "no-gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL", "EMAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.useConfigOnly")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
    code, out = _update(tree, home, parked=IN_PLACE)
    assert code == 1, out
    assert "Merge conflict" not in out
    assert "git could not merge origin/main into 'mine'" in out and "git: " in out
    assert tree.head() == mine and not _git(tree.root, "status", "--porcelain", "--untracked-files=no")


def test_post_update_maintenance_runs_once_the_new_code_answers(setup: tuple[Path, Path, Tree]) -> None:
    """`main`'s post-update maintenance (the Relay exporter migration): after the new code answers, before
    the gateway restarts, never on a failed update, and a failure in it is said without failing the update."""
    work, home, tree = setup
    calls: list[str] = []

    def migrate(say: Callable[[str], None]) -> None:
        calls.append(tree.short())
        say("migrated the profiles")

    _commit(work, "fail-install", "broken")
    lines: list[str] = []
    assert update(_run(tree, home)._replace(maintenance=migrate), lines.append) == 1
    assert calls == []
    target = _commit(work, "ok", "fixed")
    lines = []
    assert update(_run(tree, home)._replace(maintenance=migrate), lines.append) == 0, lines
    assert calls == [tree.short(target)] and "migrated the profiles" in lines
    assert lines.index("migrated the profiles") > lines.index("✓ Code updated!")

    def broken(_say: Callable[[str], None]) -> None:
        raise PermissionError("a profile's .env is not writable")

    _commit(work, "ok", "third")
    lines = []
    assert update(_run(tree, home)._replace(maintenance=broken), lines.append) == 0, lines
    assert "  ⚠ Post-update migration failed: a profile's .env is not writable" in lines
    steps = [step for receipt in (home / "logs" / "update_receipts").glob("update_*.json")
             for step in json.loads(receipt.read_text())["steps"] if step["name"] == "post_update_maintenance"]
    assert sorted(step["ok"] for step in steps) == [False, True]


def test_every_running_gateway_under_the_root_is_restarted_once(setup: tuple[Path, Path, Tree]) -> None:
    """`main`'s fleet restart: the default profile's gateway and a profile running its own, each once (a profile
    the default serves names the same process and is not restarted twice); `--force` interrupts live turns."""
    work, home, tree = setup
    default, own = subprocess.Popen(["sleep", "30"]), subprocess.Popen(["sleep", "30"])
    try:
        (home / "gateway_state.json").write_text(f'{{"gateway_state": "running", "pid": {default.pid}}}')
        for name, pid in (("served", default.pid), ("solo", own.pid)):
            (home / "profiles" / name).mkdir(parents=True)
            (home / "profiles" / name / "gateway_state.json").write_text(
                f'{{"gateway_state": "running", "pid": {pid}}}')
        _commit(work, "ok", "second")
        lines: list[str] = []
        assert update(_run(tree, home)._replace(interrupt=True), lines.append) == 0, lines
        calls = (tree.root / ".hermes" / "calls").read_text().splitlines()
        restarts = sorted(c for c in calls if "gateway restart" in c)
        assert restarts == sorted([f"{home} gateway restart --detach --interrupt",
                                   f"{home / 'profiles' / 'solo'} gateway restart --detach --interrupt"]), calls
        assert "  ✓ Gateway restarted on the new version (solo)" in lines
    finally:
        for process in (default, own):
            process.kill()
            process.wait()


def test_git_never_forks_a_detached_gc_or_maintenance(setup: tuple[Path, Path, Tree]) -> None:
    """`main` ea665a911d: a detached `gc --auto` the update's fetch started kept writing into `.git` while
    `hermes uninstall` removed the checkout ("Directory not empty"). git reports the configuration each call
    of the updater's runner starts with."""
    _work, _home, tree = setup
    for key in ("gc.autoDetach", "maintenance.auto"):
        assert tree.git("config", "--get", key).stdout.strip() == "false", key


def _check(tree: Tree, channel: str = "main", *, as_json: bool = False) -> tuple[int, list[str]]:
    lines: list[str] = []
    return check(tree, channel, "main", "git.x", lines.append, as_json=as_json), lines


def test_check_on_a_branch_counts_the_commits_behind_its_tip(setup: tuple[Path, Path, Tree]) -> None:
    """main's `report_rev_list_verdict`."""
    work, _home, tree = setup
    head = ["→ Update channel: main", "→ Fetching from origin..."]
    assert _check(tree) == (0, [*head, "✓ Already up to date."])
    tip = _commit(work, "ok", "second")
    assert _check(tree) == (0, [*head, "⚕ Update available: 1 commit behind origin/main.",
                                "  Run 'hermes update' to install."])
    code, lines = _check(tree, as_json=True)
    assert code == 0 and json.loads(lines[0]) == {"available": True, "current": "git.x", "latest": tree.short(tip)}
    assert tree.head() != tip  # a check changes nothing


def test_check_on_a_release_channel_names_the_release(setup: tuple[Path, Path, Tree]) -> None:
    """main's `channel_compare_branch`: up to date, a newer release, or a checkout already past it; no fetch line
    (the channel resolves its release before any branch is fetched)."""
    work, home, tree = setup
    first = tree.head()
    assert first is not None
    _git(work, "tag", "v1.0.0")
    _git(work, "push", "-q", "origin", "--tags")
    assert _check(tree, "stable") == (0, ["→ Update channel: stable",
                                          f"✓ Up to date with the latest release (stable v1.0.0 ({first[:12]}))."])
    released = _release(work, "v1.1.0")
    assert _check(tree, "stable") == (0, ["→ Update channel: stable",
                                          f"→ Selected release available: stable v1.1.0 ({released[:12]})",
                                          "  Run `hermes update` to install it."])
    code, lines = _check(tree, "stable", as_json=True)
    assert code == 0 and json.loads(lines[0]) == {"available": True, "current": "git.x", "latest": "v1.1.0"}
    _commit(work, "ok", "unreleased")
    code, out = _update(tree, home)
    assert code == 0, out
    assert _check(tree, "stable") == (0, [
        "→ Update channel: stable",
        "✓ No newer release: stable v1.1.0; this checkout is newer and waits for the next release"
        " (`hermes update --set-channel main` follows every commit).",
    ])


@pytest.mark.parametrize(
    ("url", "cause"),
    [
        ("missing.git", "✗ Failed to fetch updates from origin."),
        ("http://127.0.0.1:9/hermes-agent.git", "✗ Network error — cannot reach the remote repository."),
    ],
)
def test_a_failed_fetch_names_the_cause_then_gits_words(setup: tuple[Path, Path, Tree], url: str,
                                                         cause: str) -> None:
    """main's `_print_fetch_failure`: one classified line, then git's stderr indented, for --check and the update."""
    _work, home, tree = setup
    _git(tree.root, "remote", "set-url", "origin", url if "://" in url else str(home / url))
    code, said = _check(tree)
    lines = "\n".join(said).splitlines()
    assert code == 1 and lines[2] == cause and lines[3].startswith("  fatal: "), lines
    code, lines = _check(tree, as_json=True)
    answer = json.loads(lines[0])
    assert code == 1 and answer["available"] is False and answer["error"].startswith(cause[2:]), answer
    code, out = _update(tree, home)
    assert code == 1 and f"{cause}\n  fatal: " in out, out


def test_an_app_that_does_not_exit_leaves_the_code_alone_and_is_started_again(
    setup: tuple[Path, Path, Tree],
) -> None:
    """The desktop hand-off: the app still running after the wait means no update, yet the window comes back."""
    work, home, tree = setup
    before = tree.head()
    _commit(work, "ok", "second")
    held = home / "held"
    os.mkfifo(held)
    # The app: not this process's child, blocked opening the FIFO until the test opens its other end.
    app_pid = int(subprocess.run(["sh", "-c", f"cat {held} >/dev/null 2>&1 & echo $!"], capture_output=True,
                                 text=True, check=True).stdout)
    script = home / "app.sh"
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    lines: list[str] = []
    try:
        code = hand_off(_run(tree, home), app_pid, str(script), (), lines.append, wait=0)
        # nothing moved, and the app was started again (a failed start would add a ⚠ line)
        assert code == 1 and tree.head() == before, lines
        assert lines == [f"✗ The desktop app (process {app_pid}) did not exit within 0 seconds; nothing was updated."]
    finally:
        with held.open("w"):  # the app reads end-of-file and exits
            pass
    assert hand_off(_run(tree, home), None, str(home / "no-such-app"), (), lines.append) == 0
    assert lines[-1].startswith(f"⚠ Could not start the desktop app again ({home / 'no-such-app'}): "), lines


def test_jobs_lost_while_the_code_moved_come_back_from_this_updates_snapshot(setup: tuple[Path, Path, Tree]) -> None:
    """The pre-update backup runs before any code moves and main's safety nets once the new code answers, so a
    writer in between (here the install itself) cannot cost the person their scheduled jobs."""
    from hermes.services.update.backups import Mode, PreUpdate
    from hermes.services.update.restore import restore

    work, home, tree = setup
    jobs = {"jobs": [{"id": f"j{i}", "name": f"job {i}", "prompt": f"do {i}", "schedule": "every 1h"}
                     for i in range(3)]}
    (home / "cron").mkdir()
    (home / "cron" / "jobs.json").write_text(json.dumps(jobs))
    backup = PreUpdate(home, home, Mode.QUICK, 5, {"HOME": str(home.parent)})
    _commit(work, "drop-jobs", "second")
    lines: list[str] = []
    run = _run(tree, home)._replace(snapshot=backup.take,
                                    maintenance=lambda say: restore(home, home, backup.saved, say)
                                    if backup.saved is not None else None)
    assert update(run, lines.append) == 0, lines
    assert [job["id"] for job in json.loads((home / "cron" / "jobs.json").read_text())["jobs"]] == ["j0", "j1", "j2"]
    assert backup.saved is not None and backup.saved.snapshot is not None
    assert (f"  ⚠️  cron/jobs.json lost jobs during this update — restored 3 job(s) from pre-update snapshot "
            f"{backup.saved.snapshot}.") in lines


def test_the_new_code_migrates_every_profile_before_the_safety_nets(setup: tuple[Path, Path, Tree]) -> None:
    """`main` migrates every profile's config inside the update, before its safety nets and the gateway restart
    (update_cmd_config.py `_check_and_apply_config_migration`; the lead's answer 2, 2026-12-15): the new
    launcher's `update --migrate-configs`, said as it prints, then the nets, so a migration that empties the jobs
    is caught by this update's snapshot. The verify step no longer migrates (`--ignore-user-config`)."""
    from hermes.services.update.backups import Mode, PreUpdate
    from hermes.services.update.restore import restore

    work, home, tree = setup
    jobs = {"jobs": [{"id": f"j{i}", "name": f"job {i}", "prompt": f"do {i}", "schedule": "every 1h"}
                     for i in range(2)]}
    (home / "cron").mkdir()
    (home / "cron" / "jobs.json").write_text(json.dumps(jobs))
    backup = PreUpdate(home, home, Mode.QUICK, 5, {"HOME": str(home.parent)})
    _commit(work, "drop-jobs-on-migrate", "second")
    lines: list[str] = []
    run = _run(tree, home)._replace(snapshot=backup.take,
                                    maintenance=lambda say: restore(home, home, backup.saved, say)
                                    if backup.saved is not None else None,
                                    checks=lambda say: say("state.db checked"))
    assert update(run, lines.append) == 0, lines
    assert [job["id"] for job in json.loads((home / "cron" / "jobs.json").read_text())["jobs"]] == ["j0", "j1"]
    # main's order: the state.db guard, then the config pass
    assert lines.index("✓ Code updated!") < lines.index("state.db checked") < lines.index("drop-jobs-on-migrate")
    calls = (tree.root / ".hermes" / "calls").read_text().splitlines()
    # main's order: the bundled skills (profile_sync), then the config pass
    assert calls[:3] == [" --ignore-user-config config path", f"{home} update --sync-skills",
                         f"{home} update --migrate-configs"], calls
    assert "drop-jobs-on-migrate" in lines  # the child's own lines, unindented (main's screen)
    restored = next(i for i, line in enumerate(lines) if "lost jobs during this update" in line)
    finished = next(i for i, line in enumerate(lines) if "Update complete" in line)
    assert lines.index("drop-jobs-on-migrate") < restored < finished


def test_an_owed_config_migration_never_fails_the_update(setup: tuple[Path, Path, Tree]) -> None:
    """`main` records an owed migration as a follow-up: the code is committed, the update succeeds, the gateway
    still restarts; the receipt's `config_migration` step says it failed. An update that finds the code current
    runs the pass too (`main` completes on "Already up to date", #91360)."""
    work, home, tree = setup
    _commit(work, "owed-migration", "second")
    code, out = _update(tree, home)
    assert code == 0 and "✓ Update complete!" in out and "  ⚠ Update follow-up" in out, out
    code, out = _update(tree, home)
    assert code == 0 and "Up to date with your fork" in out and "  ⚠ Update follow-up" in out, out
    receipts = sorted((home / "logs" / "update_receipts").glob("update_*.json"))
    steps = [[s for s in json.loads(r.read_text())["steps"] if s["name"] == "config_migration"] for r in receipts]
    assert [[s["ok"] for s in found] for found in steps] == [[False], [False]], steps


def test_a_damaged_checkout_inside_another_repository_is_never_touched(setup: tuple[Path, Path, Tree]) -> None:
    """`main` 41655ba60f (#146032): with the checkout's `.git` damaged, git walks up to the repository enclosing it
    (a home directory kept in git), where the update's lock, stash and reset would land. The update refuses before
    any of them and names the installer's repair for this checkout."""
    work, home, tree = setup
    _git(home, "init", "-q", "-b", "main")
    (home / "dotfile").write_text("the person's own\n")
    _git(home, "add", "dotfile")
    _git(home, "commit", "-q", "-m", "home in git")
    (home / "dotfile").write_text("an edit of theirs\n")
    (tree.root / ".git" / "HEAD").unlink()
    _commit(work, "ok", "second")
    code, out = _update(tree, home)
    assert code == 1, out
    assert f"✗ git resolves this checkout to the enclosing repository {home}; refusing" in out
    assert f"✗ This Hermes checkout's git data is damaged (git no longer recognizes {tree.root / '.git'})" in out
    assert f"bash -s -- --dir {tree.root}" in out
    assert (home / "dotfile").read_text() == "an edit of theirs\n"
    assert _git(home, "stash", "list") == "" and not (home / ".git" / "hermes-update.lock").exists()


def test_a_checkout_git_rejects_gets_the_installer_repair(setup: tuple[Path, Path, Tree]) -> None:
    """`main`'s `_print_fetch_failure`: a fetch that fails because git cannot open the checkout itself is no
    network problem; the person is told to run the installer on this checkout, then git's words."""
    _work, home, tree = setup
    (tree.root / ".git" / "HEAD").unlink()
    code, out = _update(tree, home)
    assert code == 1, out
    assert f"✗ This Hermes checkout's git data is damaged (git no longer recognizes {tree.root / '.git'})" in out
    assert "  fatal: not a git repository" in out


def _upstream(work: Path, tree: Tree) -> Path:
    """A second bare repository standing for the official one, at origin's `main`, added to the user's checkout as
    `upstream` (the remote `main`'s update offers a fork)."""
    upstream = work.parent / "upstream.git"
    _git(work.parent, "clone", "-q", "--bare", str(work.parent / "origin.git"), str(upstream))
    _git(work, "remote", "add", "up", str(upstream))
    _git(tree.root, "remote", "add", "upstream", str(upstream))
    return upstream


def _commit_upstream(work: Path, mode: str, note: str) -> str:
    """A commit only the official repository has (the fork's origin trails it)."""
    (work / "MODE").write_text(mode + "\n")
    (work / "NOTES").write_text((work / "NOTES").read_text() + note + "\n")
    _git(work, "commit", "-qam", note)
    _git(work, "push", "-q", "up", "HEAD:main")
    return _git(work, "rev-parse", "HEAD")


def test_a_fork_trailing_upstream_is_an_update_with_its_install_and_restart(setup: tuple[Path, Path, Tree]) -> None:
    """`main` #73108: a fork whose origin matched the checkout but trailed upstream pulled upstream's commits,
    said "Already up to date!" and restarted nothing (a gateway ran old modules beside new ones). Here upstream's
    commit is the target: installed, verified, the gateway restarted on it, then the fork's origin pushed."""
    work, home, tree = setup
    _upstream(work, tree)
    target = _commit_upstream(work, "ok", "only upstream")
    gateway = subprocess.Popen(["sleep", "30"])
    try:
        (home / "gateway_state.json").write_text(f'{{"gateway_state": "running", "pid": {gateway.pid}}}')
        code, out = _update(tree, home)
    finally:
        gateway.kill()
        gateway.wait()
    assert code == 0, out
    assert tree.head() == target and "✓ Update complete!" in out and "up to date" not in out.lower(), out
    assert "→ Fork is 1 commit(s) behind upstream" in out and "  ✓ Fork synced with upstream" in out, out
    calls = (tree.root / ".hermes" / "calls").read_text().splitlines()
    assert calls.count(f"{home} gateway restart --detach") == 1, calls
    assert _git(work.parent / "origin.git", "rev-parse", "main") == target  # the fork caught up, after verify
    again, out = _update(tree, home)
    assert again == 0 and "✓ Already up to date." in out and "  ✓ Fork is up to date with upstream" in out, out


def test_a_broken_upstream_commit_is_rolled_back_and_never_reaches_the_fork(setup: tuple[Path, Path, Tree]) -> None:
    """`main` cc1b5e2add / a0c51c6dc8: only a validated update is pushed to the fork; one whose new code does not
    answer goes back to the old code and leaves the fork's origin where it was."""
    work, home, tree = setup
    before = tree.head()
    _upstream(work, tree)
    _commit_upstream(work, "fail-verify", "broken upstream")
    code, out = _update(tree, home)
    assert code == 1, out
    assert tree.head() == before and "is back on" in out and "Syncing fork" not in out, out
    assert _git(work.parent / "origin.git", "rev-parse", "main") == before


def test_a_fork_with_nobody_to_ask_says_the_official_repo_was_not_checked(setup: tuple[Path, Path, Tree]) -> None:
    """`main` b33fa127d2 / be284cf5c0: no terminal (or `--yes`, or a chat) never asks, adds a remote or remembers a
    decline, and an up-to-date fork says upstream was not consulted."""
    _work, home, tree = setup
    code, out = _update(tree, home)
    assert code == 0, out
    assert "  Skipping upstream setup (non-interactive run)." in out
    assert "✓ Up to date with your fork (official repo not checked)." in out
    assert tree.git("remote", "get-url", "upstream").returncode != 0 and not (home / ".skip_upstream_prompt").exists()


def test_a_declined_upstream_is_not_offered_again(setup: tuple[Path, Path, Tree]) -> None:
    _work, home, tree = setup
    asked: list[str] = []

    def no(question: str) -> str:
        asked.append(question)
        return "n"

    for _ in range(2):
        lines: list[str] = []
        assert update(_run(tree, home)._replace(ask=no), lines.append) == 0
    assert len(asked) == 1 and (home / ".skip_upstream_prompt").exists()
    assert "✓ Up to date with your fork (official repo not checked)." in "\n".join(lines)


def test_the_fork_receives_the_verified_commit_not_a_stale_local_main(setup: tuple[Path, Path, Tree]) -> None:
    """Updated in place on a branch of the person's (unmerged into the fork, an ancestor of upstream's), while the
    local `main` still sits on an older commit: the fork's `main` moves to the commit the update verified, never
    back to that stale local `main` (a push of the branch named `main` under a lease would have rewound it)."""
    work, home, tree = setup
    stale = tree.head()
    _upstream(work, tree)
    first = _commit_upstream(work, "ok", "upstream one")
    _git(work, "push", "-q", "origin", "HEAD:main")  # the fork caught up with that one earlier
    _git(tree.root, "fetch", "-q", "origin")
    second = _commit_upstream(work, "ok", "upstream two")
    _git(tree.root, "fetch", "-q", "upstream")
    _git(tree.root, "checkout", "-q", "-b", "feature", second)  # ahead of the fork, behind upstream
    target = _commit_upstream(work, "ok", "upstream three")
    assert _git(tree.root, "rev-parse", "main") == stale and first != stale
    code, out = _update(tree, home, parked=IN_PLACE)
    assert code == 0, out
    assert tree.head() == target and _git(tree.root, "branch", "--show-current") == "feature", out
    assert "  ✓ Fork synced with upstream" in out, out
    assert _git(work.parent / "origin.git", "rev-parse", "main") == target


def test_the_desktops_check_offers_what_the_update_would_install_on_a_fork(setup: tuple[Path, Path, Tree]) -> None:
    """`--check --json` (the desktop's form) on a fork following upstream: available when the fork trails upstream
    with nothing of its own, naming upstream's commit; not available when the fork has commits upstream lacks,
    since `hermes update` keeps those and stays (the text form still counts the commits behind upstream/main, as
    `main` prints it)."""
    work, home, tree = setup
    _upstream(work, tree)
    target = _commit_upstream(work, "ok", "only upstream")

    def json_check() -> dict[str, object]:
        lines: list[str] = []
        assert check(tree, "main", "main", "0.0.0", lines.append, as_json=True, fork_install=True) == 0
        return json.loads(lines[-1])

    assert json_check() == {"available": True, "current": "0.0.0", "latest": tree.short(target)}
    _git(work, "checkout", "-q", "HEAD~1")
    _commit(work, "ok", "the fork's own")  # pushed to the fork's origin only
    _git(tree.root, "fetch", "-q", "origin")
    _git(tree.root, "merge", "-q", "--ff-only", "origin/main")
    assert json_check()["available"] is False
    code, out = _update(tree, home)
    assert code == 0 and "Your fork has 1 commit(s) not on upstream." in out and "✓ Already up to date." in out, out
    lines: list[str] = []
    check(tree, "main", "main", "0.0.0", lines.append, as_json=False, fork_install=True)
    assert "⚕ Update available: 1 commit behind upstream/main." in lines
