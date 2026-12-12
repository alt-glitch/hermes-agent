"""Built-in tool specs: one module per family, schema text in `<family>.json` (in the wire key order
the model has always been sent), render text in `fragments.json`.

Each family module exposes `specs(schemas) -> tuple[ToolSpec, ...]` and the light `available(ctx)`
and `render(schema, rctx)` functions its rows name. They read only `SurfaceContext`; `availability` holds
the predicates several families share; `families` the family list, `RenderContext`
and the data-file readers. Nothing here imports a handler module.

    file            read_file, write_file, patch, search_files
    terminal        terminal, process_manage
    code_execution  execute_code
    browser         browser_cdp, browser_dialog, browser_exec, browser_vault
    vision          vision_analyze, video_analyze
    computer_use    computer_use
    web             web_search, web_extract, x_search
    skills          skills_list, skill_view, skill_manage
    media           image_generate, text_to_speech, video_generate, xai_video_edit, xai_video_extend
    a2a             a2a_discover, a2a_call, a2a_list, a2a_history, a2a_orchestrate
    agent           clarify, cronjob_manage, delegate_task, memory, session_search, todo_list
    connections     manage_connections
    kanban          worker and orchestrator tools
    desktop         the desktop app's tools (desktop_ui, project, catalog, onboarding toolsets)
    discord         discord, discord_admin (`discord_access`: the bot's intents and the action allowlist)
"""
from hermes.tools.specs.families import FAMILIES, RenderContext, family_schemas, fragments

__all__ = ["FAMILIES", "RenderContext", "family_schemas", "fragments"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "a2a",
    "agent",
    "browser",
    "code_execution",
    "computer_use",
    "connections",
    "desktop",
    "discord",
    "discord_access",
    "file",
    "kanban",
    "media",
    "skills",
    "terminal",
    "video_capabilities",
    "video_models",
    "vision",
    "web",
]
