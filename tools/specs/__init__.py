"""Every built-in tool, as data.

One module per tool family. ``<family>.json`` holds the schemas exactly as the model sees them
(key order is the wire order); ``<family>.py`` declares each tool's toolset, handler and the light
functions its availability and per-session render use, and imports nothing heavy at module level.
``builtin_specs()`` reads the schemas when the registry is first asked for a tool.

    file            read_file, write_file, patch, search_files
    terminal        terminal, process_manage
    code_execution  execute_code
    browser         browser_cdp, browser_dialog, browser_exec, browser_vault
    vision          vision_analyze, video_analyze
    computer_use    computer_use
    web             web_search, web_extract
    skills          skills_list, skill_view, skill_manage
    media           image_generate, video_generate, text_to_speech
    agent           clarify, cronjob_manage, delegate_task, memory, session_search, todo_list
    connections     manage_connections, manage_catalog
    kanban          the kanban_* worker and orchestrator tools
    discord         discord, discord_admin
    desktop         the desktop app's GUI tools
"""

from __future__ import annotations

import functools
import importlib
import json
from pathlib import Path

from tools.spec import ToolSpec

SPEC_MODULES: tuple[str, ...] = tuple(
    f"tools.specs.{family}" for family in (
        "file", "terminal", "code_execution", "browser", "vision", "computer_use", "web", "skills", "media",
        "agent", "connections", "kanban", "discord", "desktop"))

_HERE = Path(__file__).parent


@functools.cache
def family_schemas(family: str) -> dict:
    """``<family>.json``: tool name -> schema, plus the schema fragments its renders compose."""
    return json.loads((_HERE / f"{family}.json").read_text(encoding="utf-8"))


def builtin_specs() -> list[ToolSpec]:
    out: list[ToolSpec] = []
    for module_name in SPEC_MODULES:
        out.extend(importlib.import_module(module_name).specs(family_schemas(module_name.rpartition(".")[2])))
    return out
