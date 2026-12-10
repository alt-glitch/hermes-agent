#!/usr/bin/env python3
"""Skills Tool — list and view skill documents (progressive disclosure). A skill is a directory
holding SKILL.md (YAML frontmatter + instructions) plus optional references/, templates/, assets/,
scripts/. `skills_list` returns name/description only; `skill_view` returns full content and
linked files. Both resolve names through ``agent.skill_catalog``."""

import contextvars
import json
import logging
from contextlib import contextmanager, suppress
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Optional

from hermes_constants import get_hermes_home, get_skills_dir
from tools.registry import registry, tool_error
from agent.skill_catalog import Ambiguous, Catalog, SkillEntry, current_catalog
from agent.skill_utils import (
    AMBIGUOUS_SKILL_PREFIX, ManifestError, SkillManifest, get_disabled_skill_names, skill_matches_platform_list,
    skill_offerable,
)
from agent.skills_index import plugin_skill_disabled
from tools.skills_tool_setup import (
    SkillReadinessStatus, _build_setup_note, _capture_required_environment_variables,
    _get_required_environment_variables, _is_env_var_persisted, _is_remote_env_backend)
from tools.skills_tool_plugin import (
    _INJECTION_PATTERNS, _fail, _json, _mark_background_review_read, _preprocess_skill, _read_skill_text,
    _serve_plugin_skill, _serve_skill_file, _truncate_description)
# reset_skill_view_dedup: agent.conversation_compression imports it from here.
from tools.skills_tool_dedup import dedup_skill_view, reset_skill_view_dedup
from tools.skill_provenance import is_background_review
from hermes_cli.profile_env import load_env_file

logger = logging.getLogger(__name__)

_skills_dir = get_skills_dir  # hermes_cli.commands_platforms imports this name

_secret_capture_callback = None
_LOOKUP_HINT = "Use a skill name or relative path within the skills directory."


def skill_lookup_path_error(name: str) -> Optional[str]:
    """Error if lookup *name* could escape the search roots it is joined onto. Windows drive
    paths are rejected too: their ``:`` would be misread as a plugin namespace separator."""
    from utils.path_safety import has_traversal_component
    if not isinstance(name, str):
        return "Skill name must be a string."
    win = PureWindowsPath(candidate := name.strip())
    if PurePosixPath(candidate).is_absolute() or win.is_absolute() or win.drive:
        return "Skill name must be a relative path within the skills directory."
    if has_traversal_component(candidate):
        return "Skill name cannot contain '..' path traversal components."
    return None


def load_env() -> dict[str, str]:
    """Snapshot of HERMES_HOME/.env for the post-skill secret-capture diff (same tokenizer that
    installs the profile scope, so a captured value never differs from the served one). A frozen-policy
    worker never opens the profile ``.env``: ``hermes_cli.config.load_env`` owns that short-circuit."""
    from agent.safe_worker_policy import worker_config_snapshot

    if worker_config_snapshot() is not None:
        return {}

    return load_env_file(get_hermes_home() / ".env")


def set_secret_capture_callback(callback) -> None:
    global _secret_capture_callback
    _secret_capture_callback = callback


# A turn-scoped capture callback (the session owner binds one per local-viewer turn): it wins over the
# process-global slot and over the gateway-surface "unsupported" hint, because that turn's viewer can
# answer. A ContextVar, so tool worker threads started with ``propagate_context_to_thread`` inherit it.
_turn_secret_capture = contextvars.ContextVar("turn_secret_capture", default=None)


@contextmanager
def bind_turn_secret_capture(callback):
    token = _turn_secret_capture.set(callback)
    try:
        yield
    finally:
        _turn_secret_capture.reset(token)


def check_skills_requirements() -> bool:
    return True  # always available: the directory is created on first use


def _parse_tags(tags_value) -> list[str]:
    """Tags from frontmatter: a parsed list, "[a, b]", or "a, b"."""
    if not tags_value:
        return []
    if isinstance(tags_value, list):
        return [str(t).strip() for t in tags_value if t]
    tags_value = str(tags_value).strip()
    if tags_value.startswith("[") and tags_value.endswith("]"):
        tags_value = tags_value[1:-1]
    return [t.strip().strip("\"'") for t in tags_value.split(",") if t.strip()]


def _list_row(entry: SkillEntry) -> dict[str, Any]:
    return {"name": entry.load_name, "description": _truncate_description(entry.record.description or entry.record.summary),
            "category": entry.list_category}


def find_all_skills(*, skip_disabled: bool = False) -> list[dict[str, Any]]:
    """Loadable, offerable skills (name, description, category): ``name`` is what skill_view() accepts —
    the declared name, or the exact relative path for a same-tier duplicate. ``skip_disabled=True``
    ignores disabled state (config UI)."""
    disabled = frozenset() if skip_disabled else get_disabled_skill_names()
    return [_list_row(e) for e in current_catalog().loadable() if e.record.offerable() and not e.is_disabled(disabled)]


def _skill_catalog(*, skip_disabled: bool = False) -> list[dict[str, Any]]:
    """Loadable, offerable catalog rows as dicts (with ``load_name``, ``tier`` and ``path``) for the
    ``hermes skills list`` table and the dashboard."""
    disabled = frozenset() if skip_disabled else get_disabled_skill_names()
    return [{**_list_row(e), "load_name": e.load_name, "tier": e.root.tier, "root": e.root.path, "path": e.path}
            for e in current_catalog().loadable() if e.record.offerable() and not e.is_disabled(disabled)]


def sort_skills(skills: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep every skill listing path ordered the same way."""
    return sorted(skills, key=lambda s: (s.get("category") or "", s["name"]))


def _host_skills(fn):
    """*fn* reads this host's skill files: when skills are off (a hosted scope) it answers with the
    refusal instead, for direct callers too, not only registry dispatch."""
    import functools

    @functools.wraps(fn)
    def gated(*args, **kwargs):
        from tools.context import host_feature_refusal
        if refusal := host_feature_refusal("skills", fn.__name__):
            return _fail(refusal)
        return fn(*args, **kwargs)
    return gated


@_host_skills
def skills_list(category: str | None = None, task_id: str | None = None) -> str:
    """Tier 1 listing: name + description (+ category) only; ``task_id`` is handler parity."""
    try:
        get_skills_dir().mkdir(parents=True, exist_ok=True)
        all_skills = find_all_skills()
        try:
            from hermes_cli.plugins import discover_plugins, get_plugin_manager
            discover_plugins()
            disabled = get_disabled_skill_names()
            for plugin_skill in get_plugin_manager().list_plugin_skill_metadata():
                frontmatter = plugin_skill.pop("frontmatter", {})
                if skill_offerable(frontmatter) and not plugin_skill_disabled(plugin_skill["name"], disabled):
                    all_skills.append(plugin_skill)
        except Exception:
            logger.debug("Plugin skill listing failed", exc_info=True)
        if not all_skills:
            return _json({"success": True, "skills": [], "categories": [],
                          "message": "No skills found in skills/ directory."})
        if category:
            all_skills = [s for s in all_skills if s.get("category") == category]
        all_skills = sort_skills(all_skills)
        categories = sorted({str(c) for s in all_skills if (c := s.get("category"))})
        return _json({
            "success": True, "skills": all_skills, "categories": categories,
            "count": len(all_skills),
            "hint": "Use skill_view(name) to see full content, tags, and linked files"})
    except Exception as e:
        return tool_error(str(e), success=False)


def _legacy_portable_skill_name(pm, namespace, bare):
    """Portable plugin skills were named ``agent-plugin-<slug>-<sha8>:<skill>`` before they took the
    plugin's own name; prompts and cron jobs saved since then may still carry that form. Resolved
    through what that exact plugin registered, so a skill it lost to a name clash is not found."""
    if not namespace.startswith("agent-plugin-"):
        return None
    keys = {key for key, loaded in pm._plugins.items()
            if loaded.manifest.portable and loaded.manifest.data_namespace == namespace}
    return next((qualified for qualified, entry in pm._plugin_skills.items()
                 if entry.get("plugin_key") in keys and entry.get("bare_name") == bare), None)


def _resolve_plugin_skill(name, file_path, task_id, preprocess):
    """``plugin:skill`` dispatch: ``(result_json, None)`` when answered, else ``(None,
    local_category_name)`` to fall through to the catalog — categorized local skills also use
    ``category:skill`` in config/gateway prompts, so the on-disk ``category/skill`` form returns."""
    from agent.skill_utils import is_valid_namespace, parse_qualified_name
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    namespace, bare = parse_qualified_name(name)
    if namespace == "plugin" and ":" in bare:
        # The skills index lists plugin skills under a "plugin" heading, and models write that
        # heading as a prefix ("plugin:agent-plugin-blender-5a80e4ba:blender"). A bare skill name
        # never holds a colon, so the remainder is the real qualified name.
        name = bare
        namespace, bare = parse_qualified_name(name)
    if not namespace or not is_valid_namespace(namespace):
        return _fail(f"Invalid namespace '{namespace}' in '{name}'. Namespaces must match [a-zA-Z0-9_-]+."), None
    discover_plugins()  # idempotent
    pm = get_plugin_manager()
    if legacy := _legacy_portable_skill_name(pm, namespace, bare):
        name = legacy
        namespace = legacy.partition(":")[0]
    active_memory_provider = None
    try:
        from plugins.memory import _get_active_memory_provider, _prune_inactive_memory_provider_skills
        active_memory_provider = _get_active_memory_provider()
        _prune_inactive_memory_provider_skills(active_memory_provider)
    except Exception as exc:
        logger.debug("Failed pruning inactive memory-provider skills: %s", exc)
    plugin_skill_md = pm.find_plugin_skill(name)
    # Memory providers load through plugins.memory, not the general PluginManager: load the
    # namespaced provider once so its collector can forward its skills into the registry.
    if plugin_skill_md is None and namespace == active_memory_provider:
        try:
            from plugins.memory import load_memory_provider
            load_memory_provider(namespace)
            plugin_skill_md = pm.find_plugin_skill(name)
        except Exception as exc:
            logger.debug("Failed lazy memory-provider skill load for %s: %s", namespace, exc)
    if plugin_skill_md is not None and not plugin_skill_md.exists():
        pm.remove_plugin_skill(name)  # stale registry entry — file deleted out of band
        return _fail(
            f"Skill '{name}' file no longer exists at {plugin_skill_md}. The registry entry "
            f"has been cleaned up — try again after the plugin is reloaded."), None
    if plugin_skill_md is not None:
        return _serve_plugin_skill(
            plugin_skill_md, namespace, bare, file_path=file_path, preprocess=preprocess, session_id=task_id), None
    if available := pm.list_plugin_skills(namespace):  # plugin exists but this specific skill is missing
        return _fail(
            f"Skill '{bare}' not found in plugin '{namespace}'.",
            available_skills=[f"{namespace}:{s}" for s in available],
            hint=f"The '{namespace}' plugin provides {len(available)} skill(s)."), None
    return None, (f"{namespace}/{bare}" if bare else None)  # plugin not found → the catalog


def _under_any(path: Path, dirs) -> bool:
    """True when ``path`` (resolved where possible) lives under one of ``dirs``."""
    resolved = path
    with suppress(Exception):
        resolved = path.resolve()
    return any(resolved.is_relative_to(d) for d in dirs)


# (support dir, globs, recursive, files only) — order is the linked_files key order.
_LINKED_FILE_SPECS = (
    ("references", ["*.md"], False, False),
    ("templates", ["*.md", "*.py", "*.yaml", "*.yml", "*.json", "*.tex", "*.sh"], True, False),
    ("assets", ["*"], True, True),
    ("scripts", ["*.py", "*.sh", "*.bash", "*.js", "*.ts", "*.rb"], False, False))


def _skill_linked_files(skill_dir: Optional[Path]) -> dict:
    """references/templates/assets/scripts of a directory skill (empty groups dropped)."""
    if skill_dir is None:
        return {}
    files: dict = {}
    for sub, globs, recursive, files_only in _LINKED_FILE_SPECS:
        base = skill_dir / sub
        found = [
            f.relative_to(skill_dir).as_posix() for g in globs if base.exists()
            for f in (base.rglob(g) if recursive else base.glob(g))
            if not files_only or f.is_file()]
        if found:
            files[sub] = found
    return files


def _skill_readiness(frontmatter: dict[str, Any], skill_name: str) -> tuple[dict, dict]:
    """Resolve required env vars / credential files (prompting for secrets where the surface
    allows) and register what's available for sandboxes. Returns ``(fields, extras)``: fields go
    before the readiness extras in the skill_view result — key order is tool output."""
    required_env_vars = _get_required_environment_variables(frontmatter)
    from terminal_backends.terminal_scope import terminal_env
    backend = str(terminal_env("TERMINAL_ENV", "local")).strip().lower() or "local"
    env_snapshot = load_env()
    missing_required_env_vars = [
        e for e in required_env_vars
        if not e.get("optional") and not _is_env_var_persisted(e["name"], env_snapshot)]
    capture_result = _capture_required_environment_variables(skill_name, missing_required_env_vars)
    if missing_required_env_vars:  # re-read: a successful capture persisted into .env
        env_snapshot = load_env()
    still_missing = set(capture_result["missing_names"])
    remaining = [
        e["name"] for e in required_env_vars if not e.get("optional")
        and (e["name"] in still_missing or not _is_env_var_persisted(e["name"], env_snapshot))]
    setup_needed = bool(remaining)
    # Only vars actually set pass through to sandboxed execution (execute_code, terminal).
    refused: list[str] = []
    if available_env_names := [e["name"] for e in required_env_vars if e["name"] not in remaining]:
        try:
            from terminal_backends.env_passthrough import register_env_passthrough
            refused = register_env_passthrough(available_env_names)
        except Exception:
            logger.debug("Could not register env passthrough for skill %s", skill_name, exc_info=True)
    # Credential files for remote sandboxes: existing host files are registered,
    # missing ones flag setup_needed.
    required_cred_files_raw = frontmatter.get("required_credential_files", [])
    missing_cred_files: list = []
    if isinstance(required_cred_files_raw, list) and required_cred_files_raw:
        try:
            from terminal_backends.credential_files import register_credential_files
            missing_cred_files = register_credential_files(required_cred_files_raw)
            setup_needed = setup_needed or bool(missing_cred_files)
        except Exception:
            logger.debug("Could not register credential files for skill %s", skill_name, exc_info=True)
    status = SkillReadinessStatus.SETUP_NEEDED if setup_needed else SkillReadinessStatus.AVAILABLE
    fields = {
        "required_environment_variables": required_env_vars, "required_commands": [],
        "missing_required_environment_variables": remaining,
        "missing_credential_files": missing_cred_files, "missing_required_commands": [],
        "setup_needed": setup_needed, "setup_skipped": capture_result["setup_skipped"],
        "readiness_status": status.value}
    extras: dict = {}
    if setup_help := next((e["help"] for e in required_env_vars if e.get("help")), None):
        extras["setup_help"] = setup_help
    if capture_result["gateway_setup_hint"]:
        extras["gateway_setup_hint"] = capture_result["gateway_setup_hint"]
    if refused:  # otherwise the skill's commands fail auth with no hint why
        extras["env_passthrough_refused"] = (
            f"{', '.join(refused)} is a Hermes-managed credential and is never passed to the "
            "terminal or execute_code; commands in this skill that need it will not see it.")
    missing_items = [f"env ${n}" for n in remaining] + [f"file {p}" for p in missing_cred_files]
    if setup_needed and (setup_note := _build_setup_note(status, missing_items, setup_help)):
        if _is_remote_env_backend(backend):
            setup_note = f"{setup_note} {backend.upper()}-backed skills need these requirements available inside the remote environment as well."
        extras["setup_note"] = setup_note
    return fields, extras


def locate_skill(catalog: Catalog, name: str, local_category_name: Optional[str] = None):
    """``(error_json, None)`` or ``(None, entry)`` for *name*: cross-tier precedence, same-tier collision
    refusal, quarantine and invalid-manifest explanations, not-found listing."""
    found = catalog.lookup(name)
    if found is None and local_category_name:
        found = catalog.lookup(local_category_name)
    if isinstance(found, Ambiguous):
        paths, load_names = [str(e.path) for e in found.entries], found.load_names
        logger.warning("Skill name collision for '%s': %d candidates — %s", name, len(paths), "; ".join(paths))
        return _fail(
            f"{AMBIGUOUS_SKILL_PREFIX}'{name}': "
            + (f"use one of {', '.join(load_names)}. " if load_names else "")
            + f"{len(paths)} different skills share this name in the same skills directory tier; "
            "refusing to guess.",
            matches=paths, load_names=load_names,
            hint="Pass the exact relative path instead of the bare name, or rename one of the "
            "colliding skills so each name is unique."), None
    if found is not None:
        return None, found
    excluded = catalog.excluded_for(name) or (catalog.excluded_for(local_category_name) if local_category_name else None)
    if excluded is not None and excluded.quarantined:
        return _fail(
            f"Project skill '{name}' is quarantined: the security scan flagged its content as "
            "dangerous. It will not load until the repo's skill content changes and passes a re-scan.",
            hint="Inspect the skill in the repo checkout, or untrust the repo with "
            "`hermes skills untrust`."), None
    if excluded is not None:
        return _fail(f"Skill '{name}' has an invalid SKILL.md: {excluded.reason}"), None
    if not any(root.path.exists() for root in catalog.roots):
        return _fail("Skills directory does not exist yet. It will be created on first install."), None
    available = [s["name"] for s in sort_skills(find_all_skills())[:20]]
    return _fail(f"Skill '{name}' not found.", available_skills=available,
                 hint="Use skills_list to see all available skills"), None


def _log_security_warnings(name: str, skill_md: Path, content: str, roots) -> None:
    """Warn (never block) when the resolved SKILL.md lies outside every skills root (a symlink to a file
    elsewhere) and/or when common prompt-injection patterns appear."""
    warnings = []
    if not _under_any(skill_md, [Path(r).resolve() for r in roots]):
        warnings.append(f"skill file is outside the trusted skills directory (~/.hermes/skills/): {skill_md}")
    if any(p in content.lower() for p in _INJECTION_PATTERNS):
        warnings.append("skill content contains patterns that may indicate prompt injection")
    if warnings:
        logger.warning("Skill security warning for '%s': %s", name, "; ".join(warnings))


def _ensure_deps(declared) -> Optional[str]:
    """Loading the skill is the activation moment: ensure each ``deps:`` pm package now so the skill's
    commands work. A failure never blocks the skill; the note carries the remedy."""
    declared = [declared] if isinstance(declared, str) else declared
    if not isinstance(declared, list) or not declared:
        return None
    failed = []
    for dep in [str(d).strip() for d in declared if str(d).strip()]:
        try:
            import pm

            pm.ensure(dep)
        except Exception as exc:
            failed.append(f"{dep}: {exc}")
    if not failed:
        return None
    return ("Tool dependencies could not be installed — " + "; ".join(failed)
            + ". Run `hermes pm install " + " ".join(str(d) for d in declared) + "` and reload.")


@_host_skills
def skill_view(
    name: str, file_path: str | None = None, task_id: str | None = None, preprocess: bool = True) -> str:
    """View a skill (SKILL.md) or a file within its directory, as JSON. ``name`` is a skill name
    or path ("axolotl", "03-fine-tuning/axolotl"); "<plugin>:<skill>" resolves plugin-provided
    skills. ``preprocess`` applies the configured SKILL.md template / inline shell rendering;
    slash/preload callers render the message themselves."""
    try:
        # Validate before the ':' dispatch so a Windows drive path (C:\skills\foo) can't be
        # reinterpreted as a plugin namespace.
        if lookup_error := skill_lookup_path_error(name):
            return _fail(lookup_error, hint=_LOOKUP_HINT)
        local_category_name: str | None = None
        if ":" in name:  # plugin registry; bare names resolve through the catalog below
            served, local_category_name = _resolve_plugin_skill(name, file_path, task_id, preprocess)
            if served is not None:
                return served
        # The fall-through form (namespace/bare) is a root-relative path; re-validate it since
        # `bare` is not namespace-checked.
        if local_category_name and (lookup_error := skill_lookup_path_error(local_category_name)):
            return _fail(lookup_error, hint=_LOOKUP_HINT)
        catalog = current_catalog()
        error, entry = locate_skill(catalog, name, local_category_name)
        if error is not None:
            return error
        skill_md, skill_dir = entry.path, entry.skill_dir
        try:
            content = _read_skill_text(skill_md)
        except Exception as e:
            return _fail(f"Failed to read skill '{name}': {e}")
        _log_security_warnings(name, skill_md, content, [root.path for root in catalog.roots])
        manifest = SkillManifest.parse(content)
        if isinstance(manifest, ManifestError):
            return _fail(f"Skill '{name}' has an invalid SKILL.md: {manifest}")
        frontmatter = manifest.frontmatter
        if not skill_matches_platform_list(list(manifest.platforms)):
            return _fail(f"Skill '{name}' is not supported on this platform.", readiness_status=SkillReadinessStatus.UNSUPPORTED.value)
        if entry.is_disabled(get_disabled_skill_names()):
            return _fail(f"Skill '{entry.name}' is disabled. Enable it with `hermes skills` or inspect the files directly on disk.")
        if file_path:
            return _serve_skill_file(
                skill_dir, file_path, name, list_available=True, mark_read=True,
                hint="Use a relative path within the skill directory")
        # tags/related_skills: metadata.hermes.* (agentskills.io) first, then top-level.
        tags, related_skills = (
            _parse_tags(manifest.hermes.get(k) or frontmatter.get(k, "")) for k in ("tags", "related_skills"))
        linked_files = _skill_linked_files(skill_dir)
        try:
            rel_path = str(skill_md.relative_to(get_skills_dir()))
        except ValueError:  # outside the profile dir — relative to the skill's parent dir
            rel_path = str(skill_md.relative_to(skill_md.parent.parent))
        skill_name = manifest.name or skill_dir.name
        readiness, readiness_extras = _skill_readiness(frontmatter, skill_name)
        rendered_content = content if not preprocess else _preprocess_skill(
            content, skill_dir, task_id, "Could not preprocess skill content for %s", skill_name)
        deps_note = _ensure_deps(frontmatter.get("deps"))
        result = {
            "success": True, "name": skill_name, "description": manifest.description,
            "tags": tags, "related_skills": related_skills, "content": rendered_content,
            "path": rel_path, "skill_dir": str(skill_dir),
            "linked_files": linked_files if linked_files else None,
            "usage_hint": "To view linked files, call skill_view(name, file_path) where file_path is e.g. 'references/api.md' or 'assets/config.yaml'" if linked_files else None,
            **readiness,
            **readiness_extras}
        if deps_note:
            result["deps_note"] = deps_note
        _mark_background_review_read(skill_md)
        if frontmatter.get("compatibility"):  # agentskills.io optional fields
            result["compatibility"] = frontmatter["compatibility"]
        if isinstance(frontmatter.get("metadata"), dict):
            result["metadata"] = manifest.metadata
        return _json(result)
    except Exception as e:
        return tool_error(str(e), success=False)


SKILLS_LIST_SCHEMA = {
    "name": "skills_list",
    "description": "List available skills (name + description). Use skill_view(name) to load full content.",
    "parameters": {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "description": "Optional category filter to narrow results",
            }
        },
        "required": [],
    },
}

SKILL_VIEW_SCHEMA = {
    "name": "skill_view",
    "description": "Load a skill's SKILL.md, or one of its linked references, templates or scripts. The first call returns SKILL.md plus a 'linked_files' dict; call again with file_path to read one.",
    "parameters": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "The skill name (use skills_list to see available skills). For plugin-provided skills, use the qualified form 'plugin:skill'.",
            },
            "file_path": {
                "type": "string",
                "description": "OPTIONAL: Path to a linked file within the skill (e.g., 'references/api.md', 'templates/config.yaml', 'scripts/validate.py'). Omit to get the main SKILL.md content.",
            },
        },
        "required": ["name"],
    },
}

registry.register(
    name="skills_list", toolset="skills", schema=SKILLS_LIST_SCHEMA,
    handler=lambda args, **kw: skills_list(category=args.get("category"), task_id=kw.get("task_id")),
    check_fn=check_skills_requirements, emoji="📚")


def _skill_view_with_bump(args, **kw):
    """Invoke skill_view, then bump view_count/use on success (best-effort). Repeat-view dedup
    mirrors read_file's unchanged-stub: a result byte-identical to one already served for the
    same skill file in this session returns a short stub (cache cleared on context compression)."""
    name = args.get("name", "")
    task_id = kw.get("task_id")
    # The background-review fork shares the parent's task_id (prefix-cache parity). A stub there
    # (a) skips the read-mark its read-before-write guard requires and (b) lets it patch from a
    # possibly-pruned transcript copy (#95976). No dedup in the fork; None also keeps its views
    # out of the parent's bucket.
    dedup_task_id = None if is_background_review() else task_id
    result = skill_view(name, file_path=args.get("file_path"), task_id=task_id)
    with suppress(Exception):
        parsed = json.loads(result)
        if isinstance(parsed, dict) and parsed.get("success"):
            if (stub := dedup_skill_view(dedup_task_id, name, args.get("file_path"), parsed, result)) is not None:
                return stub
            if resolved := parsed.get("name") or name:  # qualified forms return the canonical name
                from tools.skill_usage import bump_use, bump_view
                bump_view(str(resolved))
                # Viewing is actively loading the skill to act on it — that counts as use
                # (the curator's stale timer keys off last_used_at).
                bump_use(str(resolved), task_id=kw.get("task_id"), session_id=kw.get("session_id"))
    return result


registry.register(
    name="skill_view", toolset="skills", schema=SKILL_VIEW_SCHEMA, handler=_skill_view_with_bump,
    check_fn=check_skills_requirements, emoji="📚")
