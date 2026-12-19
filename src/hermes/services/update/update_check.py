"""`hermes update --check`: fetch, compare, change nothing. `--json` is the desktop's one-line form."""

import json

from hermes.services.update import fork
from hermes.services.update.checkout import Say, Tree
from hermes.services.update.target import RELEASES, Relation, SourceError, Target, place, resolve


def check(tree: Tree, channel: str, branch: str, current: str, say: Say, *, as_json: bool, fork_install: bool = False
          ) -> int:
    """`main`'s `_cmd_update_check`: a release channel's verdict names the release (`channel_compare_branch`),
    a branch's counts the commits behind its tip (`report_rev_list_verdict`). `main` is compared with the
    official repository's when the checkout has an `upstream` remote (a fork that follows it) and that fetch
    works, else with origin's (`fetch_compare_branch`).

    `--json` (the desktop's form, the rewrite's own) answers what `hermes update` would then install: on a fork
    (*fork_install*) following upstream, upstream's commit only when the fork has none of its own (`fork.follow`,
    the update's decision), so an app never offers an update the update then skips; elsewhere origin's."""
    release = channel in RELEASES
    if not as_json:
        say(f"→ Update channel: {channel}")
    target = None
    if not release and branch == "main" and not as_json:
        target = _upstream_target(tree, channel, say)
    try:
        if target is None:
            if not as_json and not release:
                say("→ Fetching from origin...")
            target = resolve(tree, channel, branch)
    except SourceError as error:
        if as_json:
            say(json.dumps({"available": False, "current": current, "latest": None, "error": str(error)}))
        else:
            say(f"✗ {error}")
        return 1
    if as_json and fork_install and not release and branch == "main" and fork.has_upstream(tree):
        upstream = fork.fetch_upstream(tree)
        target = fork.follow(tree, target, upstream, _quiet).target if upstream else target
    available = target.relation is not Relation.CURRENT
    if as_json:
        latest = target.ref if target.ref.startswith(("v", "canary.")) else tree.short(target.sha)
        say(json.dumps({"available": available, "current": current, "latest": latest}))
    elif release:
        _release_verdict(tree, target, say)
    elif not available:
        say("✓ Already up to date.")
    else:
        noun = "commit" if target.behind == 1 else "commits"
        say(f"⚕ Update available: {target.behind} {noun} behind {target.ref}.")
        say("  Run 'hermes update' to install.")
    return 0


def _upstream_target(tree: Tree, channel: str, say: Say) -> Target | None:
    if not fork.has_upstream(tree):
        return None
    say("→ Fetching from upstream...")
    upstream = fork.fetch_upstream(tree)
    return place(tree, Target(channel, "upstream/main", upstream, Relation.CURRENT, 0)) if upstream else None


def _quiet(_line: str) -> None:
    pass


def _release_verdict(tree: Tree, target: Target, say: Say) -> None:
    label = f"{target.channel} {target.ref} ({target.sha[:12]})"
    if target.relation is not Relation.CURRENT:
        say(f"→ Selected release available: {label}")
        say("  Run `hermes update` to install it.")
    elif tree.head() == target.sha:
        say(f"✓ Up to date with the latest release ({label}).")
    else:  # the checkout contains the release and more: updates only move forward
        say(
            f"✓ No newer release: {target.channel} {target.ref}; this checkout is newer and waits for the next"
            " release (`hermes update --set-channel main` follows every commit)."
        )
