"""The skills_list and skill_view handlers (progressive disclosure: names and descriptions first,
a skill's full SKILL.md and its linked files on request). Both resolve names through the catalog.

Plugin skills use ``plugin:skill``. A categorized local skill can still be addressed with
``category:skill`` when no plugin provides that name.
"""

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.tools.knowledge.skills import curator_library, view
from hermes.tools.knowledge.skills import usage as usage
from hermes.tools.knowledge.skills.catalog import Ambiguous, Catalog, SkillEntry, load_catalog
from hermes.tools.knowledge.skills.manifest import Manifest, ManifestError, parse_manifest, parse_tags
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

MAX_DESCRIPTION = 1024  # skills_list clips descriptions here
_LOOKUP_HINT = "Use a skill name or relative path within the skills directory."
_USAGE_HINT = ("To view linked files, call skill_view(name, file_path) where file_path is e.g. "
               "'references/api.md' or 'assets/config.yaml'")


def _clip(description: str) -> str:
    return description if len(description) <= MAX_DESCRIPTION else description[:MAX_DESCRIPTION - 3] + "..."


def _rows(catalog: Catalog, settings: SkillSettings, platform: str) -> list[dict[str, Any]]:
    """Loadable, offerable, enabled skills as skills_list rows, in listing order."""
    disabled = settings.disabled_for(platform)
    rows = [{"name": e.load_name, "description": _clip(e.record.description or e.record.summary),
             "category": e.list_category}
            for e in catalog.loadable() if e.offerable(settings) and not e.is_disabled(disabled)]
    return sorted(rows, key=lambda s: (s.get("category") or "", s["name"]))


def _error(message: str) -> str:
    return json.dumps({"error": message, "success": False}, ensure_ascii=False)


def skills_list(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """Tier 1: name, description and category of every skill."""
    try:
        settings = SkillSettings.parse(ctx.home, ctx.config, ctx.environ, cwd=ctx.cwd, plugin_dirs=ctx.plugin_skills)
        settings.local.mkdir(parents=True, exist_ok=True)
        rows = _rows(load_catalog(settings), settings, ctx.platform)
        if not rows:
            return view.dumps({"success": True, "skills": [], "categories": [],
                               "message": "No skills found in skills/ directory."})
        if category := args.get("category"):
            rows = [s for s in rows if s.get("category") == category]
        categories = sorted({str(c) for s in rows if (c := s.get("category"))})
        return view.dumps({"success": True, "skills": rows, "categories": categories, "count": len(rows),
                           "hint": "Use skill_view(name) to see full content, tags, and linked files"})
    except OSError as e:
        return _error(str(e))


def _locate(catalog: Catalog, settings: SkillSettings, platform: str, name: str,
            alt: str | None) -> SkillEntry | str:
    """The entry *name* resolves to, or the error result: cross-tier precedence, same-tier refusal,
    invalid manifests, not found."""
    found = catalog.lookup(name)
    if found is None and alt:
        found = catalog.lookup(alt)
    if isinstance(found, Ambiguous):
        paths, load_names = [str(e.path) for e in found.entries], found.load_names
        logger.warning("Skill name collision for '%s': %d candidates — %s", name, len(paths), "; ".join(paths))
        return view.fail(
            f"Ambiguous skill name '{name}': " + (f"use one of {', '.join(load_names)}. " if load_names else "")
            + f"{len(paths)} different skills share this name in the same skills directory tier; refusing to guess.",
            matches=paths, load_names=load_names,
            hint="Pass the exact relative path instead of the bare name, or rename one of the colliding skills "
                 "so each name is unique.")
    if found is not None:
        return found
    excluded = catalog.excluded_for(name) or (catalog.excluded_for(alt) if alt else None)
    if excluded is not None:
        return view.fail(f"Skill '{name}' has an invalid SKILL.md: {excluded.reason}")
    if not any(root.path.exists() for root in catalog.roots):
        return view.fail("Skills directory does not exist yet. It will be created on first install.")
    available = [s["name"] for s in _rows(catalog, settings, platform)[:20]]
    return view.fail(f"Skill '{name}' not found.", available_skills=available,
                     hint="Use skills_list to see all available skills")


def _rel_path(skill_md: Path, local: Path) -> str:
    try:
        return str(skill_md.relative_to(local))
    except ValueError:  # outside the profile dir: relative to the skill's parent dir
        return str(skill_md.relative_to(skill_md.parent.parent))


def _render(entry: SkillEntry, content: str, manifest: Manifest, settings: SkillSettings, ctx: ToolContext) -> str:
    """The full skill_view result for a resolved, enabled, supported skill."""
    fm, skill_dir = manifest.frontmatter, entry.skill_dir
    tags, related = (parse_tags(manifest.hermes.get(k) or fm.get(k, "")) for k in ("tags", "related_skills"))
    links = view.linked_files(skill_dir)
    fields, extras = view.readiness(fm, settings, ctx)
    result: dict[str, Any] = {
        "success": True, "name": manifest.name or skill_dir.name, "description": manifest.description,
        "tags": tags, "related_skills": related,
        "content": view.preprocess(content, skill_dir, ctx.session_id, settings),
        "path": _rel_path(entry.path, settings.local), "skill_dir": str(skill_dir),
        "linked_files": links or None, "usage_hint": _USAGE_HINT if links else None, **fields, **extras}
    if deps_note := view.ensure_deps(fm.get("deps"), ctx.packages):
        result["deps_note"] = deps_note
    if fm.get("compatibility"):
        result["compatibility"] = fm["compatibility"]
    if isinstance(fm.get("metadata"), dict):
        result["metadata"] = manifest.metadata
    return view.dumps(result)


def _view(name: Any, file_path: str | None, ctx: ToolContext) -> str:
    if lookup_error := view.lookup_path_error(name):
        return view.fail(lookup_error, hint=_LOOKUP_HINT)
    alt = None
    if ":" in name:  # `category:skill` as config and gateway prompts write it
        namespace, _, bare = name.partition(":")
        if namespace == "plugin" and ":" in bare:
            name = bare
            namespace, _, bare = name.partition(":")
        alt = f"{namespace}/{bare}" if bare else None
        if alt and (lookup_error := view.lookup_path_error(alt)):
            return view.fail(lookup_error, hint=_LOOKUP_HINT)
    settings = SkillSettings.parse(ctx.home, ctx.config, ctx.environ, cwd=ctx.cwd, plugin_dirs=ctx.plugin_skills)
    catalog = load_catalog(settings)
    entry = _locate(catalog, settings, ctx.platform, name, alt)
    if isinstance(entry, str):
        return entry
    if ctx.state.curator:
        try:
            curator_library.require_candidate(settings, entry)
        except ValueError as error:
            return view.fail(str(error))
    viewed = ctx.state.reviewed_skills
    revisions: set[str] = set()
    try:
        content = view.read_text(entry.path, revisions if viewed is not None and not file_path else None)
    except OSError as e:
        return view.fail(f"Failed to read skill '{name}': {e}")
    view.warn_if_suspicious(name, entry.path, content, [root.path for root in catalog.roots])
    manifest = parse_manifest(content, lenient=True)
    if isinstance(manifest, ManifestError):
        return view.fail(f"Skill '{name}' has an invalid SKILL.md: {manifest}")
    if not settings.platform_ok(manifest.platforms):
        return view.fail(f"Skill '{name}' is not supported on this platform.", readiness_status="unsupported")
    if entry.is_disabled(settings.disabled_for(ctx.platform)):
        return view.fail(f"Skill '{entry.name}' is disabled. Enable it with `hermes skills` or inspect the files "
                         "directly on disk.")
    if file_path:
        return view.serve_file(entry.skill_dir, file_path, name, viewed)
    if viewed is not None:
        # A review reads the source it may edit. Neither execute inline shell nor install dependencies.
        result = view.dumps({"success": True, "name": entry.name, "description": _clip(manifest.description),
                             "content": content, "skill_dir": str(entry.skill_dir),
                             "linked_files": view.linked_files(entry.skill_dir) or None})
        viewed.update(revisions)
        return result
    if entry.root.plugin:
        plugin = entry.root.plugin
        others = sorted(e.name for e in catalog.loadable() if e.root.plugin == plugin and e.name != entry.name
                        and e.offerable(settings) and not e.is_disabled(settings.disabled_for(ctx.platform)))
        banner = f"[This skill is part of the '{plugin}' plugin."
        if others:
            banner += f" Related skills in this plugin include {', '.join(others)}."
        text = view.preprocess(content, entry.skill_dir, ctx.session_id, settings)
        return view.dumps({"success": True, "name": entry.name, "description": _clip(manifest.description),
                           "content": banner + "]\n\n" + text, "skill_dir": str(entry.skill_dir),
                           "linked_files": view.linked_files(entry.skill_dir) or None,
                           "readiness_status": "available"})
    return _render(entry, content, manifest, settings, ctx)


def skill_view(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """A skill's SKILL.md, or one file inside its directory. A repeat of a view this conversation
    already received unchanged returns a short stub; a successful view counts as a view and a use."""
    name, file_path = args.get("name", ""), args.get("file_path")
    try:
        result = _view(name, file_path, ctx)
    except OSError as e:
        return _error(str(e))
    parsed = json.loads(result)
    if not parsed.get("success") or ctx.state.curator == "preview":
        return result
    if (ctx.state.reviewed_skills is None
            and (stub := usage.repeat_view_stub(ctx.state, str(name), file_path, parsed, result)) is not None):
        return stub
    ctx.check_profile()
    usage.record_view(Path(ctx.home.path) / "skills", str(parsed.get("name") or name))
    return result
