"""A checkout parked on a branch other than the update branch (`main`'s `_apply_parked_branch_guard`).

`main` once updated such a checkout by stash, switch, pull, switch back: the update branch moved while
the code that runs stayed behind. Now the branch's contents decide, with `updates.auto_switch_parked_branch`
(default true) and `updates.parked_branch_strategy` (`switch`, the default, or `update_in_place`):

- dirty tree, switching disabled, or a branch git cannot compare with the target: nothing is touched,
  a loud block says why and how to resolve it, and the run ends `code update SKIPPED` (exit 1);
- every commit of the branch is in the target: switch back to the update branch;
- commits the target lacks: switch anyway (they stay on their branch, a loud notice says so), or under
  `update_in_place` merge the target into the branch where it is; `--switch-branch` restores the switch
  for one run.

A detached HEAD switches to the update branch; commits no ref holds are kept behind a rescue ref first
(`main`'s `_park_detached_head`).
"""

import enum
import time
from collections.abc import Mapping
from typing import NamedTuple

from hermes.services.update.checkout import Say, Tree

BAR = "=" * 68
RESCUE_PREFIX = "refs/hermes-update-backups"


class Strategy(enum.Enum):
    SWITCH = "switch"
    IN_PLACE = "update_in_place"


class Policy(NamedTuple):
    """`updates.auto_switch_parked_branch`, `updates.parked_branch_strategy` and `--switch-branch`."""

    auto_switch: bool = True
    strategy: Strategy = Strategy.SWITCH
    switch_branch: bool = False

    @classmethod
    def of(cls, updates: Mapping[str, object], *, switch_branch: bool) -> Policy:
        """From the config's `updates` table (`main`'s defaults for anything missing or unreadable)."""
        auto = updates.get("auto_switch_parked_branch", True)
        strategy = Strategy.IN_PLACE if updates.get("parked_branch_strategy") == "update_in_place" else Strategy.SWITCH
        return cls(auto_switch=auto if isinstance(auto, bool) else True, strategy=strategy, switch_branch=switch_branch)


class Plan(enum.Enum):
    STAY = "stay"  # on the update branch already: nothing to decide
    SWITCH = "switch"  # check out the update branch, then update it
    IN_PLACE = "in_place"  # merge the target into the branch the checkout is on
    SKIP = "skip"  # touch nothing; the run ends without a code update


class Return(NamedTuple):
    """How to undo a switch: the branch (None: a detached HEAD at `head`) and the update branch's own
    commit before the switch (None: the switch created it)."""

    branch: str | None
    head: str
    update_branch: str
    update_branch_was: str | None


_SKIP_WHY: dict[str, str] = {
    "dirty": "the working tree has uncommitted changes",
    "disabled": "updates.auto_switch_parked_branch is set to false in config.yaml",
}


def decide(tree: Tree, current: str, branch: str, target: str, policy: Policy, environ: Mapping[str, str],
           say: Say) -> Plan:
    """Say what happens to a checkout on `current` (empty: detached) when the update branch is `branch`."""
    if current == branch:
        return Plan.STAY
    if not current:
        say(f"  ⚠ Currently on detached HEAD — switching to {branch} for update...")
        return Plan.SWITCH
    reason = _assess(tree, target, policy, environ)
    if reason in ("dirty", "disabled", "unverifiable"):
        _skip_warning(tree, current, branch, target, reason, say)
        return Plan.SKIP
    if not reason:
        say(f"  ⚠ Checkout was parked on '{current}' (fully merged) — switching back to {branch}...")
        return Plan.SWITCH
    unmerged = reason.split(":", 1)[1]
    if policy.strategy is Strategy.SWITCH or policy.switch_branch:
        say(f"\n{BAR}\n⚠ Checkout was parked on '{current}' with {unmerged} commit(s) not merged into origin/{branch}.")
        say(f"  Switching to {branch} so the update can proceed — your commit(s) are safe on '{current}'.\n")
        say(f"  To pick the work back up later:\n    git checkout {current}\n{BAR}")
        return Plan.SWITCH
    say(f"  ℹ On branch '{current}' — updating it in place from "  # noqa: RUF001
        f"origin/{branch} (no branch switch; local commits preserved).")
    return Plan.IN_PLACE


def _assess(tree: Tree, target: str, policy: Policy, environ: Mapping[str, str]) -> str:
    """`main`'s `_assess_parked_branch_switch`: "" (merged), "unmerged:<n>", or why not to touch it."""
    if not policy.auto_switch:
        return "disabled"
    status = tree.git("status", "--porcelain")
    if status.returncode != 0:
        return "unverifiable"
    if status.stdout.strip():
        return "dirty"
    # The commit graph first: rev-list needs no trees, so a partial clone answers it locally (#124767).
    ahead = tree.git("rev-list", "--count", f"{target}..HEAD")
    if ahead.returncode != 0 or not ahead.stdout.strip().isdigit():
        return "unverifiable"
    count = int(ahead.stdout.strip())
    if count == 0:
        return ""
    promisor = tree.git("config", "--get-regexp", r"^(remote\..*\.promisor|extensions\.partialclone)$")
    if any(line.split()[-1].lower() != "false" for line in promisor.stdout.splitlines()):
        return f"unmerged:{count}"  # git cherry would lazy-fetch without bound on a partial clone (#131444)
    cherry = tree.git("cherry", target, env={**environ, "GIT_NO_LAZY_FETCH": "1"})
    if cherry.returncode != 0:
        return f"unmerged:{count}"  # patch ids only refine the count; never block a clean checkout on them
    unmerged = [line for line in cherry.stdout.splitlines() if line.startswith("+")]
    return f"unmerged:{len(unmerged)}" if unmerged else ""


def _skip_warning(tree: Tree, current: str, branch: str, target: str, reason: str, say: Say) -> None:
    behind = tree.git("rev-list", "--count", f"HEAD..{target}").stdout.strip()
    why = _SKIP_WHY.get(reason, f"the branch state could not be verified against origin/{branch}")
    say(f"\n{BAR}\n⚠ CODE UPDATE SKIPPED — checkout is parked on '{current}'")
    say(f"  Not auto-switching to {branch}: {why}.")
    if behind.isdigit() and int(behind) > 0:
        say(f"  This checkout is {behind} commit(s) BEHIND origin/{branch} — the code you are running is stale.")
    say(
        f"\n  To resolve, inspect the branch and switch back yourself:\n"
        f"    git -C {tree.root} status\n"
        f"    git -C {tree.root} checkout {branch} && hermes update\n"
        f"  (commit or stash your work on the branch first if you want to keep it)\n{BAR}"
    )


def switch(tree: Tree, current: str, branch: str, target: str, say: Say) -> Return | str:
    """Check out `branch` (the local one, else a new one at the target, tracking origin); the way back, or
    why git refused (nothing moved)."""
    head = tree.git("rev-parse", "--verify", "HEAD").stdout.strip()
    if not current and not _rescue_detached(tree, head, branch, say):
        return f"HEAD is detached at {head[:12]}, which no branch or tag contains, and backing it up failed"
    local = tree.git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    was = local.stdout.strip() if local.returncode == 0 else None
    moved = tree.git("checkout", "--quiet", "--no-guess", branch) if was else tree.git(
        "checkout", "--quiet", "-b", branch, target)
    if moved.returncode != 0:
        return moved.stderr.strip() or f"git could not check out {branch}"
    if was is None:
        tree.git("branch", "--quiet", f"--set-upstream-to=origin/{branch}")  # absent remote ref: untracked, harmless
    return Return(current or None, head, branch, was)


def undo(tree: Tree, back: Return) -> bool:
    """Put the checkout back where `switch` found it: the old branch (or detached commit) checked out and
    the update branch at its old commit, or gone if the switch created it."""
    where = back.branch or back.head
    if tree.git("checkout", "--quiet", "--force", *(["--detach"] if back.branch is None else []), where).returncode:
        return False
    if back.update_branch_was is None:
        return tree.git("branch", "--quiet", "-D", back.update_branch).returncode == 0
    return tree.git("update-ref", f"refs/heads/{back.update_branch}", back.update_branch_was).returncode == 0


def _rescue_detached(tree: Tree, head: str, branch: str, say: Say) -> bool:
    holders = tree.git("for-each-ref", "--contains", head, "--format=%(refname)")
    if holders.returncode == 0 and [ref for ref in holders.stdout.split() if ref != "refs/stash"]:
        return True  # a branch, tag, remote or backup ref already holds it
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    ref = f"{RESCUE_PREFIX}/detached-{branch}-{stamp}-{head[:12]}"
    if tree.git("update-ref", ref, head).returncode != 0:
        say(f"✗ HEAD is detached at {head[:12]}, which no branch or tag contains, and backing it up to {ref} failed.")
        say("  Update stopped so those commits are not orphaned. Keep them with: "
            f"git -C {tree.root} branch <name> {head[:12]}")
        return False
    count = tree.git("rev-list", "--count", head, "--not", "--branches", "--tags", "--remotes").stdout.strip()
    say(f"  ⚠ {count or 'Some'} commit(s) made on the detached HEAD are on no branch — backed up to {ref} before "
        "moving HEAD. This backup expires after 30 days.")
    say(f"    List them with: git log {ref} --not --branches --tags --remotes")
    return True
