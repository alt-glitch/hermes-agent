"""`hermes memory status`: the built-in memory switches, and the external provider, if any.

The built-in part is read from config the way the runtime reads it: the two store switches
(`memory.memory_enabled`, `memory.user_profile_enabled`) and whether the CLI's toolsets give the
model the memory tool (it is offered only while at least one store is on).

An external provider is a plugin whose code answers whether it is available and what it needs.
This build loads no memory provider plugin yet (plugin API 1 has no memory backend), so a profile
that selects one is told so: the provider is named, its plugin is reported not available in this
build, and built-in memory is what runs. Provider plugins found in the profile are listed, not loaded.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context

WHAT = "hermes memory status"


def status(ctx: Context) -> int:
    from hermes.cli.commands.config import effective
    from hermes.core.scalars import parse_bool
    from hermes.tools.toolsets import Table, platform_toolsets

    config = effective.config(ctx, WHAT)
    section: Any = config.get("memory")
    memory: Mapping[str, Any] = section if isinstance(section, dict) else {}
    provider = str(memory.get("provider") or "")
    installed = _provider_plugins(ctx)
    notes = parse_bool(memory.get("memory_enabled"), True)
    user = parse_bool(memory.get("user_profile_enabled"), True)
    toolsets = platform_toolsets(Table.load(), config.data, "cli", include_default_mcp=False)
    tool = "memory" in toolsets and (notes or user)
    print("\nMemory status\n" + "─" * 40)
    print("  Built-in (MEMORY.md / USER.md):")
    print(f"    Memory injection:   {_mark(notes)}")
    print(f"    User profile:       {_mark(user)}")
    print(f"    Memory tool:        {_mark(tool)}")
    print(f"  Provider:  {provider or '(none — built-in only)'}")
    if provider:
        _provider_rows(provider, memory.get(provider))
    if installed:
        print("\n  Installed plugins:")
        for folder in installed:
            print(f"    • {folder.name}  (not loaded by this build){' ← active' if folder.name == provider else ''}")
    print()
    return 0


def _provider_rows(provider: str, settings: Any) -> None:
    """main's rows for the chosen provider: its settings (secret-named keys masked), then whether its
    plugin can run. None can here, and the user is told what runs instead."""
    from hermes.core.redact import is_secret_field_name, mask_secret

    if isinstance(settings, dict) and settings:
        print(f"\n  {provider} config:")
        for key, value in settings.items():
            shown = mask_secret(str(value)) if is_secret_field_name(str(key)) and value else value
            print(f"    {key}: {shown}")
    print("\n  Plugin:    not available in this build ✗")
    print("  This build does not load memory provider plugins yet; built-in memory (MEMORY.md / USER.md) is used.")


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
