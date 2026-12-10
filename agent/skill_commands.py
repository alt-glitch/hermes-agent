"""Shared slash command helpers for skills (CLI and gateway both invoke /skill-name)."""

import json
import logging
import os
import re
import sys
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Mapping, Optional

from hermes_constants import display_hermes_home
from agent.prompt_cache_boundary import register_stable_prefix
from agent.skill_preprocessing import load_skills_config as _load_skills_config, preprocess_skill_content
from agent.skill_utils import AMBIGUOUS_SKILL_PREFIX, SkillManifest, get_disabled_skill_names, skill_offerable
from agent.skills_index import plugin_skill_disabled
from session_rules.turns import (
    _AUTO_LOAD_HEADER_RE,
    _AUTO_LOAD_PREFIX,
    _AUTO_LOAD_SUFFIX_RE,
    _BUNDLE_MARKER,
    _SINGLE_SKILL_INSTRUCTION,
    _SINGLE_SKILL_MARKER,
    _SKILL_INVOCATION_PREFIX,
    _SKILL_NAME_RE,
    _SUPPORTING_FILES_END,
)
# Published here before the storage interface (#149567) moved it; the catalog's OpenViking and Honcho pins import it here.
from session_rules.turns import extract_user_instruction_from_skill_message

logger = logging.getLogger(__name__)

# ``\w`` keeps Unicode letters (CJK, Cyrillic) so a ``name: 小说拆条`` skill registers ``/小说拆条``
# instead of slugging to "" and being dropped (#12351); Telegram's ``[a-z0-9_]`` menu limit is
# applied by hermes_cli/commands_platforms.py, not here.
_SKILL_INVALID_CHARS = re.compile(r"[^\w-]")
_SKILL_MULTI_HYPHEN = re.compile(r"-{2,}")


# SQL LIKE pattern for listing queries that recognize scaffolding before the row
# reaches Python (no LIKE wildcards in the prefix, so no ESCAPE clause needed).
SKILL_SCAFFOLD_SQL_LIKE = _SKILL_INVOCATION_PREFIX + "%"
# Gateway auto-load scaffold (see _AUTO_LOAD_PREFIX): recognized by listing queries so
# long auto-load rows get the same head+tail excerpt window and describe shaping.
AUTO_LOAD_SCAFFOLD_SQL_LIKE = _AUTO_LOAD_PREFIX + "%"

# Marks where a preview query joined the head and tail of a long scaffolded
# message; ``describe_skill_invocation`` cuts there rather than show the body.
SKILL_EXCERPT_JOINT = "\x1e"



def _skills_off() -> bool:
    """Skills read this host's profile skill files: off for a safe worker and in a hosted scope
    (where they are not the agent's), so nothing below discovers, reads or renders one."""
    from agent.safe_worker_policy import safe_worker_enabled
    from tools.context import host_feature_enabled
    return safe_worker_enabled() or not host_feature_enabled("skills")


def slugify_skill_name(name: str) -> str:
    """Normalize a skill/bundle name to a ``/command`` slug (``Foo Bar`` -> ``foo-bar``);
    strips chars (``+``, ``/``) that would make invalid Telegram command names."""
    cmd = _SKILL_INVALID_CHARS.sub("", name.lower().replace(" ", "-").replace("_", "-"))
    return _SKILL_MULTI_HYPHEN.sub("-", cmd).strip("-")


def append_user_instruction(parts: list, instruction: str) -> str:
    """Append the instruction line to ``parts``; return the stable prefix, which
    ends exactly at the instruction marker so (registered with
    ``agent.prompt_cache_boundary``) the cache planner can break on the scaffold.
    Single construction site guarantees the prefix is a byte-prefix of the message.

    Shared by every builder that ends a static skill scaffold with the caller-supplied volatile instruction
    (single-skill invocations, cron job prompts). Keeping construction in one place guarantees the
    registered prefix stays a byte-prefix of the built message — the invariant the request-time split
    depends on. See #81867.
    """
    stable_prefix = "\n".join(parts) + "\n" + _SINGLE_SKILL_INSTRUCTION
    parts.append(f"{_SINGLE_SKILL_INSTRUCTION}{instruction}")
    return stable_prefix


_BUNDLE_LOADED_RE = re.compile(r"^Skills loaded: (.+)$", re.MULTILINE)


def skills_loaded_by_scaffold(content: Any) -> list[str]:
    """Skill names a slash-skill, bundle/stacked or gateway auto-load turn carries inline; ``[]`` for any
    other text. Only a complete activation header counts, so typed text that merely starts like one
    (``[IMPORTANT: The "config" file is broken]``) is not mistaken for a skill load."""
    if not isinstance(content, str):
        return []
    if content.startswith(_AUTO_LOAD_PREFIX):
        return [m.group(1) for m in _AUTO_LOAD_HEADER_RE.finditer(content)] if _AUTO_LOAD_HEADER_RE.match(content) else []
    if not content.startswith(_SKILL_INVOCATION_PREFIX):
        return []
    header = content.split("\n", 1)[0]
    if _BUNDLE_MARKER in header:
        loaded = _BUNDLE_LOADED_RE.search(content)
        return [n.strip() for n in loaded.group(1).split(",") if n.strip()] if loaded else []
    match = _SKILL_NAME_RE.match(content)
    return [match.group(1)] if header.endswith(_SINGLE_SKILL_MARKER) and match and match.group(1) else []


def _resolve_skill_commands_platform() -> Optional[str]:
    """The messaging platform whose ``skills.platform_disabled`` list applies, or None (CLI, scripts)."""
    try:
        from gateway.session_context import get_session_env
        resolved_platform = os.getenv("HERMES_PLATFORM") or get_session_env("HERMES_SESSION_PLATFORM")
    except Exception:
        resolved_platform = os.getenv("HERMES_PLATFORM")
    return resolved_platform or None


def _resolve_skill_commands_home() -> str:
    """The profile home a command map belongs to (profiles carry their own skills and external_dirs)."""
    from hermes_constants import get_hermes_home
    return str(get_hermes_home())


def _resolve_skill_commands_project() -> Optional[str]:
    """The project root a command map's project skills come from (None outside a repo): one host serves
    sessions in different repos."""
    from agent.skill_utils import find_project_root
    root = find_project_root()
    return str(root) if root is not None else None


def _load_skill_payload(skill_identifier: str, task_id: str | None = None) -> tuple[dict[str, Any], Path | None, str] | None:
    """Load a skill by name/path and return (loaded_payload, skill_dir, display_name)."""
    if _skills_off():
        return None
    raw_identifier = (skill_identifier or "").strip()
    if not raw_identifier:
        return None
    try:
        from tools.skills_tool import skill_view
        from agent.skill_utils import normalize_skill_lookup_name
        normalized = normalize_skill_lookup_name(raw_identifier)
        loaded_skill = json.loads(skill_view(normalized, task_id=task_id, preprocess=False))
    except Exception:
        return None
    if not loaded_skill.get("success"):
        return None
    skill_dir = Path(loaded_skill["skill_dir"]) if loaded_skill.get("skill_dir") else None
    return loaded_skill, skill_dir, str(loaded_skill.get("name") or normalized)


def ambiguous_skill_label(identifier: str, payload: dict) -> Optional[str]:
    """``Ambiguous skill name X: use one of <paths>`` when a failed skill_view *payload* is a same-tier
    name collision, else None — so preload/cron say why instead of "Unknown"/"not found"."""
    load_names = payload.get("load_names") if isinstance(payload, dict) else None
    return f"{AMBIGUOUS_SKILL_PREFIX}{identifier}: use one of {', '.join(load_names)}" if load_names else None


def _missing_skill_label(identifier: str) -> str:
    """Display form of an identifier that failed to load (failure path only: re-asks skill_view)."""
    try:
        from tools.skills_tool import skill_view
        from agent.skill_utils import normalize_skill_lookup_name
        payload = json.loads(skill_view(normalize_skill_lookup_name(identifier), preprocess=False))
    except Exception:
        return identifier
    return ambiguous_skill_label(identifier, payload) or identifier


def format_missing_skills(missing: list[str]) -> str:
    """One error line for unresolved preload identifiers: ambiguous ones keep their own wording,
    the rest are reported as ``Unknown skill(s): ...``."""
    ambiguous = [m for m in missing if m.startswith(AMBIGUOUS_SKILL_PREFIX)]
    unknown = [m for m in missing if m not in ambiguous]
    return "; ".join(ambiguous + ([f"Unknown skill(s): {', '.join(unknown)}"] if unknown else []))


def _inject_skill_config(loaded_skill: dict[str, Any], parts: list[str]) -> None:
    """Append a ``[Skill config: ...]`` block with resolved ``metadata.hermes.config``
    values so the agent needn't read config.yaml. Any failure leaves the message without it."""
    try:
        from agent.skill_utils import SkillManifest, extract_skill_config_vars, resolve_skill_config_values
        manifest = SkillManifest.parse(str(loaded_skill.get("content") or ""))
        if not isinstance(manifest, SkillManifest):
            return
        resolved = resolve_skill_config_values(extract_skill_config_vars(manifest.frontmatter))
        if not resolved:
            return
        parts.append("")
        parts.append(f"[Skill config (from {display_hermes_home()}/config.yaml):")
        parts.extend(f"  {key} = {str(value) if value else '(not set)'}" for key, value in resolved.items())
        parts.append("]")
    except Exception:
        pass


_SKILL_DIR_NOTE = (
    "Resolve any relative paths in this skill (e.g. `scripts/foo.js`, "
    "`templates/config.yaml`) against that directory, then run them "
    "with the terminal tool using the absolute path."
)
_SETUP_SKIPPED_NOTE = (
    "Required environment setup was skipped. Continue loading the skill "
    "and explain any reduced functionality if it matters."
)


def _setup_note(loaded_skill: dict[str, Any]) -> Optional[str]:
    if loaded_skill.get("setup_skipped"):
        return _SETUP_SKIPPED_NOTE
    return loaded_skill.get("gateway_setup_hint") or (
        loaded_skill.get("setup_note") if loaded_skill.get("setup_needed") else None
    ) or None


def _supporting_files(loaded_skill: dict[str, Any], skill_dir: Path | None) -> list[str]:
    """Skill-relative support file paths: from ``linked_files`` or a disk walk."""
    linked = (loaded_skill.get("linked_files") or {}).values()
    supporting = [Path(entry).as_posix() for entries in linked if isinstance(entries, list) for entry in entries]
    if not supporting and skill_dir:
        for subdir in ("references", "templates", "scripts", "assets"):
            files = sorted((skill_dir / subdir).rglob("*"))
            # as_posix so listed paths match the footer's examples (scripts/foo.js)
            # on every OS — str(relative_to) emits backslashes on Windows.
            supporting += [f.relative_to(skill_dir).as_posix() for f in files if f.is_file() and not f.is_symlink()]
    return supporting


def _build_skill_message(
    loaded_skill: dict[str, Any],
    skill_dir: Path | None,
    activation_note: str,
    user_instruction: str = "",
    runtime_note: str = "",
    session_id: str | None = None,
) -> str:
    """Format a loaded skill into a user/system message payload."""
    from hermes_constants import get_skills_dir
    # Preprocess first so downstream blocks see the expanded content.
    content = preprocess_skill_content(
        str(loaded_skill.get("content") or ""), skill_dir, session_id, skills_cfg=_load_skills_config(),
    )
    parts = [activation_note, "", content.strip()]
    # Absolute skill dir lets the agent run bundled scripts without a skill_view() round-trip.
    if skill_dir:
        parts += ["", f"[Skill directory: {skill_dir}]", _SKILL_DIR_NOTE]
    _inject_skill_config(loaded_skill, parts)
    setup_note = _setup_note(loaded_skill)
    if setup_note:
        parts += ["", f"[Skill setup note: {setup_note}]"]
    supporting = _supporting_files(loaded_skill, skill_dir)
    if supporting and skill_dir:
        try:
            skill_view_target = str(skill_dir.relative_to(get_skills_dir()))
        except ValueError:
            skill_view_target = str(loaded_skill.get("name") or skill_dir.name)
        parts += ["", "[This skill has supporting files (paths relative to the skill directory above):]"]
        parts += [f"- {sf}" for sf in supporting]
        parts.append(
            f'\nLoad any of these with skill_view(name="{skill_view_target}", '
            f'file_path="<path>"), or run scripts directly by absolute path '
            f"(e.g. `node {skill_dir}{_SUPPORTING_FILES_END}"
        )
    stable_prefix = None
    if user_instruction:
        parts.append("")
        # Everything before the volatile instruction is a stable scaffold; the registered boundary lets
        # the cache planner break there (see append_user_instruction).
        stable_prefix = append_user_instruction(parts, user_instruction)
    if runtime_note:
        parts += ["", f"[Runtime note: {runtime_note}]"]
    message = "\n".join(parts)
    if stable_prefix is not None and message.startswith(stable_prefix) and len(message) > len(stable_prefix):
        register_stable_prefix(stable_prefix)
    return message


def _render_skill_block(
    loaded: tuple[dict[str, Any], Path | None, str], activation_note: str, task_id: str | None, **message_kwargs: str,
) -> str:
    """Bump Curator usage tracking (never fatal) and build the message block for one loaded skill."""
    loaded_skill, skill_dir, skill_name = loaded
    try:
        # The curator's stale timer keys off use.
        from tools.skill_usage import bump_use
        bump_use(skill_name, task_id=task_id)
    except Exception:
        pass
    return _build_skill_message(loaded_skill, skill_dir, activation_note, session_id=task_id, **message_kwargs)


def _scaffold_header(
    subject: str, loaded_names: list[str], *, lead_lines: list[str] | None = None,
    missing: list[str] | None = None, disabled: list[str] | None = None,
    extra_instruction: str = "", user_instruction: str = "",
) -> str:
    """Header for multi-skill messages (bundles and stacked invocations).
    ``subject`` must end in " skill bundle" so the bundle-format extractor applies."""
    lines = [
        f"[IMPORTANT: The user has invoked the {subject}, "
        f"loading {len(loaded_names)} skills together. Treat every skill below "
        "as active guidance for this turn.]",
        "",
        *(lead_lines or []),
        f"Skills loaded: {', '.join(loaded_names)}",
    ]
    if missing:
        lines.append(f"Skills missing (skipped): {', '.join(missing)}")
    if disabled:
        lines.append(f"Skills disabled for this platform (skipped): {', '.join(disabled)}")
    if extra_instruction:
        lines += ["", f"Bundle instruction: {extra_instruction}"]
    if user_instruction:
        lines += ["", f"User instruction: {user_instruction}"]
    return "\n".join(lines)


def skill_command_collision_note(name: str) -> Optional[str]:
    """User-facing note when *name*'s slash slug is a core command (name or alias), else None.

    The single source of the collision predicate: the slash-command map uses it to skip
    auto-registration (the shadowing guard from 370ebf2d3 — the skill map is consulted before
    built-in handlers), and the ``/skills`` listing plus the command palette render the note so
    the skipped skill is explained where the user looks, not only in the log.
    """
    from hermes_cli.commands import resolve_command, retired_command
    cmd_name = slugify_skill_name(name)
    # A retired name stays reserved: it answers its rename notice on every surface.
    if not cmd_name or (resolve_command(cmd_name) is None and retired_command(cmd_name) is None):
        return None
    return f"slash command /{cmd_name} unavailable — name taken by built-in; use /skill {name}"


def _command_map(catalog, disabled: frozenset[str]) -> dict[str, dict[str, Any]]:
    """``{"/slug": {name, description, skill_md_path, skill_dir}}`` for the skills a bare slash command can
    name: the catalog's unique, offerable, enabled skills (a same-tier duplicate loads only by its exact
    path via ``/skill a/one``). The offer gates (environment, required apps) are evaluated on every call
    and key the memo, so an app that becomes available shows its skill; collisions log once per change."""
    offered = tuple(entry for entry in catalog.entries
                    if entry.status == "unique" and entry.name not in disabled and entry.record.offerable())
    key = ("commands", tuple(map(id, offered)))
    if key in catalog.views:
        return catalog.views[key]
    commands: dict[str, dict[str, Any]] = {}
    for entry in offered:
        name = entry.name
        cmd_name = slugify_skill_name(name)
        if not cmd_name:
            continue
        # A collision with a core command (name or alias) skips auto-registration; the skill stays
        # loadable via /skill <name>. The same predicate feeds the /skills + palette notes.
        if skill_command_collision_note(name) is not None:
            logger.warning("Skill %r generates slash command '/%s' which collides with a core Hermes command; "
                           "skipping auto-registration. Use '/skill %s' instead.", name, cmd_name, name)
            continue
        # "git_helper" and "git-helper" slug the same: the first in precedence order keeps it.
        cmd_key = f"/{cmd_name}"
        if cmd_key in commands:
            logger.warning("Skill %r maps to slash command %s already claimed by %r; keeping the first and skipping this one.",
                           name, cmd_key, commands[cmd_key]["name"])
            continue
        commands[cmd_key] = {"name": name, "description": entry.record.description or entry.record.summary[:80]
                             or f"Invoke the {name} skill", "skill_md_path": str(entry.path), "skill_dir": str(entry.skill_dir)}
    catalog.views[key] = commands
    return commands


# Scopes whose command map a client has seen: (platform, home, project) -> (signature, map). The change
# watcher signs these scopes; /reload skills diffs against the map. Most recently used last.
_published: OrderedDict[tuple, tuple[Optional[tuple], dict]] = OrderedDict()
_last_interactive: OrderedDict[tuple, dict] = OrderedDict()
_publish_lock = threading.Lock()
# The most scopes the change watcher signs per pass, and the most scopes remembered.
_MAX_WATCHED_SCOPES = 32
_MAX_SCOPES = 2 * _MAX_WATCHED_SCOPES
_reload_generation = 0


def _remember(table: OrderedDict, key: tuple, value: Any) -> None:
    """Caller holds ``_publish_lock``."""
    table[key] = value
    table.move_to_end(key)
    while len(table) > _MAX_SCOPES:
        table.popitem(last=False)


def _scope_key() -> tuple:
    return (_resolve_skill_commands_platform(), _resolve_skill_commands_home(), _resolve_skill_commands_project())


def _skill_dirs_signature() -> Optional[tuple]:
    """The current scope's change signature: the catalog key (roots and every SKILL.md's stat stamp), the
    disabled set and the host OS. None when a root cannot be walked."""
    from agent.skill_catalog import catalog_key
    try:
        return (catalog_key(), frozenset(get_disabled_skill_names()), sys.platform)
    except OSError:
        logger.debug("Skill dir signature failed", exc_info=True)
        return None


def get_skill_commands() -> dict[str, dict[str, Any]]:
    """The slash-command map of the current scope (messaging platform, profile home, session project):
    each sees its own ``platform_disabled`` / ``external_dirs`` / project skills, and a skill installed
    from another terminal shows on the next call."""
    if _skills_off():
        return {}
    from agent.skill_catalog import current_catalog
    catalog = current_catalog()
    disabled = frozenset(get_disabled_skill_names())
    commands = _command_map(catalog, disabled)
    key = _scope_key()
    with _publish_lock:
        _remember(_published, key, ((catalog.key, disabled, sys.platform), commands))
        if key in _last_interactive:  # a scope in use keeps its /reload-skills baseline
            _last_interactive.move_to_end(key)
    return commands


def published_skill_signature(key: tuple) -> Any:
    """Signature the map for scope *key* was last served at (None when never served; no disk I/O)."""
    with _publish_lock:
        published = _published.get(key)
    return published[0] if published else None


def _recent_watched_scopes() -> list[tuple[str, Optional[str]]]:
    """Up to ``_MAX_WATCHED_SCOPES`` unique ``(home, project)`` scopes, most recently served first,
    returned sorted for a deterministic signature."""
    with _publish_lock:
        ordered = list(reversed(_published))
    chosen = list(dict.fromkeys((home, project) for _platform, home, project in ordered if home))
    return sorted(chosen[:_MAX_WATCHED_SCOPES], key=lambda item: (item[0], item[1] or ""))


def published_scope_baseline_differs(home: str, project: Optional[str], live: Any) -> bool:
    """Whether *live* (the watcher's signature for ``(home, project)``) differs from every signature a map
    of that scope was served at. False when none was served. A map served under another messaging platform
    carries that platform's ``platform_disabled`` set, so only its tree and OS parts are compared."""
    ambient = _resolve_skill_commands_platform()
    with _publish_lock:
        baselines = [(platform, sig) for (platform, h, p), (sig, _map) in _published.items()
                     if h == home and p == project and sig is not None]
    if not baselines:
        return False
    for platform, sig in baselines:
        if (sig == live) if platform == ambient else (isinstance(live, tuple) and sig[0] == live[0] and sig[2] == live[2]):
            return False
    return True


def published_scopes_signature() -> tuple:
    """Signature of every scope a client has been served commands for, plus the ambient one. One gateway
    serves sessions in several profiles and repos; the change watcher (``skills.changed``) compares this so
    an install in a session's repo B notifies viewers even when the gateway was launched in repo A. Only
    command maps refetch; a conversation's stored system prompt is never rebuilt."""
    from agent.runtime_cwd import reset_session_cwd, set_session_cwd
    from agent.skill_catalog import walk_memo
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    with walk_memo():  # scopes of one profile share its roots: walk each root once per pass
        rows = [("", None, _skill_dirs_signature())]
        for home, project in _recent_watched_scopes():
            home_token = set_hermes_home_override(home)
            # No project: an empty session cwd would fall back to the process cwd; "/" resolves no repo.
            cwd_token = set_session_cwd(project or os.path.sep)
            try:
                rows.append((home, project, _skill_dirs_signature()))
            finally:
                reset_session_cwd(cwd_token)
                reset_hermes_home_override(home_token)
    return tuple(rows)


def skill_commands_reload_generation() -> int:
    """Monotonic counter bumped on explicit skill/plugin-skill reloads."""
    return _reload_generation


# Plugin skill projections per profile home, tagged with the registered qualified names: re-parsing every
# plugin SKILL.md sits on the per-keystroke completion path.
_plugin_skill_commands_by_home: OrderedDict[str, tuple[tuple, dict[str, dict[str, Any]]]] = OrderedDict()


def invalidate_plugin_skill_commands() -> None:
    """Drop the cached plugin skill projections."""
    global _reload_generation
    with _publish_lock:
        _plugin_skill_commands_by_home.clear()
        _reload_generation += 1


def get_plugin_skill_commands() -> dict[str, dict[str, Any]]:
    """Enabled plugin skills in the interactive-only slash namespace (``/plugin:skill``). The disable lists
    (``skills.disabled``, ``plugins.disabled``) are applied on every call, so a config-only disable takes
    effect without a rescan."""
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    from hermes_cli.plugins_content import plugin_skill_owners
    from hermes_cli.plugins_discovery import _get_disabled_plugins
    from hermes_constants import get_hermes_home

    discover_plugins()  # no-op once this home is discovered
    manager = get_plugin_manager()
    metadata = manager.list_plugin_skill_metadata()
    home_key = str(get_hermes_home())
    tag = tuple(str(m.get("name") or "") for m in metadata)
    with _publish_lock:
        slot = _plugin_skill_commands_by_home.get(home_key)
    if slot is not None and slot[0] == tag:
        cached = slot[1]
    else:
        cached = _scan_plugin_skill_commands(manager, metadata)
        with _publish_lock:
            _remember(_plugin_skill_commands_by_home, home_key, (tag, cached))
    disabled = get_disabled_skill_names()
    disabled_plugins = _get_disabled_plugins()
    if not disabled and not disabled_plugins:
        return cached
    return {key: info for key, info in cached.items()
            if not (plugin_skill_disabled(info["name"], disabled) or plugin_skill_owners(manager, info["name"]) & disabled_plugins)}


def _scan_plugin_skill_commands(manager, metadata: list) -> dict[str, dict[str, Any]]:
    commands: dict[str, dict[str, Any]] = {}
    for entry in metadata:
        qualified = str(entry.get("name") or "").strip()
        if ":" not in qualified:
            continue
        skill_md = manager.find_plugin_skill(qualified)
        if skill_md is None or not skill_md.is_file():
            continue
        manifest = SkillManifest.read(skill_md)
        # Offer from the file we will actually load, not registration-time hints.
        if not isinstance(manifest, SkillManifest) or not skill_offerable(manifest.frontmatter):
            continue
        key = f"/{qualified.lower()}"
        if skill_command_collision_note(qualified) is not None or key in commands:
            logger.warning("Plugin skill %r collides with an existing slash command; skipping", qualified)
            continue
        commands[key] = {
            "name": qualified, "description": str(manifest.description or entry.get("description")
                                                  or f"Invoke the {qualified} plugin skill").strip(),
            "skill_identifier": qualified, "skill_md_path": str(skill_md),
            "skill_dir": str(skill_md.parent), "source": "plugin",
        }
    return commands


def _merge_interactive_skill_commands(
    filesystem_commands: dict[str, dict[str, Any]], plugin_commands: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Merge interactive sources with filesystem commands winning collisions."""
    commands = dict(filesystem_commands)
    for command, info in plugin_commands.items():
        if command in commands:
            logger.warning("Plugin skill %r collides with %r; keeping the first", command, commands[command]["name"])
        else:
            commands[command] = info
    return commands


def get_interactive_skill_commands() -> dict[str, dict[str, Any]]:
    """Filesystem skills plus profile-scoped plugin skills; never use for
    messaging/native command menus (plugin skills are CLI/TUI/desktop only)."""
    if _skills_off():
        return {}
    commands = _merge_interactive_skill_commands(get_skill_commands(), get_plugin_skill_commands())
    with _publish_lock:
        _remember(_last_interactive, _scope_key(), dict(commands))
    return commands


def diff_command_snapshots(before: dict[str, str], after: dict[str, str]) -> dict[str, Any]:
    """Diff two {name: description} snapshots into added/removed/unchanged/total.
    Removed entries carry the pre-rescan description (the file may be gone)."""
    return {
        "added": [{"name": n, "description": after[n]} for n in sorted(set(after) - set(before))],
        "removed": [{"name": n, "description": before[n]} for n in sorted(set(before) - set(after))],
        "unchanged": sorted(set(after) & set(before)),
        "total": len(after),
    }


def command_snapshot(cmds: dict[str, dict[str, Any]]) -> dict[str, str]:
    """``{"/slug": info}`` -> ``{"slug": description}`` for diff_command_snapshots."""
    return {key.lstrip("/"): (info or {}).get("description") or "" for key, info in cmds.items()}


def reload_skills() -> dict[str, Any]:
    """Re-read the skill roots and return a diff of the slash-command map against what this scope last
    showed (``added`` / ``removed`` / ``unchanged`` / ``total`` / ``commands``). The plugin projection is
    rebuilt too, so a plugin enabled, disabled or installed since shows up without a restart. A stored
    system prompt is never rebuilt: skills are called by name."""
    from agent.skill_catalog import forget_catalogs
    key = _scope_key()
    with _publish_lock:
        before_commands = _last_interactive.get(key)
        if before_commands is None:
            published = _published.get(key)
            before_commands = dict(published[1]) if published else {}
            plugin_slot = _plugin_skill_commands_by_home.get(key[1])
            for command, info in (plugin_slot[1] if plugin_slot else {}).items():
                before_commands.setdefault(command, info)
    forget_catalogs()
    invalidate_plugin_skill_commands()
    effective_commands = get_interactive_skill_commands()
    result = diff_command_snapshots(command_snapshot(before_commands), command_snapshot(effective_commands))
    result["commands"] = len(effective_commands)
    return result


def resolve_skill_command_key(command: str, *, interactive: bool = False) -> Optional[str]:
    """Resolve a user-typed slash command, or return None.

    Try the exact qualified spelling before the filesystem skill slug fallback,
    where underscores and hyphens are interchangeable for Telegram. Native
    callers retain the filesystem-only lookup; plugin skills are interactive.
    """
    return resolve_slash_key(command, get_interactive_skill_commands() if interactive else get_skill_commands())


def resolve_slash_key(command: str, table: Mapping[str, Any]) -> Optional[str]:
    """``command`` -> ``"/slug"`` when present in *table* (``_`` normalized to ``-``), else None."""
    if not command:
        return None
    exact_key = f"/{command.lower()}"
    if exact_key in table:
        return exact_key
    cmd_key = f"/{command.replace('_', '-').lower()}"
    return cmd_key if cmd_key in table else None


def build_skill_invocation_message(
    cmd_key: str, user_instruction: str = "", task_id: str | None = None, runtime_note: str = "",
) -> Optional[str]:
    """Build the user message for a skill slash command, or None if not found."""
    skill_info = get_interactive_skill_commands().get(cmd_key)
    loaded = _load_skill_payload(skill_info.get("skill_identifier") or skill_info["skill_dir"], task_id=task_id) if skill_info else None
    if not loaded:
        return None
    note = (f'[IMPORTANT: The user has invoked the "{loaded[2]}" skill, indicating they want '
            "you to follow its instructions. The full skill content is loaded below.]")
    return _render_skill_block(loaded, note, task_id, user_instruction=user_instruction, runtime_note=runtime_note)


# Stacked slash-skill invocations — `/skill-a /skill-b do XYZ` loads every
# leading skill (up to _MAX_STACKED_SKILLS). The message reuses the BUNDLE
# scaffolding markers so the memory extractor needs no new plumbing.
_MAX_STACKED_SKILLS = 5


def split_stacked_skill_commands(rest: str, *, interactive: bool = False) -> tuple[list[str], str]:
    """Consume further leading ``/skill`` tokens from *rest* (text after the first
    matched command); stops at the first non-skill (or repeated) token, which
    starts the user instruction. Returns ``(extra_cmd_keys, remaining_instruction)``.
    Native callers (messaging gateway) must pass ``interactive=False``: plugin
    skills are interactive-only and must not resolve here."""
    keys: list[str] = []
    remaining = rest or ""
    while len(keys) < _MAX_STACKED_SKILLS - 1:
        stripped = remaining.lstrip()
        if not stripped.startswith("/"):
            break
        token, tail = (stripped.split(None, 1) + [""])[:2]
        cmd_key = resolve_skill_command_key(token.lstrip("/"), interactive=interactive)
        if cmd_key is None or cmd_key in keys:
            break
        keys.append(cmd_key)
        remaining = tail
    return keys, remaining.strip()


def build_stacked_skill_invocation_message(
    cmd_keys: list[str], user_instruction: str = "", task_id: str | None = None,
) -> Optional[tuple[str, list[str], list[str]]]:
    """Build the user message for a stacked multi-skill slash invocation:
    ``(message, loaded_skill_names, missing_skill_names)``, or ``None`` when no skill loaded.
    Keys come from ``split_stacked_skill_commands``; native callers only ever pass filesystem keys."""
    commands = get_interactive_skill_commands()
    keys = [k for k in cmd_keys if k]
    loaded_names, missing, _disabled, skill_blocks = _load_skill_blocks(
        keys,
        lambda cmd_key: _load_skill_payload(commands[cmd_key].get("skill_identifier") or commands[cmd_key]["skill_dir"], task_id=task_id) if cmd_key in commands else None,
        lambda name: f'[Loaded as part of the stacked skill invocation "{name}".]',  # bundle block marker
        task_id, missing_label=lambda k: k.lstrip("/"),
    )
    if not skill_blocks:
        return None
    typed = " ".join(keys)
    header = _scaffold_header(f'"{typed}" stacked skill bundle', loaded_names, missing=missing, user_instruction=user_instruction)
    return ("\n\n".join([header, *skill_blocks]), loaded_names, missing)


def _disabled_skill_names(platform: str | None = None) -> set:
    """Operator-disabled skill names (empty set when config is unreadable)."""
    try:
        from agent.skill_utils import get_disabled_skill_names
        return get_disabled_skill_names(platform=platform)
    except Exception:
        return set()


def _load_skill_blocks(
    identifiers: list[str], load, activation_note, task_id: str | None, *,
    missing_label=lambda ident: ident, disabled_names: set | None = None, disabled_as_missing: bool = False,
    already_loaded: set | None = None,
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Load each distinct identifier via *load* and render its block; returns
    ``(loaded_names, missing, disabled, blocks)``. With *disabled_names*, members
    whose canonical (LOADED — identifiers may be paths) name or identifier is
    disabled go to ``disabled`` (or ``missing`` when *disabled_as_missing*).
    Canonical names in *already_loaded* (e.g. skills.auto_load) count as resolved
    but render no block, so one skill never lands in the prompt twice."""
    loaded_names: list[str] = []
    missing: list[str] = []
    disabled: list[str] = []
    blocks: list[str] = []
    seen: set[str] = set()
    for identifier in identifiers:
        if not identifier or identifier in seen:
            continue
        seen.add(identifier)
        loaded = load(identifier)
        if not loaded:
            missing.append(missing_label(identifier))
            continue
        skill_name = loaded[2]
        if disabled_names and (skill_name in disabled_names or identifier in disabled_names
                               or (":" in skill_name and skill_name.split(":", 1)[1] in disabled_names)):
            if disabled_as_missing:
                missing.append(identifier)
            else:
                disabled.append(skill_name or identifier)
            continue
        if already_loaded and skill_name in already_loaded:
            loaded_names.append(skill_name)
            continue
        blocks.append(_render_skill_block(loaded, activation_note(skill_name), task_id))
        loaded_names.append(skill_name)
    return loaded_names, missing, disabled, blocks


def build_preloaded_skills_prompt(
    skill_identifiers: list[str], task_id: str | None = None, excluded_loaded_names: set[str] | None = None,
) -> tuple[str, list[str], list[str]]:
    """Load skills for session-wide CLI/TUI preloading; returns (prompt_text,
    loaded_skill_names, missing_identifiers). Disabled skills count as missing:
    this path bypasses the scan-time filter, and ``hermes -s <skill>`` must not
    force-load an operator-disabled skill. *excluded_loaded_names* are canonical
    names the session already carries (skills.auto_load): they resolve as loaded
    but are not rendered again.

    Disabled skills are treated the same as missing ones: this loads via a raw identifier straight into
    ``_load_skill_payload``, bypassing ``get_skill_commands()``'s scan-time disabled filter — mirrors the
    bundle-invocation gate (#59156).
    """
    if _skills_off():
        return "", [], list(skill_identifiers)
    loaded_names, missing, _disabled, prompt_parts = _load_skill_blocks(
        [(raw or "").strip() for raw in skill_identifiers],
        lambda identifier: _load_skill_payload(identifier, task_id=task_id),
        lambda name: (f'[IMPORTANT: The user launched this CLI session with the "{name}" skill '
                      "preloaded. Treat its instructions as active guidance for the duration of this "
                      "session unless the user overrides them.]"),
        task_id, missing_label=_missing_skill_label, disabled_names=_disabled_skill_names(),
        disabled_as_missing=True, already_loaded=excluded_loaded_names,
    )
    return "\n\n".join(prompt_parts), loaded_names, missing


def resolve_auto_load_skills(user_config: dict | None = None) -> list[str]:
    """``skills.auto_load`` from *user_config* (else the active profile config), deduplicated;
    empty when unset, malformed, or the config is unreadable."""
    if user_config is None:
        try:
            from hermes_cli.config import load_config_readonly
            user_config = load_config_readonly()
        except Exception:
            return []
    skills_block = user_config.get("skills") if isinstance(user_config, dict) else None
    auto_load = skills_block.get("auto_load") if isinstance(skills_block, dict) else None
    if not isinstance(auto_load, list):
        return []
    names = [entry.strip() for entry in auto_load if isinstance(entry, str) and entry.strip()]
    return list(dict.fromkeys(names))


def build_auto_load_prompt(
    task_id: str | None = None, user_config: dict | None = None, home_override: Path | None = None,
) -> tuple[str, list[str], list[str]]:
    """Render ``skills.auto_load`` as fully loaded skill blocks for a new session; returns
    ``(prompt_text, loaded_names, missing)``. Missing and operator-disabled names are reported,
    never raised: a typo in config must not block session start on any surface.

    *home_override* makes home resolution EXPLICIT (same seam as ``build_skills_system_prompt``): the config,
    the disabled list and the ``<home>/skills`` lookup all resolve under that home, so a gateway build thread
    that lost the HERMES_HOME ContextVar cannot pin the launch profile's skills into another profile's prompt.
    """
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    if _skills_off():
        return "", [], []
    home_token = set_hermes_home_override(str(home_override)) if home_override is not None else None
    try:
        auto_skills = resolve_auto_load_skills(user_config)
        if not auto_skills:
            return "", [], []
        loaded_names, missing, _disabled, prompt_parts = _load_skill_blocks(
            auto_skills,
            lambda identifier: _load_skill_payload(identifier, task_id=task_id),
            lambda name: (f'[IMPORTANT: The "{name}" skill is auto-loaded via config (skills.auto_load). '
                          "Treat its instructions as active guidance for the duration of this session unless "
                          "the user overrides them.]"),
            task_id, disabled_names=_disabled_skill_names(), disabled_as_missing=True,
        )
        return "\n\n".join(prompt_parts), loaded_names, missing
    finally:
        if home_token is not None:
            reset_hermes_home_override(home_token)
