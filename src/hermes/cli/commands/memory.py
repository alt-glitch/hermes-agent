"""`hermes memory` (status, setup, off, reset): the command-line side. The verbs and their screens are
`hermes.services.memory`'s; here the profile's effective config is read (`.env` over the launch
environment), the CLI's toolsets decide whether the model has the memory tool (offered only while one
store is on), and the home is named as the user knows it.

Provider discovery reads manifests. Only the selected, explicitly enabled plugin is probed.
"""

import os
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.config.store import ConfigStore
from hermes.core.profiles.ownership import marker
from hermes.services.memory import State, backends

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.services.memory import ProviderPlugin


def main(ctx: Context) -> int:
    """The group: a verb's handler, or `status` when none is given (as `main`)."""
    action = getattr(ctx.args, "memory_command", None)
    return {"setup": setup, "off": off, "reset": reset}.get(action or "", status)(ctx)


def status(ctx: Context) -> int:
    from hermes.services.memory import MemorySettings
    from hermes.services.memory import status as show
    from hermes.tools.toolsets import Table, platform_toolsets

    config = effective.config(ctx, "hermes memory status")
    settings = MemorySettings.parse(config.data)
    toolsets = platform_toolsets(Table.load(), config.data, "cli", include_default_mcp=False)
    tool = "memory" in toolsets and (settings.memory_enabled or settings.user_profile_enabled)
    candidates = _plugins(ctx)
    if not ctx.ignores_user_config:
        candidates += backends(ctx.home, ctx.environ, Path.cwd(), config, settings.provider)
    return show(settings, tool, candidates, print)


def setup(ctx: Context) -> int:
    from hermes.services.memory import setup as choose

    wanted = getattr(ctx.args, "provider", None)
    candidates = _plugins(ctx)
    if not ctx.ignores_user_config:
        config = effective.config(ctx, "hermes memory setup")
        candidates += backends(ctx.home, ctx.environ, Path.cwd(), config, wanted or "")
    if wanted:
        for candidate in candidates:
            if candidate.name != wanted or candidate.state is State.LEGACY:
                continue
            if owner := marker(ctx.home):
                print(owner.message())
                return 1
            if candidate.state is State.AVAILABLE:
                ConfigStore(ctx.home.path).set(("memory", "provider"), wanted)
                print(f"\n  Memory provider: {wanted}")
                print("  Activation saved to config.yaml\n")
                return 0
            print(f"  {wanted}: {candidate.state.value}. {candidate.hint}")
            return 1
    return choose(wanted, candidates, lambda name: _install_hint(ctx, name), print)


def off(ctx: Context) -> int:
    from hermes.services.memory import off as turn_off

    return turn_off(ConfigStore(ctx.home.path), print)


def reset(ctx: Context) -> int:
    from hermes.cli.entry import placeholders
    from hermes.services.memory import Target
    from hermes.services.memory import reset as erase

    shown = placeholders(ctx.home, ctx.environ)["home"]
    return erase(ctx.home.path / "memories", shown, Target(ctx.args.target), bool(ctx.args.yes), input, print)


def _plugins(ctx: Context) -> list[ProviderPlugin]:
    """Where `main` looks: the profile's plugins, and the project's when `HERMES_ENABLE_PROJECT_PLUGINS` is on."""
    from hermes.core.scalars import parse_bool
    from hermes.services.memory import installed

    roots = [ctx.home.path / "plugins"]
    if parse_bool(ctx.environ.get("HERMES_ENABLE_PROJECT_PLUGINS"), False):
        roots.append(Path(os.getcwd()) / ".hermes" / "plugins")
    return installed(roots)


def _install_hint(ctx: Context, name: str) -> str | None:
    """`hermes [-p <profile>] plugins install <name>` when the shipped catalog has *name* as a memory
    provider; `-p` is left out only for the default profile while no other one is sticky."""
    from hermes.core.home import ProfileStore
    from hermes.plugins import catalog_entry

    entry = catalog_entry(name)
    if entry is None or entry.category != "memory":
        return None
    profile = ctx.home.profile
    sticky = ProfileStore(ctx.home.root).read_sticky()
    if profile.is_default and sticky in (None, "default"):
        return f"hermes plugins install {name}"
    return f"hermes -p {profile.name} plugins install {name}"
