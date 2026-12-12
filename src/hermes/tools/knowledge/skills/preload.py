"""Session skill guidance. Resolve identifiers against this profile once, before reading any skill bodies."""

import logging
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.views import SkillsSection
from hermes.core.text import sanitize_display_text
from hermes.tools.knowledge.skills import usage, view, writes
from hermes.tools.knowledge.skills.catalog import Ambiguous, Catalog, SkillEntry, load_catalog
from hermes.tools.knowledge.skills.manifest import ManifestError, parse_manifest
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.registry.types import ToolContext

log = logging.getLogger(__name__)


class Unavailable(ValueError):
    """An explicit --skills request cannot be fulfilled before the first model request."""


def resolve(catalog: Catalog, raw: str) -> SkillEntry | Ambiguous | None:
    name = raw.strip()
    if name.startswith("plugin:") and name.count(":") == 2:
        name = name.removeprefix("plugin:")
    if view.lookup_path_error(name):
        return None
    return catalog.lookup(name) or (catalog.lookup(name.replace(":", "/", 1)) if ":" in name else None)


def _message(raw: str, found: SkillEntry | Ambiguous | None) -> str:
    name = " ".join(sanitize_display_text(raw).split())
    if isinstance(found, Ambiguous):
        choices = ", ".join(found.load_names)
        return f"Ambiguous skill name {name}: use one of {choices}"
    return f"Unknown or disabled skill: {name}"


@dataclass(frozen=True, slots=True)
class Selection:
    settings: SkillSettings
    automatic: tuple[SkillEntry, ...]
    requested: tuple[SkillEntry, ...]

    @classmethod
    def read(cls, ctx: ToolContext, names: tuple[str, ...], *, automatic: bool) -> Selection:
        settings = SkillSettings.parse(ctx.home, ctx.config, ctx.environ, cwd=ctx.cwd, plugin_dirs=ctx.plugin_skills)
        catalog = load_catalog(settings)
        disabled = settings.disabled_for(ctx.platform)
        chosen: list[SkillEntry] = []
        requested: list[SkillEntry] = []
        errors: list[str] = []
        if automatic:
            for raw in ctx.config.view(SkillsSection).auto_load:
                if not isinstance(raw, str) or not raw.strip():
                    continue
                found = resolve(catalog, raw)
                if isinstance(found, SkillEntry) and found.offerable(settings) and not found.is_disabled(disabled):
                    chosen.append(found)
                else:
                    log.warning("skills.auto_load: %s", _message(raw, found))
        for name in names:
            found = resolve(catalog, name)
            if isinstance(found, SkillEntry) and found.offerable(settings) and not found.is_disabled(disabled):
                requested.append(found)
            else:
                errors.append(_message(name, found))
        if names and not requested:
            raise Unavailable("--skills: " + "; ".join(errors))
        for error in errors:
            log.warning("--skills: %s. Continuing with the remaining skills.", error)
        return cls(settings, tuple(chosen), tuple(requested))

    def render(self, ctx: ToolContext, *, automatic: bool) -> str:
        """Deduplicate aliases before preprocessing, especially inline shell and usage tracking."""
        blocks: dict[Path, str] = {}
        auto = self.automatic if automatic else ()
        for entry in (*auto, *self.requested):
            if entry.path in blocks:
                continue
            heading = (f'The "{entry.name}" skill is auto-loaded via config (skills.auto_load).' if entry in auto
                       else f'The user launched this CLI session with the "{entry.name}" skill preloaded.')
            note = (f"[IMPORTANT: {heading} Treat its instructions as active guidance for the duration of this "
                    "session unless the user overrides them.]")
            try:
                block = render_block(entry, self.settings, ctx, note)
            except (OSError, ValueError):
                log.warning("Could not load skill %s.", entry.name)
                continue
            if block:
                blocks[entry.path] = block
        if self.requested and not any(entry.path in blocks for entry in self.requested):
            raise Unavailable("--skills: no requested skill could be read.")
        return "\n\n".join(blocks.values())


def snapshot(entry: SkillEntry) -> tuple[str, str]:
    """Read exactly the text reviewed for queued invocation and its location-bound revision."""
    text, revision = writes.document(entry.path, errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n"), revision


def render_block(entry: SkillEntry, settings: SkillSettings, ctx: ToolContext, heading: str,
                 *, raw: str | None = None) -> str:
    """One loaded skill's guidance and supporting resources, for a session or a single turn."""
    if raw is None:
        raw = view.read_text(entry.path)
    manifest = parse_manifest(raw, lenient=True)
    if isinstance(manifest, ManifestError):
        return ""
    folder = entry.skill_dir
    content = view.preprocess(raw, folder, ctx.session_id, settings)
    parts = [heading, "", content.strip(), "", f"[Skill directory: {folder}]",
             "Resolve relative paths in this skill against that directory."]
    _, extras = view.readiness(manifest.frontmatter, settings, ctx)
    if note := extras.get("gateway_setup_hint") or extras.get("setup_note"):
        parts.extend(("", f"[Skill setup note: {note}]"))
    files = [path for group in view.linked_files(folder).values() for path in group]
    if files:
        parts.extend(("", "[This skill has supporting files (paths relative to the skill directory above):]",
                      *(f"- {name}" for name in sorted(files)), "",
                      f'Load these with skill_view(name="{entry.load_name}", file_path="<path>").'))
    usage.record_view(settings.local, entry.name)
    return "\n".join(parts)
