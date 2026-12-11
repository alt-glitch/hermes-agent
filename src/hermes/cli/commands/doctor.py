"""`hermes doctor`: `--ack ID` records that the user has read a security advisory.

The diagnostic run itself checks every domain (packages, credentials, the gateway, tool backends,
the endpoint a turn would call); it waits for the packages that own those facts.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.yaml import Document

# The advisories this build knows, by id (main's `hermes_cli/security_advisories.py`).
ADVISORIES = ("shai-hulud-2026-05",)
RED, GREEN, RESET = "\033[31m", "\033[32m", "\033[0m"


def main(ctx: Context) -> int:
    if ctx.args.ack:
        return ack(ctx, ctx.args.ack)
    raise NotBuilt("hermes doctor")


def ack(ctx: Context, advisory: str) -> int:
    """Add *advisory* to `security.acked_advisories` (a list; anything else there is replaced)."""
    from hermes.core.config.store import ConfigStore, Unreadable

    if advisory not in ADVISORIES:
        _say(ctx, f"Unknown advisory ID: {advisory!r}. Known IDs: {', '.join(sorted(ADVISORIES))}", RED)
        return 2

    def change(doc: Document) -> None:
        existing = doc.get(("security", "acked_advisories"))
        existing = list(existing) if isinstance(existing, list) else []
        if advisory not in existing:
            doc.set(("security", "acked_advisories"), [*existing, advisory])

    try:
        ConfigStore(ctx.home.path).update(change)
    except (Unreadable, ValueError, OSError):
        _say(ctx, f"  ✗ Could not save the acknowledgement for {advisory}. Make sure {_shown(ctx)}/config.yaml is "
             f"writable (`hermes config path` prints the exact file), then re-run `hermes doctor --ack {advisory}`.",
             RED)
        return 1
    _say(ctx, f"  ✓ Acknowledged advisory {advisory}. It will no longer trigger startup banners.", GREEN)
    return 0


def _say(ctx: Context, text: str, colour: str) -> None:
    environ = ctx.environ
    painted = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()
    print(f"{colour}{text}{RESET}" if painted else text)


def _shown(ctx: Context) -> str:
    from hermes.core import paths

    account = paths.user_home(ctx.environ) or os.path.expanduser("~")
    try:
        return "~/" + ctx.home.path.relative_to(account).as_posix()
    except ValueError:
        return str(ctx.home.path)
