"""`hermes profile use|show|alias|describe|rename|delete`: the verbs on one existing profile.

Each refusal reads and lands where the old command put it (most on stdout, exit 1)."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from hermes.cli.commands import _profile_names as names
from hermes.core import home as homes

if TYPE_CHECKING:
    from hermes.cli.context import Context


def use_profile(ctx: Context) -> int:
    raw = ctx.args.profile_name
    store = ctx.home.store
    try:
        profile = names.parse(raw)
        if not names.is_live(store, profile):
            raise names.Refused(f"Error: {names.missing(store, profile)}")
        store.write_sticky(profile)
    except homes.InvalidProfileName as refused:
        return names.Refused(f"Error: {refused}").report()
    except names.Refused as refused:
        return refused.report()
    except OSError as error:
        return names.Refused(f"Error: {error}").report()
    # The old message names the platform default whatever the root is, and echoes the name as typed.
    sys.stdout.write("Switched to: default (~/.hermes)\n" if raw == "default" else f"Switched to: {raw}\n")
    return 0
