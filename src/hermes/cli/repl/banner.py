"""The startup banner: main's panel (logo, caduceus hero, model, cwd, session, tools and skills,
counts) as text, in both `display.cli_layout` values. Being rewritten; renders nothing yet."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Any

    from hermes.cli.repl.skins import Skin
    from hermes.core.home import Home


@dataclass(frozen=True, slots=True)
class Facts:
    """What the banner shows, gathered without opening the session (the prompt comes first)."""

    model: str
    cwd: Path
    session_id: str


def gather(home: Home, config: Mapping[str, Any], *, model: str, cwd: Path, session_id: str) -> Facts:
    return Facts(model=model, cwd=cwd, session_id=session_id)


def render(facts: Facts, *, width: int, color: bool, skin: Skin, classic: bool) -> str:
    return ""
