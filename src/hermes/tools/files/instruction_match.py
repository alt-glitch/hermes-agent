"""Path matching shared with the isolated Python file worker. No host filesystem lookups."""

import fnmatch
import os
import unicodedata
from pathlib import Path
from typing import NamedTuple


class Instruction(NamedTuple):
    label: str
    named: str
    resolved: str


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def instruction(named: Path, resolved: Path, homes: tuple[Path, ...], patterns: tuple[str, ...]) -> Instruction | None:
    """Judge both link directions. Case folding can change a glob's character count."""
    normalized = Path(os.path.normpath(named))
    for candidate in (normalized, resolved):
        base = candidate.name
        if _fold(base) in {"agents.md", "claude.md", "soul.md", ".cursorrules"} or any(
            fnmatch.fnmatchcase(base.lower(), pattern.lower()) or fnmatch.fnmatchcase(_fold(base), _fold(pattern))
            for pattern in patterns
        ):
            return Instruction(base, str(named), str(resolved))
    if any(resolved == home or home in resolved.parents for home in homes):
        return None
    for candidate in (normalized, resolved):
        if _fold(candidate.parent.name) == ".hermes":
            return Instruction(str(candidate), str(named), str(resolved))
    return None
