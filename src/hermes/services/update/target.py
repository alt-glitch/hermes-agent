"""Where an update goes: the channel's target commit on origin, and how far the checkout is from it.

Channels: `main` (or any branch, `--branch`) follows the branch tip; `stable` the highest published
`vX.Y.Z` tag; `canary` the newest `canary.<stamp>-vX.Y.Z` tag. Updates only move forward: a target
the checkout already contains is "up to date" (a stable tag behind a checkout on `main`).
"""

import re
from enum import Enum
from typing import NamedTuple

from hermes.services.update.checkout import Tree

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
        _fetched_or_raise(fetched.returncode, fetched.stderr)
        tags = tree.git("tag", "--list").stdout.split()
        ref = _newest(tags, channel)
        if ref is None:
            raise SourceError(f"No {channel} release is published on origin. Use `hermes update --channel main`.")
        sha = _sha(tree, f"refs/tags/{ref}^{{commit}}")
    else:
        fetched = tree.git("fetch", "--quiet", "origin", branch, timeout=300)
        _fetched_or_raise(fetched.returncode, fetched.stderr)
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


def _fetched_or_raise(code: int, stderr: str) -> None:
    if code != 0:
        detail = next((line for line in reversed(stderr.strip().splitlines()) if line.strip()), "")
        raise SourceError(f"Could not fetch from origin: {detail or f'git exited {code}'}")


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
