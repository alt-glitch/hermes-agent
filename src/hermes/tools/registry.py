"""The built-in tool table and the toolset table, as data.

`load()` reads every family's spec rows and schema text (`specs/<family>.py`, `specs/<family>.json`);
no handler module is imported. `select(ctx)` answers which tool names a session's toolsets grant,
before availability: the platform default (or `platform_toolsets.<platform>`), the session's own
toolsets, then every disabled toolset subtracted last.

The toolset table is only as wide as the stock CLI surface needs; the rest comes with the leads
that serve them (messaging bundles, postures, kanban, desktop GUI surfaces).
"""
from __future__ import annotations

import importlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from hermes.tools.specs import FAMILIES, family_schemas
from hermes.tools.types import SurfaceContext, ToolSpec

TOOLSETS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "web": ("web_search", "web_extract"),
    "search": ("web_search",),
    "vision": ("vision_analyze",),
    "image_gen": ("image_generate",),
    "computer_use": ("computer_use",),
    "terminal": ("terminal", "process_manage"),
    "skills": ("skills_list", "skill_view", "skill_manage"),
    "browser": ("browser_cdp", "browser_dialog", "browser_exec", "browser_vault"),
    "browser-use": ("browser_exec",),
    "browser-cdp": ("browser_cdp", "browser_dialog"),
    "cronjob": ("cronjob_manage",),
    "file": ("patch", "read_file", "search_files", "write_file"),
    "tts": ("text_to_speech",),
    "todo": ("todo_list",),
    "memory": ("memory",),
    "session_search": ("session_search",),
    "connections": ("manage_connections",),
    "clarify": ("clarify",),
    "code_execution": ("execute_code",),
    "delegation": ("delegate_task",),
})

# Each platform's default toolsets (`contracts/fixtures/` holds what `main` resolves them to): the
# platform's configurable toolsets minus the default-off ones (kanban, video, ...).
# The chat surfaces all resolve to the CLI's list (an adapter's own `hermes-<platform>` toolset holds
# only that adapter's tools, none of which this build has); the desktop and TUI client-surface
# toolsets (`project`, `catalog`, `desktop_ui`) have no tools in this build either.
_CHAT = ("browser", "clarify", "code_execution", "computer_use", "connections", "cronjob", "delegation",
         "file", "image_gen", "memory", "session_search", "skills", "terminal", "todo", "tts", "vision", "web")
PLATFORM_TOOLSETS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    **{name: _CHAT for name in (
        "cli", "cron", "tui", "desktop", "a2a", "bluebubbles", "buzz", "discord", "email", "google_chat", "irc",
        "line", "matrix", "mattermost", "ntfy", "photon", "raft", "signal", "simplex", "slack", "sms", "teams",
        "telegram", "whatsapp", "whatsapp_cloud")},
    "api_server": ("browser", "code_execution", "connections", "cronjob", "delegation", "file", "image_gen",
                   "memory", "session_search", "skills", "terminal", "todo", "vision", "web"),
    "acp": ("browser", "code_execution", "connections", "delegation", "file", "memory", "session_search", "skills",
            "terminal", "todo", "vision", "web"),
    "webhook": ("clarify", "vision", "web"),
})

# Surfaces that run with another platform's toolset choice: the terminal UI and the desktop app use
# the CLI's (`platform_toolsets.cli`, as `main`'s `tui_gateway` reads it), while the prompt and the
# session-platform gates still see their own platform.
TOOLSET_PLATFORM: Mapping[str, str] = MappingProxyType({"tui": "cli", "desktop": "cli"})

# Toolsets that exist only for some session platforms; every other platform loses them.
SESSION_PLATFORM_TOOLSETS: Mapping[str, frozenset[str]] = MappingProxyType({
    "onboarding": frozenset({"desktop"}), "catalog": frozenset({"desktop"})})
CLIENT_SURFACE_TOOLSETS = frozenset({"project", "desktop_ui", "catalog"})
# A one-shot session has nobody to answer or steer it.
ONESHOT_DISABLED_TOOLSETS = ("clarify",)

# The shared core list: these never defer unless `tools.tool_search.defer` names them.
CORE_TOOLS = frozenset((
    "web_search", "web_extract", "terminal", "process_manage", "read_file", "write_file", "patch", "search_files",
    "vision_analyze", "image_generate", "skills_list", "skill_view", "skill_manage", "browser_exec", "browser_cdp",
    "browser_dialog", "browser_vault", "text_to_speech", "todo_list", "memory", "session_search", "clarify",
    "execute_code", "delegate_task", "cronjob_manage", "kanban_show", "kanban_list", "kanban_complete",
    "kanban_block", "kanban_request_review", "kanban_request_changes", "kanban_heartbeat", "kanban_comment",
    "kanban_create", "kanban_link", "kanban_schedule", "kanban_unblock", "kanban_attach", "kanban_attach_url",
    "kanban_attachments", "computer_use", "manage_connections"))

# Built-in tools this build has no row for yet; an unknown-tool answer still says a call to
# one "does not exist in this session" rather than "does not exist".
OTHER_BUILTIN_NAMES = frozenset((
    "annotate_preview", "close_terminal", "desktop_preview", "desktop_project", "discord", "discord_admin",
    "drive_preview", "focus_pane", "gui_tour", "kanban_attach", "kanban_attach_url", "kanban_attachments",
    "kanban_block", "kanban_comment", "kanban_complete", "kanban_create", "kanban_heartbeat", "kanban_link",
    "kanban_list", "kanban_request_changes", "kanban_request_review", "kanban_schedule", "kanban_show",
    "kanban_unblock", "manage_catalog", "react_to_message", "read_terminal", "read_window_below", "set_theme",
    "setup_beat", "show_tip", "video_analyze", "video_generate"))

LEGACY_ALIASES: Mapping[str, str] = MappingProxyType({
    "todo": "todo_list", "cronjob": "cronjob_manage", "process": "process_manage"})


@dataclass(frozen=True, slots=True)
class ArgRules:
    """Argument names outside the schema's promise. `compat`: a call shape the schema does not describe
    that the handler owns (its presence suspends the missing-argument check). `self_checked`: required
    names the handler refuses itself, with a better message."""

    compat: frozenset[str] = frozenset()
    self_checked: frozenset[str] = frozenset()


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


ARG_RULES: Mapping[str, ArgRules] = MappingProxyType({
    "write_file": ArgRules(_words("cross_profile"), _words("content path")),
    "patch": ArgRules(_words("cross_profile mode patch")),
    "search_files": ArgRules(self_checked=_words("pattern")),
    "terminal": ArgRules(_words("code notify_on_complete watch_patterns")),
    "execute_code": ArgRules(_words("command"), _words("code")),
    "browser_exec": ArgRules(_words("local")),
    "vision_analyze": ArgRules(self_checked=_words("question")),
    "skill_manage": ArgRules(_words(
        "absorbed_into action category content file_content file_path name new_string old_string replace_all")),
    "cronjob_manage": ArgRules(_words(
        "attach_to_session catch_up context_from continuity deliver enabled_toolsets failure_deliver grace_minutes "
        "include_disabled job_id monitor_script monitor_url name no_agent paused_reason pinned prompt reason repeat "
        "schedule script skill skills timezone workdir wrap_response")),
    "delegate_task": ArgRules(_words("context goal images max_iterations output_schema role")),
    "memory": ArgRules(_words("action content new_text old_text"), _words("operations target")),
    "clarify": ArgRules(self_checked=_words("questions")),
    "image_generate": ArgRules(_words(
        "complexity creativity image_url intensity movement reference_image_urls resolution thinking upscale")),
    "text_to_speech": ArgRules(_words("find_voices voice_id")),
})


def load() -> Mapping[str, ToolSpec]:
    """Every built-in spec by name, in family order."""
    table: dict[str, ToolSpec] = {}
    for family in FAMILIES:
        module = importlib.import_module(f"hermes.tools.specs.{family}")
        for spec in module.specs(family_schemas(family)):
            table[spec.name] = spec
    return MappingProxyType(table)


def resolve_toolset(name: str, platform: str) -> tuple[str, ...]:
    """The tools *name* grants; a `hermes-<platform>` composite grants its platform's default toolsets."""
    if name in TOOLSETS:
        return TOOLSETS[name]
    if name.startswith("hermes-") and name[len("hermes-"):] in PLATFORM_TOOLSETS:
        return tuple(t for ts in PLATFORM_TOOLSETS[name[len("hermes-"):]] for t in TOOLSETS[ts])
    return ()


def _string_list(value: Any) -> list[str]:
    """A config list, also when it arrives as a JSON-array string from `hermes config set`."""
    if isinstance(value, str):
        try:
            value = json.loads(value.replace("'", '"'))
        except ValueError:
            value = value.split(",")
    return [str(v).strip() for v in value if str(v).strip()] if isinstance(value, list) else []


def platform_toolsets(ctx: SurfaceContext) -> tuple[str, ...]:
    """The toolsets the platform enables: a saved `platform_toolsets.<platform>` list (toolset names and
    `hermes-*` composites; MCP server names are not served by this build), else the platform default."""
    platform = TOOLSET_PLATFORM.get(ctx.platform, ctx.platform)
    saved = (ctx.config.get("platform_toolsets") or {}).get(platform)
    if isinstance(saved, list):
        return tuple(str(name) for name in saved)
    if platform not in PLATFORM_TOOLSETS:
        raise ValueError(f"no default toolsets for platform {ctx.platform!r} in this build")
    return PLATFORM_TOOLSETS[platform]


def disabled_toolsets(ctx: SurfaceContext) -> tuple[str, ...]:
    """Subtracted last, so a composite cannot re-enable them: the session's own list, the global
    `agent.disabled_toolsets`, toolsets gated to other platforms, and what a one-shot cannot use."""
    agent = ctx.config.get("agent") or {}
    names = [*ctx.disabled_toolsets, *_string_list(agent.get("disabled_toolsets") if isinstance(agent, dict) else None)]
    names += [ts for ts, platforms in SESSION_PLATFORM_TOOLSETS.items() if ctx.platform not in platforms]
    names += ONESHOT_DISABLED_TOOLSETS if ctx.oneshot else ()
    return tuple(dict.fromkeys(names))


def select(ctx: SurfaceContext) -> frozenset[str]:
    enabled = ctx.enabled_toolsets if ctx.enabled_toolsets is not None else platform_toolsets(ctx)
    if any(name in ("all", "*") for name in enabled):
        enabled = tuple(TOOLSETS)
    tools = {tool for name in enabled for tool in resolve_toolset(name, ctx.platform)}
    for name in disabled_toolsets(ctx):
        if not name.startswith("hermes-"):  # a bundle re-lists core tools it does not own
            tools.difference_update(resolve_toolset(name, ctx.platform))
    return frozenset(tools)


def select_plugins(ctx: SurfaceContext, specs: Iterable[ToolSpec]) -> frozenset[str]:
    """Enabled plugins' tools whose toolset is on. A plugin's toolset is on everywhere unless the user turned
    it off (`main`'s rule for plugin toolsets); an explicit pick (`-t`, a subagent's list) that does not name
    it leaves it off (`main`'s #147832). A plugin tool never turns a core toolset on (TS09)."""
    disabled = set(disabled_toolsets(ctx))
    picked = None if ctx.enabled_toolsets is None else set(ctx.enabled_toolsets)
    every = picked is not None and bool(picked & {"all", "*"})
    return frozenset(spec.name for spec in specs if spec.toolset not in disabled
                     and (picked is None or every or spec.toolset in picked))
