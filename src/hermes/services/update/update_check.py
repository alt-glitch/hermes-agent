"""`hermes update --check`: fetch, compare, change nothing. `--json` is the desktop's one-line form."""

import json

from hermes.services.update.checkout import Say, Tree
from hermes.services.update.target import RELEASES, Relation, SourceError, Target, resolve


def check(tree: Tree, channel: str, branch: str, current: str, say: Say, *, as_json: bool) -> int:
    """`main`'s `_cmd_update_check`: a release channel's verdict names the release (`channel_compare_branch`),
    a branch's counts the commits behind its tip (`report_rev_list_verdict`)."""
    release = channel in RELEASES
    if not as_json:
        say(f"→ Update channel: {channel}")
        if not release:
            say("→ Fetching from origin...")
    try:
        target = resolve(tree, channel, branch)
    except SourceError as error:
        if as_json:
            say(json.dumps({"available": False, "current": current, "latest": None, "error": str(error)}))
        else:
            say(f"✗ {error}")
        return 1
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
