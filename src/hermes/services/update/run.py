"""`hermes update` on a git checkout: one run, from the lock to its receipt.

    lock -> resolve the target -> a parked branch decides (skip / switch / in place) -> a fork's `main` follows
    upstream's (`fork`) -> (current: done) -> park local edits -> move the checkout ->
    the new tree's own `pm install` -> its launcher answers -> a fork's origin catches up with upstream ->
    restore local edits -> every profile's state.db
    checked (one damaged restored from this update's snapshot) -> the new tree syncs its bundled skills and migrates
    every profile's config -> the profiles' post-update maintenance (relay, then the safety nets) -> the new
    tree prepares enabled plugins' packages -> restart a running gateway -> receipt

A checkout already at the target still gets the config pass and the maintenance (`main` runs its whole
completion on "Already up to date", #91360: an update interrupted after the code moved strands no config).

The checkout moves only forward and only by fast-forward. pm builds the new environment beside the
old one and switches the selection whole, and the old generation stays until `pm gc`, so a failed
install or a launcher that does not answer is undone by moving the checkout back and installing
again (which reselects the old generation). Each run ends on the new code answering or the old.
"""

import os
import time
import uuid
from collections.abc import Callable, Mapping
from enum import Enum
from pathlib import Path
from typing import NamedTuple

from hermes.core.fs import FileLock, LockTimeout, atomic_write, write_json
from hermes.services.update import fork, parked
from hermes.services.update.checkout import Outcome, Say, Tree, restart_gateways
from hermes.services.update.parked import RESCUE_PREFIX, Plan, Policy, Refused, Return
from hermes.services.update.target import RELEASES, Relation, SourceError, Target, place, resolve

EXIT_HELD = 2  # main's code for "another update holds this install" (the desktop matches it)
_RECEIPTS_KEPT = 20


class Phase(Enum):
    SNAPSHOT = "pre_update_backup"
    RESOLVE = "resolve"
    SWITCH = "switch_branch"
    PARK = "park"
    MOVE = "move"
    INSTALL = "install"
    VERIFY = "verify"
    RESTORE_EDITS = "restore_edits"
    SKILLS = "profile_sync"
    CONFIG = "config_migration"
    MAINTENANCE = "post_update_maintenance"
    PLUGINS = "plugin_dependencies"
    RESTART = "restart"
    ROLLBACK = "rollback"


class Run(NamedTuple):
    """One `hermes update`, as the command line resolved it."""

    tree: Tree
    home: Path  # the active profile's home (receipts, gateway state)
    root: Path  # the data root (the in-progress marker the desktop reads)
    channel: str
    branch: str
    origin: str
    official: bool
    keep_stash: bool
    restart_gateway: bool
    python: str  # an interpreter that can run pm (the store Python under the venv)
    environ: Mapping[str, str]
    label: Callable[[], str]  # the installed version's label, read again after the move
    argv: tuple[str, ...]
    snapshot: Callable[[Say], str | None] | None = None  # the pre-update backup (None: off); says what it saved
    interrupt: bool = False  # `--force`: restarting gateways interrupts live turns instead of refusing
    parked: Policy = Policy()  # a checkout on another branch than `branch` (`hermes.services.update.parked`)
    #: Once the new code answers and before the gateway restarts: what `main`'s post-update maintenance
    #: migrates in every profile (the Relay exporter variables). Best effort: it never fails the update.
    maintenance: Callable[[Say], None] | None = None
    #: Once the new code answers, before its config pass: `main`'s state.db integrity guard (every profile's
    #: database checked, one this update damaged restored from this update's snapshot). Never fails the update.
    checks: Callable[[Say], None] | None = None
    #: The person at the terminal, for `main`'s one question (add the official repository as a fork's
    #: `upstream`). None under `--yes`, without a terminal and for a chat's `/update`: nothing is asked.
    ask: fork.Ask | None = None


class Receipt:
    """`<home>/logs/update_receipts/update_<stamp>_<pid>_<id>.json`, `main`'s schema 1 fields this run has."""

    def __init__(self, run: Run) -> None:
        self.update_id = uuid.uuid4().hex
        self.data: dict[str, object] = {
            "schema": 1,
            "kind": "update",
            "update_id": self.update_id,
            "argv": list(run.argv),
            "pid": os.getpid(),
            "started_at": _now(),
            "outcome": "running",
            "steps": [],
            "skips": [],
        }
        stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        self.path = run.home / "logs" / "update_receipts" / f"update_{stamp}_{os.getpid()}_{self.update_id}.json"

    def step(self, phase: Phase, outcome: Outcome) -> Outcome:
        steps = self.data["steps"]
        assert isinstance(steps, list)
        step = {"name": phase.value, "ok": outcome.ok, "detail": outcome.detail, "at": _now()}
        steps.append({**step, "pending": True} if outcome.pending else step)
        return outcome

    def finish(self, outcome: str, code: int) -> int:
        self.data.update(outcome=outcome, exit_code=code, finished_at=_now())
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            write_json(self.path, self.data)
            for old in sorted(self.path.parent.glob("update_*.json"))[:-_RECEIPTS_KEPT]:
                old.unlink(missing_ok=True)
        except OSError:
            pass  # a receipt is a record of the run, never a reason to fail it
        return code


def update(run: Run, say: Say) -> int:
    enclosing = run.tree.enclosing()
    if enclosing is not None:  # before the lock: git would put even that in the other repository (main #146032)
        say(f"✗ git resolves this checkout to the enclosing repository {enclosing}; refusing to stash, reset or "
            "clean it.")
        say(f"✗ {run.tree.damaged()}")
        receipt = Receipt(run)
        receipt.step(Phase.RESOLVE, Outcome(False, f"git resolves the checkout to {enclosing}"))
        return receipt.finish("failure", 1)
    common = run.tree.git("rev-parse", "--git-common-dir").stdout.strip() or ".git"
    lock = FileLock(run.tree.root / common / "hermes-update.lock", timeout=0)
    try:
        lock.acquire()
    except LockTimeout:
        say("✗ Another `hermes update` is running on this install. Wait for it to finish, then run it again.")
        return EXIT_HELD
    marker = run.root / ".hermes-update-in-progress"
    try:
        atomic_write(marker, f"{os.getpid()}\n{_now()}\nct:{time.time():.3f}\n".encode())
        return _update(run, Receipt(run), say)
    finally:
        marker.unlink(missing_ok=True)
        lock.release()


def _update(run: Run, receipt: Receipt, say: Say) -> int:
    tree = run.tree
    say("☤ Updating Hermes Agent...")
    say("")
    if run.snapshot is not None:
        try:
            taken = run.snapshot(say)
        except OSError as error:
            taken = None
            say(f"  ⚠ Pre-update snapshot failed: {error}")
        receipt.step(Phase.SNAPSHOT, Outcome(bool(taken), f"snapshot={taken}" if taken else "no snapshot"))
    if not run.official:
        say("⚠ Updating from fork:")
        say(f"  {run.origin}")
        say("")
    say(f"→ Update channel: {run.channel}")
    say("→ Fetching updates...")
    try:
        target = resolve(tree, run.channel, run.branch)
    except SourceError as error:
        receipt.step(Phase.RESOLVE, Outcome(False, str(error)))
        say(f"✗ {error}")
        return receipt.finish("failure", 1)
    back: Return | None = None
    current = tree.git("branch", "--show-current").stdout.strip()
    if run.channel not in RELEASES:  # a release lands detached at its commit: branch policy is for branches
        plan = parked.decide(tree, current, run.branch, target.sha, run.parked, run.environ, say)
        if plan is Plan.SKIP:
            receipt.step(Phase.RESOLVE, Outcome(False, f"parked on {current}: code update skipped"))
            say("")
            say(f"⚠ Update finished — code update SKIPPED [{current} @ {tree.short()}]")
            return receipt.finish("skipped", 1)
        if plan is Plan.SWITCH:
            switched = parked.switch(tree, current, run.branch, target.sha, say)
            if isinstance(switched, Refused):
                receipt.step(Phase.SWITCH, Outcome(False, switched.reason))
                say(f"✗ Could not switch to {run.branch}: {switched.reason}. Nothing was changed.")
                return receipt.finish("failure", 1)
            receipt.step(Phase.SWITCH, Outcome(True, f"{current or 'detached HEAD'} -> {run.branch}"))
            back, target = switched, place(tree, target)
            _prune_rescues(tree, run.branch)
    synced = None
    if not run.official and run.branch == "main" and run.channel not in RELEASES:  # `main`'s sync_upstream
        synced = fork.sync(tree, target, run.home, run.ask, say)
        target = synced.target
    if target.relation is Relation.CURRENT and back is None:
        installed = tree.install(run.python, run.environ, _quiet)  # repairs an environment that drifted
        receipt.step(Phase.INSTALL, installed)
        if not installed.ok:
            say(f"✗ {installed.detail}")
            return receipt.finish("failure", 1)
        _complete(run, receipt, say)
        checked = run.official or (synced is not None and synced.checked)
        what = "Already up to date." if checked else "Up to date with your fork (official repo not checked)."
        say(f"✓ {what} [{run.branch} @ {tree.short()}]")
        return receipt.finish("success", 0)
    return _move(run, receipt, target, back, current, synced, say)


def _move(run: Run, receipt: Receipt, target: Target, back: Return | None, current: str,
          synced: fork.Synced | None, say: Say) -> int:
    """Move the checkout to the target and install it. `back` is set once the run has left the checkout's
    branch (a parked-branch switch, or a release checked out detached): the old code is then where it left,
    and every way out that fails returns there before parked edits are put back."""
    tree, before_label, previous = run.tree, run.label(), back.head if back else tree_head(run.tree)
    if target.behind:
        say(f"→ Found {target.behind} new commit(s)")
    say("→ Pulling updates...")
    stashed = _park(tree)
    receipt.step(Phase.PARK, Outcome(True, f"local edits parked in stash {stashed}" if stashed else "nothing to park"))
    refused: str | None = None
    if run.channel in RELEASES:
        landed = parked.detach(tree, current, run.branch, target.sha, say)
        refused, back = (landed.reason, back) if isinstance(landed, Refused) else (None, landed)
    elif target.relation is Relation.DIVERGED:
        moved = _reconcile(run, target, tree_head(tree), say)
        if moved is None:
            _return(tree, back)
            _unpark(tree, stashed, keep=False, say=say)
            receipt.step(Phase.MOVE, Outcome(False, "merge conflict"))
            return receipt.finish("failure", 1)
        refused = moved.stderr.strip() or "git failed" if moved.returncode else None
    else:
        moved = tree.git("merge", "--ff-only", "--quiet", target.sha)
        refused = moved.stderr.strip() or "git failed" if moved.returncode else None
    if refused is not None:
        receipt.step(Phase.MOVE, Outcome(False, refused))
        _return(tree, back)
        _unpark(tree, stashed, keep=False, say=say)
        say(f"✗ git could not move the checkout to {target.ref}: {refused}")
        return receipt.finish("failure", 1)
    installed = receipt.step(Phase.INSTALL, tree.install(run.python, run.environ, say))
    if installed.ok:
        installed = receipt.step(Phase.VERIFY, tree.answers(run.environ))
    if not installed.ok:
        rolled = receipt.step(Phase.ROLLBACK, _roll_back(run, previous, back))
        _unpark(tree, stashed, keep=False, say=say)
        say(f"✗ The update could not install {target.ref}: {installed.detail}")
        if rolled.ok:
            say(f"  Hermes is back on {before_label}, as before this update.")
        else:
            say(f"  Going back to {before_label} also failed: {rolled.detail}")
            say(f"  Repair with: cd {tree.root} && hermes pm install")
        return receipt.finish("failure", 1)
    say("✓ Code updated!")
    if synced is not None:  # only a validated update reaches the fork (`main` cc1b5e2add)
        fork.publish(tree, synced, say)
    settled = _unpark(tree, stashed, keep=run.keep_stash, say=say)
    _complete(run, receipt, say)
    prepared = receipt.step(Phase.PLUGINS, tree.prepare_plugins(run.home, run.environ, say))
    if not prepared.ok:
        say(f"  ⚠ {prepared.detail}")
    if run.restart_gateway:
        for name, restarted in restart_gateways(tree.launcher, run.root, run.environ, interrupt=run.interrupt):
            receipt.step(Phase.RESTART, restarted._replace(detail=f"{name}: {restarted.detail}"))
            say(f"  {restarted.mark} " + restarted.detail + ("" if name == "default" else f" ({name})"))
    say("")
    if not settled:
        say(f"⚠ Updated ({before_label} → {run.label()}), but your local changes are still parked (see above).")
        return receipt.finish("partial", 1)
    say(f"✓ Update complete! ({before_label} → {run.label()}) [{run.branch} @ {tree.short()}]")
    return receipt.finish("success", 0)


def _complete(run: Run, receipt: Receipt, say: Say) -> None:
    """Once the new code answers: it migrates every profile's config, then the maintenance runs (its safety nets
    after the migration, so they catch one that lost jobs or model settings), `main`'s order with its state.db guard
    first. None of them fails the update."""
    if run.checks is not None:
        run.checks(say)
    receipt.step(Phase.SKILLS, run.tree.sync_skills(run.home, run.environ, say))
    receipt.step(Phase.CONFIG, run.tree.migrate_configs(run.home, run.environ, say))
    if run.maintenance is not None:
        try:
            run.maintenance(say)
            receipt.step(Phase.MAINTENANCE, Outcome(True, "profiles migrated"))
        except (OSError, ValueError) as error:  # a profile's files that cannot be read or written
            receipt.step(Phase.MAINTENANCE, Outcome(False, str(error)))
            say(f"  ⚠ Post-update migration failed: {error}")


def _reconcile(run: Run, target: Target, previous: str, say: Say):
    """A checkout the target cannot fast-forward (`main`'s `_reconcile_diverged_checkout`). On a branch of
    the person's own (not the update branch) their commits must survive: merge the target, tagged first,
    and stop without a change on a conflict (None). On the update branch itself: keep the old HEAD behind a
    rescue ref, say how to find the commits, and reset to the target."""
    tree = run.tree
    current = tree.git("branch", "--show-current").stdout.strip()
    if current and current != run.branch:
        say(
            f"  ⚠ Checkout is on custom branch '{current}' — merging {target.ref} instead of resetting so local "
            "commits survive..."
        )
        tree.git("tag", f"pre-update-{time.strftime('%Y%m%d-%H%M%S')}")
        merged = tree.git("merge", "--no-edit", target.sha)
        if merged.returncode != 0:
            conflicted = tree.git("diff", "--name-only", "--diff-filter=U").stdout.split()
            tree.git("merge", "--abort")
            if conflicted:
                say("✗ Merge conflict between local commits and upstream — update stopped, nothing was changed.")
            else:  # not a conflict (no committer identity, a lock): say what git said, not "conflict"
                said = [line.strip() for line in merged.stderr.splitlines() if line.strip()]
                say(f"✗ git could not merge {target.ref} into '{current}' — update stopped, nothing was changed.")
                say(f"  git: {said[-1] if said else f'exit {merged.returncode}'}")
            say(f"  Resolve manually: cd {tree.root} && git merge {target.ref}")
            say("  Then re-run the update. Local work is untouched.")
            return None
        return merged
    shared = tree.git("merge-base", "HEAD", target.sha)
    common = shared.returncode == 0 and bool(shared.stdout.strip())
    kind = "diverged" if common else "orphan"
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    rescue = f"{RESCUE_PREFIX}/{kind}-{run.branch}-{stamp}-{previous[:12]}"
    head = (
        f"  ⚠ Local history has diverged from {target.ref} — "
        if common
        else f"  ⚠ Local history shares no common ancestor with {target.ref} (orphan divergence) — "
    )
    if tree.git("update-ref", rescue, previous).returncode == 0:
        say(f"{head}backed up current HEAD to {rescue} before resetting. This backup expires after 30 days.")
        if common:
            dropped = tree.git("rev-list", "--count", f"{target.sha}..{previous}").stdout.strip()
            say(
                f"    {dropped or 'Some'} commit(s) not on {target.ref} leave the branch; list them with: "
                f"git log {target.ref}..{rescue}"
            )
    else:
        say(
            f"{head}attempted to back up current HEAD to {rescue} before resetting, but the backup write failed "
            f"(pre-reset SHA was {previous})."
        )
    _prune_rescues(tree, run.branch)
    say("  ⚠ Fast-forward not possible (history diverged), resetting to match remote...")
    # `--keep`, not `main`'s `--hard`: an untracked file at a path the target adds stops the reset instead of
    # being overwritten (tracked edits are already parked, and the old HEAD is behind the rescue ref).
    return tree.git("reset", "--keep", "--quiet", target.sha)


def _prune_rescues(tree: Tree, branch: str, keep: int = 10, days: int = 30) -> None:
    """Each rescue ref pins a snapshot against `git gc`: keep the newest `keep` of each kind and none older
    than `days` (`main`'s `_prune_orphan_rescue_refs`, #87694)."""
    cutoff = time.strftime("%Y%m%d-%H%M%S", time.gmtime(time.time() - days * 86400))
    for kind in ("orphan", "diverged", "detached"):
        prefix = f"{RESCUE_PREFIX}/{kind}-{branch}-"
        listed = tree.git("for-each-ref", "--format=%(refname)", "--sort=refname", f"{prefix}*")
        refs = [r.strip() for r in listed.stdout.splitlines() if r.strip()] if listed.returncode == 0 else []
        stale = set(refs[:-keep]) | {r for r in refs if r[len(prefix) :][:15] < cutoff}
        for ref in sorted(stale):
            tree.git("update-ref", "-d", ref)


def tree_head(tree: Tree) -> str:
    head = tree.head()
    if head is None:
        raise SourceError("the checkout has no HEAD commit")
    return head


def _roll_back(run: Run, previous: str, back: Return | None) -> Outcome:
    if back is not None:
        if not parked.undo(run.tree, back):
            return Outcome(False, f"git could not check out {back.branch or back.head[:12]} again")
    else:
        moved = run.tree.git("reset", "--hard", "--quiet", previous)
        if moved.returncode != 0:
            return Outcome(False, moved.stderr.strip())
    installed = run.tree.install(run.python, run.environ, _quiet)
    return run.tree.answers(run.environ) if installed.ok else installed


def _return(tree: Tree, back: Return | None) -> None:
    """A run that switched branches and stopped before installing goes back to where it started."""
    if back is not None:
        parked.undo(tree, back)


def _park(tree: Tree) -> str | None:
    """Stash edits to tracked files and return the stash commit (addressed by it, never `stash@{N}`, so a
    stash the user makes meanwhile cannot shift it). Untracked files stay: a fast-forward keeps them or
    refuses to overwrite them."""
    if not tree.git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        return None
    if tree.git("stash", "push", "--quiet", "-m", f"hermes-update-autostash-{_now()}").returncode != 0:
        return None
    return tree.git("rev-parse", "--verify", "--quiet", "refs/stash").stdout.strip() or None


def _unpark(tree: Tree, stash: str | None, *, keep: bool, say: Say) -> bool:
    """Put parked edits back; False when they stay parked (the run is then partial, never a success)."""
    if stash is None:
        return True
    if keep:
        say(f"  ℹ Your local changes stay in git stash ({stash[:10]}): `git stash apply {stash[:10]}`.")  # noqa: RUF001
        return True  # asked for: settled
    if tree.git("stash", "apply", "--index", "--quiet", stash).returncode == 0:  # staged edits stay staged
        _drop(tree, stash)
        say("  ✓ Restored your local changes")
        return True
    tree.git("reset", "--hard", "--quiet", "HEAD")  # only the half-applied stash: the edits are in the stash
    say(f"  ⚠ Your local changes conflict with the update; they are saved in git stash ({stash[:10]}).")
    say(f"    Apply them by hand: cd {tree.root} && git stash apply {stash[:10]}")
    return False


def _drop(tree: Tree, stash: str) -> None:
    listed = tree.git("reflog", "--format=%H", "refs/stash").stdout.split()
    if stash in listed:
        tree.git("stash", "drop", "--quiet", f"stash@{{{listed.index(stash)}}}")


def _quiet(_line: str) -> None:
    pass


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
