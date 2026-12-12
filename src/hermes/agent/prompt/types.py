"""The system prompt as data: `PromptInputs` in, `PromptSnapshot` out.

Built once per conversation, persisted with the session, restored byte for byte. Nothing
re-parses prompt text: the facts a later step needs ride in `PromptSnapshot.meta`.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from hermes.core.clock import Instant
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills.index import SkillLine


@dataclass(frozen=True, slots=True)
class Host:
    """The machine a local backend's tools run on, as the prompt names it."""

    name: str                          # "Linux (6.6.0)", "macOS (15.1)", "WSL (Windows Subsystem for Linux)"
    wsl: bool
    windows: bool                      # native Windows (not WSL)


@dataclass(frozen=True, slots=True)
class PromptInputs:
    """Every input the prompt reads, gathered once by the caller."""

    home: Home
    cwd: Path
    scratch: Path                      # TMPDIR for tools (created by the caller)
    config: Config
    environ: Mapping[str, str]
    model: str
    provider: str
    platform: str                      # "cli", ...
    session_id: str | None
    started: Instant                   # the "Conversation started:" moment
    tool_names: frozenset[str]         # the pinned surface's names (guidance depends on them)
    host: Host | None = None           # None: this machine (`facts.probe_host()`)


@dataclass(frozen=True, slots=True)
class PromptSection:
    """One named block of the prompt (identity, skills index, environment, ...)."""

    name: str
    text: str
    tier: str = "stable"               # cache tier: stable, context or volatile


@dataclass(frozen=True, slots=True)
class ContextFile:
    """The result of considering one file for the prompt. No file contents leave the builder."""

    label: str
    tokens: int
    status: Literal["loaded", "truncated", "shadowed", "blocked", "flagged", "empty", "unreadable", "skipped"]


@dataclass(frozen=True, slots=True)
class PromptSnapshot:
    text: str                          # the exact system message content
    sections: tuple[PromptSection, ...]
    meta: Mapping[str, str]            # model, provider, platform, cwd, session_id, ...
    files: tuple[ContextFile, ...] = ()
    skill_lines: tuple[SkillLine, ...] = ()

    def tier(self, name: str) -> str:
        """The text of one cache tier (stable, context, volatile), as the prompt joins it."""
        return "\n\n".join(s.text for s in self.sections if s.tier == name)
