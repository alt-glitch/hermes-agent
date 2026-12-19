"""A fork's checkout following the official repository (`main`'s `_sync_with_upstream_if_needed` and
`_push_synced_fork`).

A checkout whose origin is a fork, updating `main`, also follows the official repository through a remote
named `upstream`. At a terminal the update offers to add it once; a decline is remembered in the profile's
`.skip_upstream_prompt`. `--yes`, a run without a terminal and a chat's `/update` never ask, add or
remember anything (`main` b33fa127d2): they say how to add it and go on with origin alone.

When the fork's `main` has nothing of its own and trails upstream's, the update's target becomes upstream's
commit, so the move, install, verify and gateway restart run as for any update (`main` #73108: a sync that
moved the checkout said "Already up to date" and restarted nothing). One resolved commit serves the counts and
the move (`main` f03358537f: a local branch named `upstream/main` shadowed the short name). The fork's own
`main` on origin is pushed only once the new code answers (`main` cc1b5e2add).
"""

import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from hermes.services.update.checkout import Say, Tree
from hermes.services.update.target import Relation, Target, place

OFFICIAL_URL = "https://github.com/NousResearch/hermes-agent.git"
ADD_UPSTREAM = f"git remote add upstream {OFFICIAL_URL}"
#: In the profile's home: the person declined the remote; the update stops offering it.
SKIP_PROMPT = ".skip_upstream_prompt"
_UPSTREAM = "refs/remotes/upstream/main"

#: The person at the terminal: asked a question, their answer (None: nobody can answer).
Ask = Callable[[str], str]


class Synced(NamedTuple):
    """The update's target once upstream had its say."""

    target: Target
    checked: bool  # upstream's `main` was compared (else "official repo not checked")
    origin: str | None = None  # the fork's commit, when the target moved on to upstream's


def sync(tree: Tree, target: Target, home: Path, ask: Ask | None, say: Say) -> Synced:
    """Compare the fork's `main` (*target*, fetched from origin) with upstream's; upstream's commit becomes the
    target when the fork trails it with nothing of its own."""
    if not has_upstream(tree) and (
        (home / SKIP_PROMPT).exists() or not _offer(tree, home, ask, say)
    ):
        return Synced(target, checked=False)
    say("")
    say("→ Fetching upstream...")
    upstream = fetch_upstream(tree)
    if upstream is None:
        say("  ✗ Failed to fetch upstream. Skipping upstream sync.")
        return Synced(target, checked=False)
    return follow(tree, target, upstream, say)


def follow(tree: Tree, target: Target, upstream: str, say: Say) -> Synced:
    """The fork's commit (*target*) against upstream's (*upstream*, fetched): kept when the fork has commits of
    its own or none are missing, else upstream's commit becomes the target."""
    fork_ahead, upstream_ahead = _count(tree, upstream, target.sha), _count(tree, target.sha, upstream)
    if not upstream or fork_ahead is None or upstream_ahead is None:
        say("  ✗ Could not compare branches. Skipping upstream sync.")
        return Synced(target, checked=False)
    if fork_ahead:
        say("")
        say(f"ℹ Your fork has {fork_ahead} commit(s) not on upstream.")  # noqa: RUF001 (main's text)
        say("  Skipping upstream sync to preserve your changes.")
        say("  If you want to merge upstream changes, run:")
        say("    git pull upstream main")
        return Synced(target, checked=True)
    if not upstream_ahead:
        say("  ✓ Fork is up to date with upstream")
        return Synced(target, checked=True)
    say("")
    say(f"→ Fork is {upstream_ahead} commit(s) behind upstream")
    say("→ Pulling from upstream...")
    moved = place(tree, Target(target.channel, "upstream/main", upstream, Relation.CURRENT, 0))
    return Synced(moved, checked=True, origin=target.sha)


def has_upstream(tree: Tree) -> bool:
    return tree.git("remote", "get-url", "upstream").returncode == 0


def fetch_upstream(tree: Tree) -> str | None:
    """Upstream's `main` fetched into its remote-tracking ref (whatever `remote.upstream.fetch` says) and resolved
    once, by its full name; None when the fetch fails. "" when git cannot resolve it."""
    if tree.git("fetch", "--quiet", "upstream", f"+refs/heads/main:{_UPSTREAM}", timeout=300).returncode != 0:
        return None
    resolved = tree.git("rev-parse", "--quiet", "--verify", f"{_UPSTREAM}^{{commit}}")
    return resolved.stdout.strip() if resolved.returncode == 0 else ""


def publish(tree: Tree, synced: Synced, say: Say) -> None:
    """Once the new code answers: the fork's `main` on origin moved up to upstream's commit, when this update
    took the checkout there from it. A push git refuses (no write access) leaves the update a success."""
    if synced.origin is None or tree.head() != synced.target.sha:
        return
    say("→ Syncing fork...")
    # The verified commit itself, never the local `main` branch (a checkout updated in place on another branch may
    # hold an older `main`), and only over the fork commit this update compared against.
    pushed = tree.git("push", "--quiet", f"--force-with-lease=refs/heads/main:{synced.origin}", "origin",
                      f"{synced.target.sha}:refs/heads/main", timeout=300)
    if pushed.returncode == 0:
        say("  ✓ Fork synced with upstream")
        return
    say("  ℹ Got updates from upstream but couldn't push to fork (no write access?)")  # noqa: RUF001 (main's text)
    say("    Your local repo is updated, but your fork on GitHub may be behind.")


def _offer(tree: Tree, home: Path, ask: Ask | None, say: Say) -> bool:
    say("")
    say("ℹ Your fork is not tracking the official Hermes repository.")  # noqa: RUF001 (main's text)
    say("  This means you may miss updates from NousResearch/hermes-agent.")
    say("")
    if ask is None:
        say("  Skipping upstream setup (non-interactive run).")
        say(f"  Add it later with: {ADD_UPSTREAM}")
        return False
    if ask("Add official repo as 'upstream' remote? [Y/n]: ").strip().lower() not in ("", "y", "yes"):
        say(f"  Skipped. Run '{ADD_UPSTREAM}' to add later.")
        with contextlib.suppress(OSError):  # asked again next time: never a reason to fail the update
            (home / SKIP_PROMPT).touch()
        return False
    say("→ Adding upstream remote...")
    if tree.git("remote", "add", "upstream", OFFICIAL_URL).returncode != 0:
        say("  ✗ Failed to add upstream remote. Skipping upstream sync.")
        return False
    say(f"  ✓ Added upstream: {OFFICIAL_URL}")
    return True


def _count(tree: Tree, base: str, head: str) -> int | None:
    """Commits on *head* that *base* lacks; None when git cannot tell."""
    if not base or not head:
        return None
    counted = tree.git("rev-list", "--count", f"{base}..{head}")
    text = counted.stdout.strip()
    return int(text) if counted.returncode == 0 and text.isdigit() else None
