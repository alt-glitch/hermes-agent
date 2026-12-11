"""`hermes memory status`: the built-in memory switches, and the external provider, if any.

The built-in part is read from config the way the runtime reads it: the two store switches
(`memory.memory_enabled`, `memory.user_profile_enabled`) and whether the CLI's toolsets give the
model the memory tool (it is offered only while at least one store is on).

An external provider is a plugin whose code answers whether it is available and what it needs;
this build loads no memory provider plugins yet, so a profile that selects one or has one
installed is refused before any output rather than reported wrongly.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context

WHAT = "hermes memory status"


def status(ctx: Context) -> int:
    from hermes.cli.commands import _effective
    from hermes.core.scalars import parse_bool
    from hermes.tools.toolsets import Table, platform_toolsets

    config = _effective.config(ctx, WHAT)
    section: Any = config.get("memory")
    memory: Mapping[str, Any] = section if isinstance(section, dict) else {}
    provider = memory.get("provider") or ""
    if provider:
        raise NotBuilt(f"{WHAT} (with an external memory provider)")
    if _provider_plugins(ctx):
        raise NotBuilt(f"{WHAT} (with memory provider plugins installed)")
    notes = parse_bool(memory.get("memory_enabled"), True)
    user = parse_bool(memory.get("user_profile_enabled"), True)
    toolsets = platform_toolsets(Table.load(), config.data, "cli", include_default_mcp=False)
    tool = "memory" in toolsets and (notes or user)
    print("\nMemory status\n" + "─" * 40)
    print("  Built-in (MEMORY.md / USER.md):")
    print(f"    Memory injection:   {_mark(notes)}")
    print(f"    User profile:       {_mark(user)}")
    print(f"    Memory tool:        {_mark(tool)}")
    print("  Provider:  (none — built-in only)")
    print()
    return 0


def _mark(enabled: bool) -> str:
    return "enabled ✓" if enabled else "disabled ✗"


def _provider_plugins(ctx: Context) -> list[Path]:
    """Plugin directories main would offer as memory providers: the profile's own, and the project's
    when `HERMES_ENABLE_PROJECT_PLUGINS` is on. Read as text and parsed, never imported."""
    from hermes.core.scalars import parse_bool

    roots = [ctx.home.path / "plugins"]
    if parse_bool(ctx.environ.get("HERMES_ENABLE_PROJECT_PLUGINS"), False):
        roots.append(Path(os.getcwd()) / ".hermes" / "plugins")
    found = []
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        found += [c for c in children if c.is_dir() and not c.name.startswith(("_", ".")) and _is_provider(c)]
    return found


def _is_provider(folder: Path) -> bool:
    """A package whose modules name the provider contract (main reads the same words, then parses to
    be sure; a refusal needs no more certainty than the words)."""
    if not (folder / "__init__.py").is_file():
        return False
    for module in sorted(folder.glob("*.py")):
        try:
            text = module.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if "register_memory_provider" in text or "MemoryProvider" in text:
            return True
    return False
