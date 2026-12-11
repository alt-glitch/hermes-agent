"""`hermes skills`: the skills this profile has on disk, read from the skills catalog.

Hub operations (search, install, update, publish) talk to registries and are not here.
"""

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.skills import SkillsDiff, SkillsList, SkillsListModified
    from hermes.core.config.store import Config
    from hermes.tools.knowledge.skills import SkillEntry, SkillSettings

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


def list_skills(ctx: Context[SkillsList]) -> int:
    from hermes.cli.box_table import console_width, table, wrap
    from hermes.tools.knowledge.skills import TIER_CREATE_DIR, TIER_EXTERNAL, read_manifest_file

    source_filter = ctx.args.source or "all"
    enabled_only = ctx.args.enabled_only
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


def _settings(ctx: Context[object]) -> SkillSettings:
    from hermes.tools.knowledge.skills import SkillSettings

    config = _config(ctx)
    settings = SkillSettings.parse(ctx.home, config, ctx.environ)
    _refuse_project_skills(settings, config)
    _ensure_hub_dirs(settings.local)
    return settings


def _config(ctx: Context[object]) -> Config:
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

    from hermes.tools.knowledge.skills import load_catalog

    # The catalog's warnings (a shadowed copy) belong in the log, never on a listing's stderr.
    logging.getLogger("hermes").addHandler(logging.NullHandler())

    return [e for e in load_catalog(settings).loadable() if e.offerable(settings)]


def _category(entry: SkillEntry, settings: SkillSettings) -> str | None:
    """The top directory above the skill, under the profile's skills dir or an external dir."""
    from hermes.tools.knowledge.skills import TIER_CREATE_DIR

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


def usage(ctx: Context[object]) -> int:
    """Bare `hermes skills`. The action list is left out, as main prints it: its brackets read as markup."""
    _say(ctx, "Usage: hermes skills \n")
    _say(ctx, "Run 'hermes skills <command> --help' for details.\n")
    return 0


def list_modified(ctx: Context[SkillsListModified]) -> int:
    from hermes.tools.knowledge.skills import bundled_skills_dir, modified_bundled

    modified = modified_bundled(ctx.home.path / "skills", bundled_skills_dir(ctx.environ))
    if ctx.args.json:
        _say(ctx, json.dumps([name for name, _, _ in modified]))
        return 0
    if not modified:
        _say(ctx, "No user-modified bundled skills — everything tracks upstream.\n")
        return 0
    _say(ctx, f"\n{len(modified)} user-modified bundled skill(s) (kept as-is by `hermes update`):")
    for name, _, _ in modified:
        _say(ctx, f"  ~ {name}")
    _say(ctx, "")
    _say(ctx, "See changes:   hermes skills diff <name>")
    _say(ctx, "Resume updates: hermes skills reset <name>          (keep your copy, re-baseline)")
    _say(ctx, "Revert to stock: hermes skills reset <name> --restore\n")
    return 0


def diff(ctx: Context[SkillsDiff]) -> int:
    from hermes.tools.knowledge.skills import bundled_by_name, bundled_skills_dir

    name = ctx.args.name
    bundled = bundled_skills_dir(ctx.environ)
    stock = bundled_by_name(bundled).get(name)
    if stock is None:
        print(f"Error: '{name}' is not a tracked bundled skill (no stock version to diff against). "
              "Hub-installed skills use `hermes skills inspect`.\n")
        return 0
    mine = ctx.home.path / "skills" / stock.relative_to(bundled)
    if not mine.exists():
        print(f"Error: No local copy of '{name}' found at {mine}.\n")
        return 0
    changes = _package_diff(mine, stock)
    if not changes:
        _say(ctx, f"'{name}' matches the stock version.\n")
        return 0
    _say(ctx, f"\n'{name}' differs from the stock version in {len(changes)} file(s).\n")
    for line in (line for change in changes for line in change):
        _say(ctx, line)
    _say(ctx, "")
    _say(ctx, f"Revert with: hermes skills reset {name} --restore\n")
    return 0


def _package_diff(mine: Path, stock: Path) -> list[list[str]]:
    """The lines of each differing file of two skill packages: a unified diff per changed text file,
    one line per file only one side has or per differing binary file."""
    import difflib

    from hermes.tools.knowledge.skills import package_files

    ours, theirs = set(package_files(mine)), set(package_files(stock))
    lines: list[list[str]] = []
    for rel in sorted(ours | theirs):
        if rel not in theirs:
            lines.append([f"+ only in your copy: {rel}"])
            continue
        if rel not in ours:
            lines.append([f"- only in stock: {rel}"])
            continue
        (mine_bytes, mine_text), (stock_bytes, stock_text) = _readable(mine / rel), _readable(stock / rel)
        if mine_text is None or stock_text is None:
            if mine_bytes != stock_bytes:
                lines.append([f"~ {rel}: binary file differs"])
        elif mine_text != stock_text:
            hunks = difflib.unified_diff(stock_text.splitlines(keepends=True), mine_text.splitlines(keepends=True),
                                         fromfile=f"stock/{rel}", tofile=f"yours/{rel}")
            lines.append("".join(hunks).splitlines())
    return lines


def _readable(path: Path) -> tuple[bytes | None, str | None]:
    try:
        data = path.read_bytes()
    except OSError:
        return None, None
    try:
        return data, None if b"\x00" in data else data.decode("utf-8")
    except UnicodeDecodeError:
        return data, None


def tap_list(ctx: Context[object]) -> int:
    from hermes.cli.box_table import console_width, table

    try:
        data = json.loads((ctx.home.path / "skills" / ".hub" / "taps.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    taps = data.get("taps", []) if isinstance(data, dict) else []
    if not taps:
        _say(ctx, "No custom taps configured. Using default sources only.\n")
        return 0
    rows = [[str(t.get("repo") or t.get("name") or t.get("path", "unknown")), str(t.get("path", "skills/"))]
            for t in taps if isinstance(t, dict)]
    for line in table("Configured Taps", ("Repo", "Path"), rows, console_width(ctx.environ)):
        print(line)
    print()
    return 0


def _say(ctx: Context[object], text: str) -> None:
    """One message, wrapped at the console width as main's console wraps it."""
    from hermes.cli.box_table import console_width, wrap

    for line in wrap(text, console_width(ctx.environ)):
        print(line)

__all__ = ["RESERVED_COMMANDS", "check", "diff", "list_modified", "list_skills", "slash_slug", "tap_list", "usage"]
