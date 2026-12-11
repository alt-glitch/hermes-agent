"""What the agent can do: skills, toolsets, memory, slash commands, path completion, attachments,
voice.

Skills come from `hermes.tools.knowledge.skills` (the same catalog `skill_view` resolves names with); a skill
is switched off by listing it in `skills.disabled`, toolsets by `platform_toolsets.cli` (the
platform key the desktop and terminal UI share), both written through `ConfigStore`. Memory is
`memories/MEMORY.md` and `memories/USER.md` under the profile home, written under the same
`<file>.lock` the memory tool takes.
"""

import base64
import binascii
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core import fs
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import Attachment, Command, ModelChoice, RequestId, SessionId, Skill, Toolset

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.tools.knowledge.skills import Catalog, SkillEntry, SkillSettings

# The toolsets the settings screen offers, with the labels `hermes tools` shows (emoji dropped).
TOOLSET_LABELS = {
    "web": "Web Search & Scraping", "browser": "Browser Automation", "terminal": "Terminal & Processes",
    "file": "File Operations", "code_execution": "Code Execution", "vision": "Vision / Image Analysis",
    "image_gen": "Image Generation", "tts": "Text-to-Speech", "skills": "Skills", "todo": "Task Planning",
    "memory": "Memory", "session_search": "Session Search", "connections": "Connections",
    "clarify": "Clarifying Questions", "delegation": "Task Delegation", "cronjob": "Cron Jobs",
    "computer_use": "Computer Use (macOS/Windows/Linux)",
}
# Every checklist row `main` offers, recorded beside a saved list so a toolset shipped later is
# told apart from one the user switched off.
_KNOWN_BUILTIN = (
    "browser", "clarify", "code_execution", "computer_use", "connections", "context_engine", "cronjob",
    "delegation", "discord", "discord_admin", "file", "image_gen", "kanban", "memory", "session_search", "skills",
    "stt", "terminal", "todo", "tts", "video", "video_gen", "vision", "web", "x_search")
_PLATFORM = "cli"
# Each memory.set target's file: the notes under `memories/`, SOUL.md at the home's top, where the
# prompt's identity slot reads it.
_MEMORY_FILES: dict[str, tuple[str, ...]] = {
    "memory": ("memories", "MEMORY.md"), "user": ("memories", "USER.md"), "soul": ("SOUL.md",)}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SKILLS_LIST)(skills_list)
    handlers.add(m.SKILLS_VIEW)(skills_view)
    handlers.add(m.SKILLS_ENABLE)(skills_enable)
    handlers.add(m.TOOLS_LIST)(tools_list)
    handlers.add(m.TOOLS_ENABLE)(tools_enable)
    handlers.add(m.MEMORY_GET)(memory_get)
    handlers.add(m.MEMORY_SET)(memory_set)
    handlers.add(m.COMMANDS_LIST)(commands_list)
    handlers.add(m.COMMANDS_RUN)(commands_run)
    handlers.add(m.FILES_COMPLETE)(files_complete)
    handlers.add(m.ATTACHMENTS_PUT)(attachments_put)
    handlers.add(m.ATTACHMENTS_ADD_PATH)(attachments_add_path)
    handlers.add(m.VOICE_TRANSCRIBE)(voice_transcribe)
    handlers.add(m.VOICE_SPEAK)(voice_speak)


# Skills.


def skill_catalog(home: Home) -> tuple[SkillSettings, Catalog]:
    """The home's skills (the bundled ones were synced in when the server first used the agent
    stack, `_app.Modules`)."""
    from hermes.core.config.store import ConfigStore
    from hermes.tools.knowledge.skills import SkillSettings, load_catalog

    environ = config_files.environ(home)
    config = ConfigStore(home.path).load(lookup=environ.get)
    settings = SkillSettings.parse(home, config, environ)
    return settings, load_catalog(settings)


def skills_list(call: Call[Services], params: m.Empty) -> m.Skills:
    settings, catalog = skill_catalog(call.services.home)
    bundled = _bundled(settings)
    return m.Skills(skills=tuple(_skill(entry, settings, bundled) for entry in catalog.loadable()))


def skills_view(call: Call[Services], params: m.SkillRef) -> m.SkillDocument:
    _settings, catalog = skill_catalog(call.services.home)
    entry = _lookup(catalog, params.name)
    return m.SkillDocument(name=entry.load_name or entry.name, content=fs.read_text_tolerant(entry.path))


def skills_enable(call: Call[Services], params: m.EnableSkill) -> Skill:
    from hermes.tools.knowledge.skills import ESSENTIAL_SKILLS, string_list

    home = call.services.home
    _settings, catalog = skill_catalog(home)
    entry = _lookup(catalog, params.name)
    if not params.enabled and entry.name in ESSENTIAL_SKILLS:
        raise Fail("invalid_params", f"{entry.name} is the agent's own manual and cannot be turned off", path="$.name")
    names = {entry.name, entry.load_name or entry.name}

    def change(doc: Document) -> None:
        current = [name.strip() for name in string_list(doc.get(("skills", "disabled"))) if name.strip()]
        updated = set(current) - names if params.enabled else set(current) | {entry.name}
        if updated != set(current):
            doc.set(("skills", "disabled"), sorted(updated))

    config_files.write(home, change)
    config_files.changed(call.services, "skills.disabled")
    settings, catalog = skill_catalog(home)
    return _skill(_lookup(catalog, params.name), settings, _bundled(settings))


def _lookup(catalog: Catalog, name: str) -> SkillEntry:
    from hermes.tools.knowledge.skills import Ambiguous

    found = catalog.lookup(name.strip())
    if found is None:
        raise Fail("not_found", f"no skill named {name!r}", path="$.name")
    if isinstance(found, Ambiguous):
        raise Fail("conflict", f"several skills are named {name!r}; use one of {', '.join(found.load_names)}",
                   path="$.name")
    return found


def _skill(entry: SkillEntry, settings: SkillSettings, bundled: frozenset[str]) -> Skill:
    from hermes.tools.knowledge.skills import TIER_LOCAL

    record = entry.record
    return Skill(name=entry.load_name or entry.name, category=entry.list_category or "",
                 description=record.index_description() or record.summary,
                 enabled=not entry.is_disabled(settings.disabled_for(None)),
                 source="bundled" if entry.root.tier == TIER_LOCAL and entry.name in bundled else "user",
                 available=entry.offerable(settings))


def _bundled(settings: SkillSettings) -> frozenset[str]:
    from hermes.tools.knowledge.skills.sync import MANIFEST, read_manifest_file

    return frozenset(read_manifest_file(settings.local / MANIFEST))


# Toolsets.


def tools_list(call: Call[Services], params: m.Empty) -> m.Toolsets:
    from hermes.core.config.store import Config

    enabled = enabled_toolsets(Config(config_files.read(call.services.home).merged))
    return m.Toolsets(toolsets=tuple(_toolset(name, name in enabled) for name in TOOLSET_LABELS))


def tools_enable(call: Call[Services], params: m.EnableToolset) -> Toolset:
    from hermes.core.config import layers
    from hermes.core.config.store import Config
    from hermes.tools.knowledge.skills import string_list

    name = params.name.strip()
    if name not in TOOLSET_LABELS:
        raise Fail("not_found", f"no toolset named {params.name!r}", path="$.name")

    def change(doc: Document) -> None:
        enabled = enabled_toolsets(Config(layers.user_layer(doc.data))) & set(TOOLSET_LABELS)
        enabled = enabled | {name} if params.enabled else enabled - {name}
        drop = set(TOOLSET_LABELS) | set(_KNOWN_BUILTIN) | {"no_mcp", "all", "*"}
        kept = {entry for entry in string_list(doc.get(("platform_toolsets", _PLATFORM)))
                if entry not in drop and not entry.startswith("hermes-")}  # MCP server names stay
        doc.set(("platform_toolsets", _PLATFORM), sorted(enabled | kept))
        doc.set(("known_builtin_toolsets", _PLATFORM), list(_KNOWN_BUILTIN))
        disabled = string_list(doc.get(("agent", "disabled_toolsets")))
        if params.enabled and name in disabled:  # that global list is applied last; enabling here clears it
            doc.set(("agent", "disabled_toolsets"), [entry for entry in disabled if entry != name])

    snapshot = config_files.write(call.services.home, change)
    config_files.changed(call.services, f"platform_toolsets.{_PLATFORM}")
    return _toolset(name, name in enabled_toolsets(Config(snapshot.merged)))


def enabled_toolsets(config: Config) -> set[str]:
    """The toolsets new sessions of this platform get, as `hermes tools` reads them (no MCP defaults)."""
    from hermes.tools.toolsets import Table, platform_toolsets

    return set(platform_toolsets(Table.load(), config.data, _PLATFORM, include_default_mcp=False))


def _toolset(name: str, enabled: bool) -> Toolset:
    from hermes.tools.toolsets import Table

    row = Table.load().toolsets.get(name)
    return Toolset(name=name, description=TOOLSET_LABELS[name], enabled=enabled, tools=row.tools if row else ())


# Memory.


def memory_get(call: Call[Services], params: m.Empty) -> m.Memory:
    return _memory(call.services.home)


def memory_set(call: Call[Services], params: m.SetMemory) -> m.Memory:
    home = call.services.home
    *folder, name = _MEMORY_FILES[params.target]
    path = (home.mkdir(*folder) if folder else home.path) / name
    try:
        with fs.FileLock.beside(path):
            fs.atomic_write(path, params.content)
    except fs.LockTimeout:
        raise Fail("busy", "the agent is writing its memory; retry") from None
    return _memory(home)


def _memory(home: Home) -> m.Memory:
    def text(target: str) -> str:
        try:
            return fs.read_text_tolerant(home.path.joinpath(*_MEMORY_FILES[target]))
        except FileNotFoundError:
            return ""

    return m.Memory(memory=text("memory"), user=text("user"), soul=text("soul"))


# Files and attachments.


def files_complete(call: Call[Services], params: m.CompletePath) -> m.Completions:
    if params.cwd is not None and not (os.path.isabs(params.cwd) and os.path.isdir(params.cwd)):
        raise Fail("invalid_params", "cwd must be an existing absolute directory", path="$.cwd")
    base = params.cwd or _working_dir(call.services.home)
    return m.Completions(items=complete_path(params.prefix, base, max(1, min(params.limit, 500))))


def complete_path(prefix: str, base: str, limit: int) -> tuple[str, ...]:
    """Entries of the one directory *prefix* names that extend it, spelled as typed (a directory
    ends in "/"). Hidden entries only when the typed name starts with "."; lowercase text matches
    any case."""
    from hermes.core.paths import expand_user

    typed_dir, slash, partial = prefix.rpartition("/")
    shown = typed_dir + slash
    directory = os.path.join(base, expand_user(shown, os.environ) if shown else ".")
    fold = partial == partial.lower()
    try:
        with os.scandir(directory) as entries:
            names = sorted(((entry.name, _is_dir(entry)) for entry in entries), key=lambda item: item[0].lower())
    except OSError:
        return ()
    items = [shown + name + ("/" if is_dir else "") for name, is_dir in names
             if (name.lower() if fold else name).startswith(partial)
             and (partial.startswith(".") or not name.startswith("."))]
    return tuple(items[:limit])


def _is_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir()
    except OSError:
        return False


def _working_dir(home: Home) -> str:
    from hermes.core.config import layers
    from hermes.core.paths import TaskHome, effective_cwd, parse_cwd

    raw = layers.get(config_files.read(home).merged, "terminal", "cwd")
    try:
        cwd = parse_cwd(raw, TaskHome(str(Path.home())))
    except ValueError:
        return str(home.path)
    return effective_cwd(cwd, str(home.path))


def attachments_put(call: Call[Services], params: m.PutAttachment) -> Attachment:
    try:
        data = base64.b64decode(params.data, validate=True)
    except (binascii.Error, ValueError):
        raise Fail("invalid_params", "data is not base64", path="$.data") from None
    return call.services.attachments.put(params.name, params.mime, data)


def attachments_add_path(call: Call[Services], params: m.AttachPath) -> Attachment:
    return call.services.attachments.add_path(params.path)


# Voice.


# `main`'s desktop upload route (`hermes_cli/web_routers/audio.py`): the same checks, limit and suffixes.
_AUDIO_SUFFIX = {"audio/aac": ".aac", "audio/flac": ".flac", "audio/m4a": ".m4a", "audio/mp3": ".mp3",
                 "audio/mp4": ".mp4", "audio/mpeg": ".mp3", "audio/ogg": ".ogg", "audio/wav": ".wav",
                 "audio/wave": ".wav", "audio/webm": ".webm", "audio/x-m4a": ".m4a", "audio/x-wav": ".wav",
                 "video/webm": ".webm"}
_MAX_RECORDING = 25 * 1024 * 1024


def voice_transcribe(call: Call[Services], params: m.Transcribe) -> m.Transcription:
    """A recording to text through the profile's `stt.*` settings as they are now (the gateway's voice
    notes take the same path). Silence is an empty text, not an error: a voice loop listens again."""
    mime = params.mime.split(";", 1)[0].strip().lower()
    if not (mime.startswith("audio/") or mime == "video/webm"):
        raise Fail("invalid_params", "the recording must be audio", path="$.mime")
    try:
        audio = base64.b64decode(params.audio, validate=True)
    except (binascii.Error, ValueError):
        raise Fail("invalid_params", "audio is not base64", path="$.audio") from None
    if not audio:
        raise Fail("invalid_params", "the recording is empty", path="$.audio")
    if len(audio) > _MAX_RECORDING:
        raise Fail("invalid_params", f"a recording is at most {_MAX_RECORDING // 2**20} MiB", path="$.audio")
    from hermes.tools.media.stt import HomeSpeech, transcribe

    home = call.services.home
    folder = home.mkdir("cache", "voice")
    path = folder / f"rec-{os.urandom(8).hex()}{_AUDIO_SUFFIX.get(mime, '.webm')}"
    try:
        path.write_bytes(audio)
        heard = transcribe(path, HomeSpeech.of(home, config_files.environ(home)))
    finally:
        path.unlink(missing_ok=True)
    if heard.success:
        return m.Transcription(text=heard.transcript.strip())
    if heard.no_speech:
        return m.Transcription(text="")
    raise Fail("internal", heard.error or "transcription failed")


def voice_speak(call: Call[Services], params: m.Speak) -> m.Speech:
    raise Fail("unsupported", "text to speech is not available in this build of Hermes yet")


def skill_slug(name: str) -> str:
    """A skill's /command name (`Foo Bar` -> `foo-bar`), as `main` derives it."""
    return re.sub(r"-{2,}", "-", re.sub(r"[^a-z0-9-]", "", name.lower().replace(" ", "-").replace("_", "-"))).strip("-")


def skill_commands(home: Home) -> list[tuple[str, Any]]:
    """`(slug, entry)` for every skill a /command runs: loadable under its own name and switched on."""
    settings, catalog = skill_catalog(home)
    disabled = settings.disabled_for(None)
    return [(skill_slug(entry.name), entry) for entry in catalog.entries
            if entry.status == "unique" and not entry.is_disabled(disabled) and skill_slug(entry.name)]


# Slash commands: the shared registry (`hermes.slash`), bound in `slash`. Three run here because
# they change what this server publishes: /title and /branch (sessions.changed), /model.

_OWN = frozenset({"title", "branch", "model"})


def commands_list(call: Call[Services], params: m.Empty) -> m.Commands:
    from hermes.rpc.handlers import slash as _slash

    listed = _slash.listed(_strings(call.services.home)[0])
    known = {name for command in listed for name in (command.name, *command.aliases)}
    skills: dict[str, Command] = {}
    for slug, entry in skill_commands(call.services.home):
        if slug not in known:  # "git_helper" and "git-helper" share a slug: the first keeps it
            skills.setdefault(slug, Command(name=slug, description=entry.record.index_description(),
                                            category="Skills"))
    return m.Commands(commands=(*listed, *sorted(skills.values(), key=lambda command: command.name)))


def commands_run(call: Call[Services], params: m.RunCommand) -> m.CommandResult:
    from hermes.rpc.handlers import slash as _slash
    from hermes.slash import registry, split

    line = params.line.strip()
    if not line.startswith("/") or len(line) < 2:
        raise Fail("invalid_params", "a command starts with /", path="$.line")
    word, rest = split(line)
    command = registry().resolve(word)
    if command is not None and command.name in _slash.CLIENT:
        raise Fail("invalid_params", f"/{command.name} is drawn by the client, not run on the server", path="$.line")
    if command is not None and command.name in _OWN:
        match command.name:
            case "title":
                return _title(call, params.session, rest)
            case "branch":
                return _branch(call, params.session, params.request, rest)
            case _:
                return _model(call, params.session, rest)
    if command is None and any(slug == word.lower() for slug, _entry in skill_commands(call.services.home)):
        raise Fail("unsupported", f"/{word.lower()} loads a skill into a turn, which this build cannot do yet; ask "
                   "the agent to use the skill instead")
    strings, environ, config = _strings(call.services.home)
    return _slash.run(call, params, environ, config, strings)


def _strings(home: Home) -> tuple[Any, dict[str, str], dict[str, Any]]:
    """(strings in the profile's language, the environment a turn sees, the effective config)."""
    from hermes.core.config.store import ConfigStore, Unreadable
    from hermes.core.i18n import Strings

    environ = config_files.environ(home)
    try:
        config = ConfigStore(home.path).load(lookup=environ.get).to_dict()
    except Unreadable:
        config = {}
    return Strings.for_profile(home.path, config, environ), environ, config


def _session(session: SessionId | None, command: str) -> SessionId:
    if session is None:
        raise Fail("invalid_params", f"/{command} needs a session", path="$.session")
    return session


def _title(call: Call[Services], session: SessionId | None, rest: str) -> m.CommandResult:
    from hermes.rpc.handlers import sessions

    session = _session(session, "title")
    if not rest:
        title = sessions.get(call, m.SessionRef(session=session)).title
        return m.CommandResult(output=f"Title: **{title}**" if title else "This session has no title.")
    updated = sessions.update(call, m.UpdateSession(session=session, title=rest))
    return m.CommandResult(output=f"Session titled **{updated.title}**.")


def _branch(call: Call[Services], session: SessionId | None, request: RequestId, rest: str) -> m.CommandResult:
    import hashlib

    from hermes.rpc.handlers import sessions

    session = _session(session, "branch")
    # The new id follows from the request, so a retried /branch finds the branch it made.
    new = SessionId("branch_" + hashlib.sha256(f"{session}\0{request}".encode()).hexdigest()[:20])
    if call.services.catalog.get(new) is None:
        sessions.branch(call, m.BranchSession(session=session, request=request, new_session=new, title=rest or None))
    return m.CommandResult(output="Branched into a new session.", session=new)


def _model(call: Call[Services], session: SessionId | None, rest: str) -> m.CommandResult:
    from hermes.rpc.handlers import sessions, settings

    words = rest.split()
    persist = "--global" in words
    provider = words[words.index("--provider") + 1] if "--provider" in words[:-1] else None
    names = [w for i, w in enumerate(words) if not w.startswith("--") and (i == 0 or words[i - 1] != "--provider")]
    default = settings.models_list(call, m.Empty()).current
    current = sessions.get(call, m.SessionRef(session=session)) if session is not None else None
    if not names:
        model = current.model if current and current.model else default.model if default else None
        return m.CommandResult(output=f"Model: **{model}**" if model else "No model is set; pass one: /model NAME")
    provider = provider or (current.provider if current and current.provider else None) \
        or (default.provider if default else "custom")
    choice = ModelChoice(provider=provider, model=names[0])
    if persist or session is None:
        settings.models_set_default(call, m.SetDefaultModel(choice=choice))
    if session is not None:
        sessions.update(call, m.UpdateSession(session=session, model=choice))
    scope = "the default for new sessions" if persist or session is None else "this session's model"
    return m.CommandResult(output=f"**{choice.model}** ({choice.provider}) is now {scope}.")
