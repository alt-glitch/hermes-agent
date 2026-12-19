"""Where an update goes: the channel's target commit on origin, and how far the checkout is from it.

Channels: `main` (or any branch, `--branch`) follows the branch tip; `stable` the highest published
`vX.Y.Z` tag; `canary` the newest `canary.<stamp>-vX.Y.Z` tag. Updates only move forward: a target
the checkout already contains is "up to date" (a stable tag behind a checkout on `main`).
"""

import re
from collections.abc import Callable
from enum import Enum
from typing import NamedTuple

from hermes.services.update.checkout import Tree

RELEASES = ("stable", "canary")  # channels whose target is a published release tag, not a branch tip
_STABLE = re.compile(r"v(0|[1-9]\d{0,2})\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
_CANARY = re.compile(r"canary\.(20\d{6}T\d{6}Z)-v(0|[1-9]\d{0,2})\.(0|[1-9]\d*)\.(0|[1-9]\d*)")


class SourceError(Exception):
    """The target could not be found or reached; the message is for the user."""


class Relation(Enum):
    CURRENT = "current"  # the checkout is at the target or already contains it
    BEHIND = "behind"  # the target contains the checkout: a fast-forward
    DIVERGED = "diverged"  # both have commits the other lacks (local commits on the branch)


class Target(NamedTuple):
    channel: str
    ref: str  # what the user is told: `origin/main`, `v1.2.3`
    sha: str
    relation: Relation
    behind: int  # commits the checkout lacks


def resolve(tree: Tree, channel: str, branch: str) -> Target:
    """Fetch from origin what *channel* needs and place the checkout relative to its target."""
    if channel in ("stable", "canary"):
        fetched = tree.git("fetch", "--quiet", "--tags", "--force", "origin", timeout=300)
        _fetched_or_raise(tree, fetched.returncode, fetched.stderr)
        tags = tree.git("tag", "--list").stdout.split()
        ref = _newest(tags, channel)
        if ref is None:
            raise SourceError(f"No {channel} release is published on origin. Use `hermes update --channel main`.")
        sha = _sha(tree, f"refs/tags/{ref}^{{commit}}")
    else:
        fetched = tree.git("fetch", "--quiet", "origin", branch, timeout=300)
        _fetched_or_raise(tree, fetched.returncode, fetched.stderr)
        ref, sha = f"origin/{branch}", _sha(tree, "FETCH_HEAD")
    return place(tree, Target(channel, ref, sha, Relation.CURRENT, 0))


def place(tree: Tree, target: Target) -> Target:
    """`target` placed relative to the checkout's HEAD as it is now (again, after a branch switch)."""
    head = _sha(tree, "HEAD")
    behind = int(tree.git("rev-list", "--count", f"HEAD..{target.sha}").stdout.strip() or 0)
    if behind == 0:
        relation = Relation.CURRENT
    elif tree.git("merge-base", "--is-ancestor", head, target.sha).returncode == 0:
        relation = Relation.BEHIND
    else:
        relation = Relation.DIVERGED
    return target._replace(relation=relation, behind=behind)


def _http(stderr: str, *codes: str) -> bool:
    return any(f"HTTP {code}" in stderr or f"returned error: {code}" in stderr for code in codes)


# `main`'s `_FETCH_FAILURE_RULES` (update_cmd_git.py): the first that matches git's stderr names the cause.
_FETCH_FAILURES: tuple[tuple[Callable[[str], bool], str], ...] = (
    (
        lambda s: _http(s, "429") or "rate limit" in s.lower(),
        "GitHub is rate limiting requests or having an outage (HTTP 429) — try again in 5 minutes.",
    ),
    (
        lambda s: _http(s, "500", "502", "503", "504"),
        "GitHub appears to be having an outage — try again in a few minutes (https://www.githubstatus.com).",
    ),
    (
        lambda s: "Could not resolve host" in s or "unable to access" in s,
        "Network error — cannot reach the remote repository.",
    ),
    (
        lambda s: "could not read Username" in s or "terminal prompts disabled" in s,
        "GitHub rejected the anonymous fetch (asked for a login) — this usually means a GitHub outage;"
        " try again in a few minutes (https://www.githubstatus.com). If it persists, check"
        " `git remote -v` points at a public repo.",
    ),
    (lambda s: "Authentication failed" in s, "Authentication failed — check your git credentials or SSH key."),
    (
        lambda s: "Permission denied (publickey)" in s or "Host key verification failed" in s,
        "SSH authentication failed — check your SSH key is added to GitHub, or switch"
        " `origin` to HTTPS: `git remote set-url origin https://github.com/NousResearch/hermes-agent.git`.",
    ),
)


def _fetched_or_raise(tree: Tree, code: int, stderr: str) -> None:
    """`main`'s `_print_fetch_failure`: the cause (for a checkout git rejects, the installer's repair), then git's
    own words (15 lines at most)."""
    if code == 0:
        return
    stderr = stderr.strip()
    cause = tree.damaged() if tree.rejected_by_git(stderr) else next(
        (text for matches, text in _FETCH_FAILURES if matches(stderr)), "Failed to fetch updates from origin.")
    lines = stderr.splitlines()
    shown = [f"  {line}" for line in lines[:15]]
    if len(lines) > 15:
        shown.append(f"  ... ({len(lines) - 15} more lines omitted)")
    raise SourceError("\n".join([cause, *shown]))


def _sha(tree: Tree, ref: str) -> str:
    done = tree.git("rev-parse", "--verify", "--quiet", ref)
    if done.returncode != 0:
        raise SourceError(f"git cannot resolve {ref}")
    return done.stdout.strip()


def _newest(tags: list[str], channel: str) -> str | None:
    if channel == "stable":
        stable = [(tuple(map(int, m.groups())), t) for t in tags if (m := _STABLE.fullmatch(t))]
        return max(stable)[1] if stable else None
    canary = [(m[1], t) for t in tags if (m := _CANARY.fullmatch(t))]
    return max(canary)[1] if canary else None
