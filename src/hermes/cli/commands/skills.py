"""`hermes skills`: the skills this profile has on disk, read from the skills catalog.

Hub operations (search, install, update, publish) talk to registries and are not here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.store import Config
    from hermes.tools.skills.catalog import SkillEntry
    from hermes.tools.skills.settings import SkillSettings

# Slash commands a skill's /<name> may not take: the built-in commands, their aliases and retired names.
RESERVED_COMMANDS = frozenset((
    "agents", "approvals", "approve", "autoprune", "backup", "bg", "billing", "blueprint", "bp", "branch", "browser",
    "btw", "bundles", "busy", "clear", "compact", "compose", "compress", "config", "context", "copy", "cron", "ctx",
    "curator", "debug", "deny", "diff", "discard", "exit", "fast", "footer", "fork", "goal", "handoff", "help",
    "history", "image", "init", "insights", "journey", "kanban", "learn", "learning", "login", "loop", "mcp",
    "memory", "memory-graph", "moa", "model", "mute", "new", "palette", "paste", "pause", "personality", "pet",
    "plan", "platforms", "plugins", "profile", "prompt", "q", "queue", "quit", "reasoning", "redraw", "refine",
    "reload", "reset", "restart", "resume", "retry", "review", "rewind", "rollback", "s", "save", "sb", "sethome",
    "skills", "skin", "start", "status", "statusbar", "steer", "stop", "suggest", "suggestions", "tasks",
    "timestamps", "title", "tools", "toolsets", "topic", "ts", "undo", "update", "usage", "v", "verbose", "version",
    "voice", "wake", "whoami", "worktree", "yolo", "battery", "codex-runtime", "commands", "egress", "export",
    "focus", "gateway", "generate-pet", "hatch", "hb", "heartbeat", "import", "indicator", "platform", "proactive",
    "reload-mcp", "reload-skills", "session", "sessions", "set-home", "snap", "snapshot", "subgoal", "subscription",
    "switch", "topup", "upgrade",
))
_HUB_FILES = (("lock.json", '{"version": 1, "installed": {}}\n'), ("audit.log", ""), ("taps.json", '{"taps": []}\n'))


def list_skills(ctx: Context) -> int:
    from hermes.cli.commands._skills_table import console_width, table, wrap
    from hermes.tools.skills.catalog import TIER_CREATE_DIR, TIER_EXTERNAL
    from hermes.tools.skills.sync import read_manifest_file

    source_filter = getattr(ctx.args, "source", "all") or "all"
    enabled_only = bool(getattr(ctx.args, "enabled_only", False))
    settings = _settings(ctx)
    hub = _hub_installed(settings.local)
    builtin = set(read_manifest_file(settings.local / ".bundled_manifest"))
    platform = ctx.environ.get("HERMES_PLATFORM") or ctx.environ.get("HERMES_SESSION_PLATFORM") or None
    disabled = settings.disabled_for(platform)
    labels = {TIER_CREATE_DIR: "create_dir", TIER_EXTERNAL: "external"}
    rows: list[list[str]] = []
    counts = {"hub": 0, "builtin": 0, "local": 0}
    enabled = off = 0
    for entry in sorted(_listed(settings), key=lambda e: (_category(e, settings) or "", e.load_name or "")):
        name = entry.load_name or ""
        if name in hub:
            kind, shown = "hub", str(hub[name].get("source", "hub"))
            trust = str(hub[name].get("trust_level", "community"))
        else:
            kind = trust = "builtin" if name in builtin else "local"
            shown = labels.get(entry.root.tier, kind)
        is_enabled = name not in disabled
        if source_filter not in ("all", kind) or (enabled_only and not is_enabled):
            continue
        counts[kind] += 1
        enabled += is_enabled
        off += not is_enabled
        status = "enabled" if is_enabled else "disabled"
        if (slug := slash_slug(name)) and slug in RESERVED_COMMANDS:
            status += f"\nslash command /{slug} unavailable — name taken by built-in; use /skill {name}"
        trust = "official" if shown == "official" else trust
        rows.append([name, _category(entry, settings) or "", shown, trust, status])
    width = console_width(ctx.environ)
    title = "Installed Skills" + (" (enabled only)" if enabled_only else "")
    for line in table(title, ("Name", "Category", "Source", "Trust", "Status"), rows, width):
        print(line)
    tail = f"{enabled} enabled shown" if enabled_only else f"{enabled} enabled, {off} disabled"
    footer = f"{counts['hub']} hub-installed, {counts['builtin']} builtin, {counts['local']} local — {tail}\n"
    for line in wrap(footer, width):
        print(line)
    return 0


def slash_slug(name: str) -> str:
    """The /command a skill name would register as (`Foo Bar` -> `foo-bar`)."""
    slug = re.sub(r"[^\w-]", "", name.lower().replace(" ", "-").replace("_", "-"))
    return re.sub(r"-{2,}", "-", slug).strip("-")


def _settings(ctx: Context) -> SkillSettings:
    from hermes.tools.skills.settings import SkillSettings

    config = _config(ctx)
    settings = SkillSettings.parse(ctx.home, config, ctx.environ)
    _refuse_project_skills(settings, config)
    _ensure_hub_dirs(settings.local)
    return settings


def _config(ctx: Context) -> Config:
    from hermes.core.config.store import Config, ConfigStore, Unreadable

    try:
        return ConfigStore(ctx.home.path).load(lookup=ctx.environ.get)
    except Unreadable:
        raise NotBuilt("hermes skills with an unreadable config.yaml") from None
    except OSError:
        return Config({})


def _listed(settings: SkillSettings) -> list[SkillEntry]:
    """What skill_view loads, minus what this host cannot offer: shadowed copies left out."""
    import logging

    from hermes.tools.skills.catalog import load_catalog

    # The catalog's warnings (a shadowed copy) belong in the log, never on a listing's stderr.
    logging.getLogger("hermes").addHandler(logging.NullHandler())

    return [e for e in load_catalog(settings).loadable() if e.offerable(settings)]


def _category(entry: SkillEntry, settings: SkillSettings) -> str | None:
    """The top directory above the skill, under the profile's skills dir or an external dir."""
    from hermes.tools.skills.catalog import TIER_CREATE_DIR

    return None if entry.root.tier == TIER_CREATE_DIR else entry.list_category


def _hub_installed(local: Path) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads((local / ".hub" / "lock.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    installed = data.get("installed") if isinstance(data, dict) else None
    return {str(k): v for k, v in installed.items() if isinstance(v, dict)} if isinstance(installed, dict) else {}


def _ensure_hub_dirs(local: Path) -> None:
    """The hub's state files exist from the first skills command on, as the home layout has them."""
    hub = local / ".hub"
    for path in (hub, hub / "quarantine", hub / "index-cache"):
        path.mkdir(parents=True, exist_ok=True)
    for name, initial in _HUB_FILES:
        if not (hub / name).exists():
            (hub / name).write_text(initial, encoding="utf-8")


def _refuse_project_skills(settings: SkillSettings, config: Config) -> None:
    """A trusted project's own skills (./.hermes/skills, ./.agents/skills) are not in this catalog yet."""
    import os

    skills = config.get("skills")
    trusted = skills.get("trusted_project_dirs") if isinstance(skills, dict) else None
    if not trusted or (isinstance(skills, dict) and skills.get("project_discovery") is False):
        return
    here = Path(os.getcwd())
    root = next((p for p in (here, *here.parents) if (p / ".git").exists()), None)
    if root is None:
        return
    names = [trusted] if isinstance(trusted, str) else trusted if isinstance(trusted, list) else []
    if any(isinstance(n, str) and Path(os.path.expanduser(n)).resolve() == root.resolve() for n in names) and any(
            (root / sub).is_dir() for sub in (".hermes/skills", ".agents/skills")):
        raise NotBuilt("hermes skills with a trusted project's skills")
