"""Built-in tool specs: one module per family, schema text in `<family>.json` (wire key order,
copied from the old `tools/specs/`), render text in `fragments.json`.

Each family module exposes `specs(schemas) -> tuple[ToolSpec, ...]` and the light `available(ctx)`
and `render(schema, rctx)` functions its rows name. They read only `SurfaceContext`; `_host` holds
the predicates several families share. Nothing here imports a handler module.

    file            read_file, write_file, patch, search_files
    terminal        terminal, process_manage
    code_execution  execute_code
    browser         browser_cdp, browser_dialog, browser_exec, browser_vault
    vision          vision_analyze
    computer_use    computer_use
    web             web_search, web_extract
    skills          skills_list, skill_view, skill_manage
    media           image_generate, text_to_speech
    agent           clarify, cronjob_manage, delegate_task, memory, session_search, todo_list
    connections     manage_connections
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes_agent.tools.types import SurfaceContext

FAMILIES: tuple[str, ...] = (
    "file", "terminal", "code_execution", "browser", "vision", "computer_use", "web", "skills", "media",
    "agent", "connections")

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
