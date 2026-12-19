"""The slash commands skills and skill bundles add: `/<skill-slug>` for each skill this host can
offer, and `/<bundle-slug>` for each `<home>/skill-bundles/*.yaml` (a bundle wins a shared slug)."""

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config import yaml
from hermes.core.config.store import Config
from hermes.core.fs import read_regular_bytes
from hermes.core.offered import Scope
from hermes.plugins import profile_skill_dirs
from hermes.slash.registry import Surface, normalize, registry
from hermes.slash.reply import Call, Reply
from hermes.tools.knowledge.skills import Ambiguous, Catalog, SkillEntry, SkillSettings, load_catalog, preload

if TYPE_CHECKING:
    from hermes.slash.reply import Host
    from hermes.tools.registry.types import ToolContext

_SCAN_SKIP = frozenset({".git", ".github", ".hub", ".archive", ".locks"})


@dataclass(frozen=True, slots=True)
class SkillCommand:
    name: str
    description: str


@dataclass(frozen=True, slots=True)
class Bundle:
    name: str
    description: str
    skills: tuple[str, ...]
    path: Path
    instruction: str


def slug(name: str) -> str:
    """`Foo Bar` -> `foo-bar`: the /command a skill or bundle name registers as."""
    cleaned = re.sub(r"[^\w-]", "", name.lower().replace(" ", "-").replace("_", "-"))
    return re.sub(r"-{2,}", "-", cleaned).strip("-")


def _taken(name: str) -> bool:
    table, key = registry(), slug(name)
    return bool(key) and (table.resolve(key) is not None or table.replacement(key) is not None)


def collision_note(name: str) -> str | None:
    """Why a skill named *name* has no /command: a built-in (or retired) command holds its slug."""
    if not _taken(name):
        return None
    return f"slash command /{slug(name)} unavailable — name taken by built-in; use /skill {name}"


def _settings(host: Host, cwd: Path) -> SkillSettings:
    config = Config(host.config)
    plugins = profile_skill_dirs(host.home, config, host.environ, cwd) if host.surface is Surface.CLI else ()
    return SkillSettings.parse(host.home, config, host.environ, cwd=cwd, plugin_dirs=plugins)


def skill_commands(host: Host, cwd: Path | None = None) -> dict[str, SkillCommand]:
    """`/slug` -> the skill it loads: unique skills this host can offer in *cwd* (its own folder by default) and
    has not disabled, first name wins, a slug a built-in command holds is skipped."""
    settings = _settings(host, cwd or host.cwd)
    platform = (host.environ.get("HERMES_SESSION_PLATFORM", "gateway") if host.surface is Surface.GATEWAY else "cli")
    catalog = load_catalog(settings)
    commands = command_entries(settings, catalog, platform)
    offered = {key: SkillCommand(entry.name, _described(entry)) for key, entry in commands.items()}
    if selector := explicit_command(settings, catalog, platform):
        offered.setdefault("/skill", selector)
    return offered


def offered_view(host: Host, cwd: Path) -> tuple[Scope, dict[str, str]]:
    """(the scope `Offered` keeps it under, {name: description} of the skill commands *host* offers in *cwd*)."""
    platform = (host.environ.get("HERMES_SESSION_PLATFORM", "gateway") if host.surface is Surface.GATEWAY else "cli")
    return view(_settings(host, cwd), platform)


def view(settings: SkillSettings, platform: str) -> tuple[Scope, dict[str, str]]:
    """(the scope `Offered` keeps it under, {name: description} of the skill commands *settings* give
    *platform*): what a surface records when it offers its commands (a menu, `commands.list`)."""
    return scope(settings, platform), described(command_entries(settings, load_catalog(settings), platform))


def scope(settings: SkillSettings, platform: str) -> Scope:
    """Where a view of the skill commands holds: *platform* and the project skill folders *settings* add."""
    return platform, tuple(str(folder) for folder in settings.project_dirs)


def described(commands: Mapping[str, SkillEntry]) -> dict[str, str]:
    """{name: description} of *commands* (`command_entries`): what `/reload skills` compares (`main`'s
    `command_snapshot`)."""
    return {key[1:]: _described(entry) for key, entry in commands.items()}


def _described(entry: SkillEntry) -> str:
    return entry.record.description or entry.record.summary[:80] or f"Invoke the {entry.name} skill"


def _available(entry: SkillEntry, settings: SkillSettings, disabled: frozenset[str]) -> bool:
    return (entry.load_name is not None and not _SCAN_SKIP.intersection(entry.path.parts)
            and not entry.is_disabled(disabled) and entry.offerable(settings))


def explicit_command(settings: SkillSettings, catalog: Catalog, platform: str) -> SkillCommand | None:
    """Expose the escape hatch when an enabled skill cannot claim its own command."""
    disabled = settings.disabled_for(platform)
    for entry in catalog.entries:
        if (entry.status == "ambiguous" or _taken(entry.name)) and _available(entry, settings, disabled):
            return SkillCommand("skill", "Use /skill NAME or /skill category/name to select an exact skill.")
    return None


class _Invalid(ValueError):
    """A recognized selector needs a different skill name."""


class _Unknown(ValueError):
    """No command is available in this profile."""


def _select(settings: SkillSettings, catalog: Catalog, platform: str, name: str) -> SkillEntry:
    if not name:
        raise _Invalid("Use /skill NAME or /skill category/name followed by your instructions.")
    disabled = settings.disabled_for(platform)
    chosen = preload.resolve(catalog, name)
    if isinstance(chosen, Ambiguous):
        paths = sorted(e.load_name for e in chosen.entries if e.load_name and _available(e, settings, disabled))
        if paths:
            raise _Invalid("Ambiguous skill. Use an exact path: " + ", ".join(paths))
    if isinstance(chosen, SkillEntry) and _available(chosen, settings, disabled):
        return chosen
    raise _Invalid("This skill is unavailable in this profile. Check enabled skills.")


@dataclass(frozen=True, slots=True)
class ChatSkill:
    """Every additional command a sender must be allowed to run before this turn is queued."""

    revision: str = ""
    also: tuple[str, ...] = ()
    admin_only: bool = False
    problem: str = ""


def chat_command(host: Host, platform: str, key: str, args: str) -> ChatSkill | None:
    """Check the same selection the turn will load, without rendering or recording a use."""
    settings = _settings(host, host.cwd)
    tokens = [key, *args.split(maxsplit=4)]
    try:
        selected = _resolve(settings, platform, tokens)
        revision, _ = selected.snapshot()
    except _Unknown:
        return None
    except _Invalid as error:
        return ChatSkill(admin_only=True, problem=str(error))
    except OSError:
        return ChatSkill(admin_only=True, problem="This skill could not be read.")
    return ChatSkill(revision, selected.also, selected.admin_only)


def command_entries(settings: SkillSettings, catalog: Catalog, platform: str) -> dict[str, SkillEntry]:
    """Bind each /command to one concrete file for both completion and execution."""
    disabled = settings.disabled_for(platform)
    found: dict[str, SkillEntry] = {}
    seen: set[str] = set()
    for entry in catalog.entries:
        if entry.status != "unique" or not _available(entry, settings, disabled):
            continue
        name = entry.name
        if name in seen:
            continue
        seen.add(name)
        key = slug(name.replace(":", "-") if entry.root.plugin else name)
        if not key or _taken(key) or f"/{key}" in found:
            continue
        found[f"/{key}"] = entry
    return found


def collision_notes(host: Host) -> list[str]:
    """The note for every skill a built-in command shadows."""
    settings = _settings(host, host.cwd)
    names = sorted({entry.name for entry in load_catalog(settings).entries})
    return [note for name in names if (note := collision_note(name))]


def bundle_folder(home: Path, environ: Mapping[str, str]) -> Path:
    override = environ.get("HERMES_BUNDLES_DIR")
    return Path(override).expanduser() if override else home / "skill-bundles"


def bundles(home: Path, environ: Mapping[str, str]) -> dict[str, Bundle]:
    """`/slug` -> bundle, from `<home>/skill-bundles/*.yaml` then `*.yml`; a broken file is skipped."""
    folder = bundle_folder(home, environ)
    if not folder.is_dir():
        return {}
    found: dict[str, Bundle] = {}
    for path in [*sorted(folder.glob("*.yaml")), *sorted(folder.glob("*.yml"))]:
        bundle = _bundle(path)
        if bundle is not None and (key := f"/{slug(bundle.name)}") not in found:
            found[key] = bundle
    return found


def _bundle(path: Path) -> Bundle | None:
    try:
        data = yaml.parse(read_regular_bytes(path).decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None
    name = str(data.get("name") or path.stem).strip()
    raw = data.get("skills") or []
    skills = tuple(str(s).strip() for s in raw if str(s).strip()) if isinstance(raw, list) else ()
    if not name or not skills or not slug(name):
        return None
    description = str(data.get("description") or "").strip() or f"Load {len(skills)} skills as a bundle"
    return Bundle(name, description, skills, path, str(data.get("instruction") or "").strip())


def bundle_commands(home: Path, environ: Mapping[str, str]) -> dict[str, Bundle]:
    """The registry and retired names win even when a bundle has the same slug."""
    return {key: b for key, b in bundles(home, environ).items() if not _taken(key)}


def list_bundles(call: Call[Host]) -> Reply:
    folder = bundle_folder(call.host.home.path, call.host.environ)
    found = bundles(call.host.home.path, call.host.environ)
    if not found:
        return Reply.indented("No skill bundles installed.",
                              "Create one with hermes bundles create <name> --skill skill1 --skill skill2",
                              f"Bundles directory: {folder}")
    rows = [f"{key} - {bundle.description} ({len(bundle.skills)} skills)"
            + (" (command unavailable)" if _taken(key) else "") for key, bundle in sorted(found.items())]
    return Reply.indented(f"Skill Bundles ({len(found)})", *rows, "Invoke a bundle with /<name> [instructions].")


def _stack(tokens: list[str], commands: Mapping[str, SkillEntry]) -> list[SkillEntry]:
    """An absolute path or a repeated key starts the user's instruction, even if skills follow it."""
    entries: list[SkillEntry] = []
    for token in tokens[:5]:
        if not token.startswith("/") or token.startswith("//"):
            break
        entry = commands.get("/" + normalize(token))
        if entry is None or entry in entries:
            break
        entries.append(entry)
    return entries


@dataclass(frozen=True, slots=True)
class _Selection:
    entries: tuple[SkillEntry, ...]
    bundle: Bundle | None = None
    missing: tuple[str, ...] = ()
    disabled: tuple[str, ...] = ()
    also: tuple[str, ...] = ()
    admin_only: bool = False

    def snapshot(self) -> tuple[str, list[str]]:
        """Only the digest travels with the queue. Render the exact verified bytes on dispatch."""
        documents = [preload.snapshot(entry) for entry in self.entries]
        targets = [(entry.name, entry.load_name, revision)
                   for entry, (_, revision) in zip(self.entries, documents, strict=True)]
        bundle = self.bundle
        operation = ((str(bundle.path.resolve()), bundle.name, bundle.instruction, bundle.skills) if bundle else None)
        encoded = json.dumps([operation, targets, self.also, self.admin_only, self.disabled, self.missing])
        return hashlib.sha256(encoded.encode()).hexdigest(), [text for text, _ in documents]


def _resolve(settings: SkillSettings, platform: str, tokens: list[str]) -> _Selection:
    catalog = load_catalog(settings)
    key = "/" + normalize(tokens[0])
    if bundle := bundle_commands(settings.home, settings.environ).get(key):
        missing: list[str] = []
        disabled: list[str] = []
        entries: list[SkillEntry] = []
        off = settings.disabled_for(platform)
        for name in bundle.skills:
            found = preload.resolve(catalog, name)
            if not isinstance(found, SkillEntry) or not found.offerable(settings):
                missing.append(name)
            elif found.is_disabled(off) or name in off:
                disabled.append(name)
            elif found not in entries:
                entries.append(found)
        return _Selection(tuple(entries), bundle, tuple(missing), tuple(disabled))
    commands = command_entries(settings, catalog, platform)
    if stack := _stack(tokens, commands):
        return _Selection(tuple(stack), also=tuple(normalize(token) for token in tokens[1:len(stack)]))
    if key != "/skill" or not explicit_command(settings, catalog, platform):
        raise _Unknown(f"{key} is unavailable in this profile. Check enabled skills.")
    entry = _select(settings, catalog, platform, tokens[1] if len(tokens) > 1 else "")
    # A built-in permission (/help in particular) cannot grant access to a namesake skill.
    for command, candidate in commands.items():
        if candidate is entry:
            return _Selection((entry,), also=(command[1:],))
    return _Selection((entry,), admin_only=True)


def _selection(line: str, ctx: ToolContext) -> tuple[SkillSettings, str, _Selection]:
    platform = "cli" if ctx.platform in {"cli", "desktop", "tui"} else ctx.platform
    settings = SkillSettings.parse(ctx.home, ctx.config, ctx.environ, cwd=ctx.cwd,
                                   plugin_dirs=ctx.plugin_skills if platform == "cli" else ())
    tokens = line.split(maxsplit=5)
    if not tokens:
        raise ValueError("A skill needs a /command.")
    key = "/" + normalize(tokens[0])
    return settings, key, _resolve(settings, platform, tokens)


def skill_revision(line: str, ctx: ToolContext) -> str:
    """Check identity before queuing or rewinding without running or counting a skill."""
    _, _, selected = _selection(line, ctx)
    revision, _ = selected.snapshot()
    return revision


def invocation(line: str, ctx: ToolContext, *, revision: str = "", replay: str | None = None) -> str:
    """Expand a single skill command for a client that needs only the model's context."""
    return load_invocation(line, ctx, revision=revision, replay=replay)[0]


def load_invocation(line: str, ctx: ToolContext, *, revision: str = "", replay: str | None = None) -> tuple[str, str]:
    """Return the expanded context and the identity of the source that produced it."""
    settings, key, selected = _selection(line, ctx)
    actual, documents = selected.snapshot()
    if revision:
        if actual != revision:
            raise ValueError("The selected skills changed while queued.")
        if replay is not None:
            # The prior grant covered these exact bytes. Never execute inline shell a second time.
            return replay, actual
    elif ctx.platform not in {"cli", "desktop", "tui"} and (selected.also or selected.admin_only):
        # Older chats never authorized multiple commands independently or an explicit selector.
        raise ValueError("Resend this skill selection to confirm its permissions.")
    intro: list[str] = []
    if bundle := selected.bundle:
        intro.append(f'[The user invoked the "{bundle.name}" skill bundle.]')
        if bundle.instruction:
            intro.append(bundle.instruction)
    missing = list(selected.missing)
    disabled = selected.disabled
    blocks: list[str] = []
    for index, entry in enumerate(selected.entries):
        heading = f'[The user invoked the "{entry.name}" skill. Follow its instructions.]'
        try:
            block = preload.render_block(entry, settings, ctx, heading, raw=documents[index])
        except (OSError, ValueError):
            block = ""
        if block:
            blocks.append(block)
        else:
            missing.append(entry.name)
    if not blocks:
        raise ValueError(f"{key} is unavailable in this profile. Check enabled skills.")
    if missing:
        intro.append(f"Missing skills (skipped): {', '.join(missing)}")
    if disabled:
        intro.append(f"Disabled skills (skipped): {', '.join(disabled)}")
    return "\n\n".join([*intro, *blocks]), actual
