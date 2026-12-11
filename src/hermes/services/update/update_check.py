"""`hermes update --check`: fetch, compare, change nothing. `--json` is the desktop's one-line form."""

from __future__ import annotations

import json

from hermes.services.update.target import Relation, SourceError, resolve
from hermes.services.update.checkout import Say, Tree


def check(tree: Tree, channel: str, branch: str, current: str, say: Say, *, as_json: bool) -> int:
    if not as_json:
        say(f"→ Update channel: {channel}")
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
    elif not available:
        say("✓ Already up to date.")
    else:
        noun = "commit" if target.behind == 1 else "commits"
        say(f"⚕ Update available: {target.behind} {noun} behind {target.ref}.")
        say("  Run 'hermes update' to install.")
    return 0
