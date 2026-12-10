"""The system prompt as data: `PromptInputs` in, `PromptSnapshot` out.

Built once per conversation, persisted with the session, restored byte for byte. Nothing
re-parses prompt text: the facts a later step needs ride in `PromptSnapshot.meta`.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.clock import Instant
    from hermes.core.config.store import Config
    from hermes.core.home import Home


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


@dataclass(frozen=True, slots=True)
class PromptSection:
    """One named block of the prompt (identity, skills index, environment, ...)."""

    name: str
    text: str


@dataclass(frozen=True, slots=True)
class PromptSnapshot:
    text: str                          # the exact system message content
    sections: tuple[PromptSection, ...]
    meta: Mapping[str, str]            # model, provider, platform, cwd, session_id, ...
