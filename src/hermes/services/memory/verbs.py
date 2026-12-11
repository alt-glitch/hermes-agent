"""`hermes memory status|setup|off|reset` with `main`'s screens.

Each takes what it needs already parsed (`MemorySettings`, the provider plugins found, the profile's
`ConfigStore`) and prints through *say*.
"""

import enum
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import MISSING, Document
from hermes.services.memory.providers import ProviderPlugin
from hermes.services.memory.settings import MemorySettings

Say = Callable[[str], None]
Ask = Callable[[str], str]  # raises EOFError / KeyboardInterrupt when the user leaves

NOT_LOADED = "  This build does not load memory provider plugins yet; built-in memory (MEMORY.md / USER.md) is used."


def _mark(enabled: bool) -> str:
    return "enabled ✓" if enabled else "disabled ✗"


def status(
    settings: MemorySettings,
    memory_tool: bool,
    plugins: list[ProviderPlugin],
    install_hint: Callable[[str], str | None],
    say: Say,
) -> int:
    """The built-in switches, the provider and its settings, and the provider plugins found. A provider that is not
    installed reads as in `main` (and how to install it); one that is installed says this build does not load it."""
    say("\nMemory status\n" + "─" * 40)
    say("  Built-in (MEMORY.md / USER.md):")
    say(f"    Memory injection:   {_mark(settings.memory_enabled)}")
    say(f"    User profile:       {_mark(settings.user_profile_enabled)}")
    say(f"    Memory tool:        {_mark(memory_tool)}")
    say(f"  Provider:  {settings.provider or '(none — built-in only)'}")
    if settings.provider:
        if settings.shown_settings:
            say(f"\n  {settings.provider} config:")
            for key, value in settings.shown_settings:
                say(f"    {key}: {value}")
        if any(p.name == settings.provider for p in plugins):
            say("\n  Plugin:    not available in this build ✗")
            say(NOT_LOADED)
        else:
            say("\n  Plugin:    NOT installed ✗")
            hint = install_hint(settings.provider)
            say(
                f"  Install it with: {hint}"
                if hint
                else f"  Install the '{settings.provider}' memory plugin to ~/.hermes/plugins/"
            )
    if plugins:
        say("\n  Installed plugins:")
        for plugin in plugins:
            active = " ← active" if plugin.name == settings.provider else ""
            say(f"    • {plugin.name}  (not loaded by this build){active}")
    say("")
    return 0


def setup(
    wanted: str | None, plugins: list[ProviderPlugin], install_hint: Callable[[str], str | None], say: Say
) -> int:
    """`setup` without a provider plugin this build can load: say what was found and change nothing."""
    if wanted:
        if any(p.name == wanted for p in plugins):
            say(f"\n  Memory provider '{wanted}' is installed, but this build cannot set it up.")
            say(NOT_LOADED + "\n")
            return 1
        say(f"\n  Memory provider '{wanted}' not found.")
        hint = install_hint(wanted)
        if hint:
            say(f"  It is a catalog plugin that is not installed. Install it with: {hint}\n")
        else:
            say("  Run 'hermes memory setup' to see available providers.\n")
        return 0
    if not plugins:
        say("\n  No memory provider plugins detected.")
        say(
            "  Install one from the plugin catalog (e.g. `hermes plugins install honcho`; "
            "`hermes plugins browse` lists them) and try again.\n"
        )
        return 0
    say(f"\n  Memory provider plugins installed: {', '.join(p.name for p in plugins)}.")
    say(NOT_LOADED)
    say("  To stop naming one in config: hermes memory off\n")
    return 0  # nothing failed and nothing changed, as main's picker closed without a choice


def off(store: ConfigStore, say: Say) -> int:
    """No external provider: `memory.provider: ''` where the file names one, under the file's lock, every
    other byte kept. A file that names none is left alone: `main`'s save writes a value equal to its default
    ('') only at a path the file already has."""

    def edit(doc: Document) -> None:
        if doc.get(("memory", "provider")) is not MISSING:
            doc.set(("memory", "provider"), "")

    store.update(edit)
    say("\n  ✓ Memory provider: built-in only")
    say("  Saved to config.yaml\n")
    return 0


class Target(enum.StrEnum):
    ALL = "all"
    MEMORY = "memory"
    USER = "user"


@dataclass(frozen=True, slots=True)
class MemoryFile:
    name: str
    what: str


FILES = {Target.MEMORY: MemoryFile("MEMORY.md", "agent notes"), Target.USER: MemoryFile("USER.md", "user profile")}


def reset(folder: Path, shown: str, target: Target, confirmed: bool, ask: Ask, say: Say) -> int:
    """Erase the chosen built-in memory files of *folder* (`<home>/memories`), after a typed `yes`
    unless *confirmed*. *shown* is the home as the user knows it (`~/.hermes`)."""
    chosen = [FILES[t] for t in (Target.MEMORY, Target.USER) if target in (Target.ALL, t)]
    present = [(f, (folder / f.name).stat().st_size) for f in chosen if (folder / f.name).exists()]
    if not present:
        say(f"\n  Nothing to reset — no memory files found in {shown}/memories/\n")
        return 0
    say("\n  This will permanently erase the following memory files:")
    for f, size in present:
        say(f"    ◆ {f.name} ({f.what}) — {size:,} bytes")
    if not confirmed:
        try:
            answer = ask("\n  Type 'yes' to confirm: ").strip().lower()
        except EOFError, KeyboardInterrupt:
            say("\n  Cancelled.\n")
            return 0
        if answer != "yes":
            say("  Cancelled.\n")
            return 0
    for f, _size in present:
        (folder / f.name).unlink()
        say(f"  ✓ Deleted {f.name} ({f.what})")
    say("\n  Memory reset complete. New sessions will start with a blank slate.")
    say(f"  Files were in: {shown}/memories/\n")
    return 0
