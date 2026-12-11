"""What every family module shares: the family list, the per-session render context and the
JSON data files beside this module."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.tools.types import SurfaceContext

FAMILIES: tuple[str, ...] = (
    "file", "terminal", "code_execution", "browser", "vision", "computer_use", "web", "skills", "media",
    "agent", "connections", "desktop", "kanban")

_HERE = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class RenderContext:
    """What a per-session render may look at: the surface inputs and the names that passed availability
    (descriptions name sibling tools only when the session has them)."""

    surface: SurfaceContext
    available: frozenset[str]


def family_schemas(family: str) -> dict[str, Any]:
    return json.loads((_HERE / f"{family}.json").read_text(encoding="utf-8"))


def fragments() -> dict[str, Any]:
    return json.loads((_HERE / "fragments.json").read_text(encoding="utf-8"))
