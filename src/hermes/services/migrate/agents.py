"""The agents `hermes migrate` (and first-time setup) offer to import from, and how their import is run.

Importing is not done here: it is the `agent-importers` catalog plugin's `hermes import-agent <agent>`, as in
`main` since the importers left core. This module knows which agents exist, how to tell that one was used on
this computer (a few directory checks, nothing installed or read), and the child command line that runs the
plugin's import for one of them with the user's flags.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.core.home import Home

PLUGIN: Final = "agent-importers"
NOT_HERE: Final = ("Importing other agents is not available in this version of Hermes, so nothing was imported; "
                   "the other agent's files are left as they are.")
"""What `hermes migrate` and first-time setup say without the plugin: it is left out of this version (operator,
2026-12-13; REASONS)."""


def importer_installed(home: Path) -> bool:
    """Whether the profile at *home* has an `agent-importers` plugin this Hermes can run (written for its plugin
    API)."""
    return (home / "plugins" / PLUGIN / "plugin.toml").is_file()


@dataclass(frozen=True, slots=True)
class Source:
    """One agent: `name` is the `import-agent` argument; `dirs` (under the account home, or absolute) show it
    is used here, the first found wins; `exports` are globs of export files the plugin can read;
    `setup_flags` are what first-time setup adds for it (never `hermes migrate`)."""

    name: str
    label: str
    dirs: tuple[str, ...]
    exports: tuple[str, ...] = ()
    setup_flags: tuple[str, ...] = ()


SOURCES: Final = (
    # Core's old setup step migrated OpenClaw's allowlisted API keys and bot tokens after the preview.
    Source("openclaw", "OpenClaw", (".openclaw", ".clawdbot", ".moltbot"), setup_flags=("--migrate-secrets",)),
    Source("claude-code", "Claude Code", (".claude",)),
    Source("codex", "Codex CLI", (".codex",)),
    Source("cursor", "Cursor", (".cursor",)),
    # Grok Bot lives in its cloud account: the desktop app's dirs only show it is used here.
    Source("grok-bot", "Grok Bot", ("Library/Application Support/Grok Bot", "/Applications/Grok Bot.app",
                                    "Applications/Grok Bot.app", ".config/Grok Bot", "AppData/Roaming/Grok Bot",
                                    "AppData/Local/Programs/Grok Bot"), exports=("Downloads/grok-bot-export*",)),
    # OpenBot (nightly-labs/openbot): Electron user data with openbot.db, per OS, or its agent workspaces.
    Source("openbot", "OpenBot", ("Library/Application Support/OpenBot", ".config/OpenBot",
                                  "AppData/Roaming/OpenBot", "OpenBot/Agents")),
)
BY_NAME: Final = {source.name: source for source in SOURCES}


def detect(account: Path) -> list[tuple[Source, Path]]:
    """The sources with a setup under *account* (the user's home), each with what was found."""
    found = []
    for source in SOURCES:
        where = next((p for p in (account / d for d in source.dirs) if p.is_dir()), None)
        where = where or next((p for glob in source.exports for p in sorted(account.glob(glob))), None)
        if where is not None:
            found.append((source, where))
    return found


@dataclass(frozen=True, slots=True)
class Flags:
    """What the user asked `hermes migrate <agent>` for, passed on to `hermes import-agent`."""

    dry_run: bool = False
    overwrite: bool = False
    yes: bool = False
    activate_routines: bool = False
    migrate_secrets: bool = False
    source: Path | None = None
    bots: tuple[str, ...] = ()

    def argv(self) -> tuple[str, ...]:
        named = (("--dry-run", self.dry_run), ("--overwrite", self.overwrite), ("--yes", self.yes),
                 ("--activate-routines", self.activate_routines), ("--migrate-secrets", self.migrate_secrets))
        out = [flag for flag, on in named if on]
        if self.source is not None:
            out += ["--source", str(self.source)]
        for bot in self.bots:
            out += ["--bot", bot]
        return tuple(out)


def import_argv(hermes: Sequence[str], home: Home, source: Source, flags: Flags, *, from_setup: bool) -> list[str]:
    """`hermes -p <profile> import-agent <agent> ...`. The profile is always named, so a sticky active profile
    cannot send the import to another profile (`main` named the root as `--profile default` for the same
    reason). `from_setup`: setup's own flags for the source and `--from-setup` (the plugin speaks as a step of
    setup)."""
    setup = (*source.setup_flags, *flags.argv(), "--from-setup") if from_setup else flags.argv()
    return [*hermes, "-p", home.profile.name, "import-agent", source.name, *setup]
