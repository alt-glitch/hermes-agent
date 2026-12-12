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
import hashlib
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core import fs
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, dictation, voice, wake
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import Attachment, Command, ModelChoice, RequestId, SessionId, Skill, Toolset

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.tools.knowledge.skills import Catalog, SkillEntry, SkillSettings
    from hermes.tools.media.stt import HomeSpeech
    from hermes.tools.toolsets import Facts, Table

_MEMORY_FILES = {"memory": "MEMORY.md", "user": "USER.md"}


def register(handlers: Handlers[Services]) -> None:
    from hermes.rpc.handlers import mcp, skill_hub

    mcp.register(handlers)
    skill_hub.register(handlers)
    handlers.add(m.SKILLS_LIST)(skills_list)
    handlers.add(m.SKILLS_VIEW)(skills_view)
    handlers.add(m.SKILLS_EDIT)(skills_edit)
    handlers.add(m.SKILLS_LOCK)(skills_lock)
    handlers.add(m.SKILLS_ENABLE)(skills_enable)
    handlers.add(m.SKILLS_SET_ENABLED)(skills_set_enabled)
    handlers.add(m.TOOLS_LIST)(tools_list)
    handlers.add(m.TOOLS_ENABLE)(tools_enable)
    handlers.add(m.TOOLS_SET_ENABLED)(tools_set_enabled)
    handlers.add(m.MEMORY_GET)(memory_get)
    handlers.add(m.MEMORY_SET)(memory_set)
    handlers.add(m.COMMANDS_LIST)(commands_list)
    handlers.add(m.COMMANDS_RUN)(commands_run)
    handlers.add(m.FILES_COMPLETE)(files_complete)
    handlers.add(m.ATTACHMENTS_PUT)(attachments_put)
    handlers.add(m.ATTACHMENTS_ADD_PATH)(attachments_add_path)
    handlers.add(m.VOICE_TRANSCRIBE)(voice_transcribe)
    handlers.add(m.VOICE_STREAM)(dictation.control)
    handlers.add(m.VOICE_SPEAK)(voice_speak)
    handlers.add(m.VOICE_RENDER)(voice.render)
    handlers.add(m.VOICE_LIVE_STATUS)(voice.status)
    handlers.add(m.VOICE_LIVE_SESSION)(voice.session)
    handlers.add(m.WAKE_CONTROL)(wake.control)


# Skills.


def skill_catalog(home: Home, *, cwd: Path | None = None) -> tuple[SkillSettings, Catalog]:
    """The home's skills (the bundled ones were synced in when the server first used the agent
    stack, `_app.Modules`)."""
    from hermes.core.config.store import ConfigStore
    from hermes.plugins import profile_skill_dirs
    from hermes.tools.knowledge.skills import SkillSettings, load_catalog

    environ = config_files.environ(home)
    config = ConfigStore(home.path).load(lookup=environ.get)
    settings = SkillSettings.parse(home, config, environ, cwd=cwd,
                                   plugin_dirs=profile_skill_dirs(home, config, environ, cwd))
    return settings, load_catalog(settings)


def skills_list(call: Call[Services], params: m.Empty) -> m.Skills:
    settings, catalog = skill_catalog(call.services.home)
    source = _sources(settings)
    keys = {entry.path: key for key, entry in _commands(settings, catalog).items()}
    return m.Skills(skills=tuple(_skill(entry, settings, *source, keys.get(entry.path))
                                 for entry in catalog.loadable()))


def _skill_document(settings: SkillSettings, entry: SkillEntry) -> m.SkillDocument:
    from hermes.tools.knowledge.skills import manage

    content, revision = manage.document(entry.path)
    if entry.root.plugin:
        return m.SkillDocument(name=entry.name, content=content, revision=revision, locked=True)
    try:
        locked = manage.is_locked(settings, entry.skill_dir.name)
    except (OSError, ValueError):
        raise Fail("internal", "Cannot read skill locks. Check skills/.usage.json.") from None
    return m.SkillDocument(name=entry.load_name or entry.name, content=content, revision=revision, locked=locked)


def skills_view(call: Call[Services], params: m.SkillRef) -> m.SkillDocument:
    settings, catalog = skill_catalog(call.services.home)
    return _skill_document(settings, _lookup(catalog, params.name))


def skills_edit(call: Call[Services], params: m.EditSkill) -> m.SkillDocument:
    from hermes.tools.knowledge.skills import manage

    home = call.services.home
    settings, catalog = skill_catalog(home)
    entry = _lookup(catalog, params.name)
    if entry.root.plugin:
        raise Fail("invalid_params", "Plugin skills are read-only.", path="$.name")
    try:
        manage.edit_document(home, settings, entry, params.revision, params.content)
    except manage.Changed:
        raise Fail("conflict", "The skill changed while you were editing. Reopen the latest version.") from None
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.content") from None
    config_files.changed(call.services, "skills")
    return _skill_document(settings, entry)


def skills_lock(call: Call[Services], params: m.LockSkill) -> m.SkillDocument:
    from hermes.tools.knowledge.skills import manage

    settings, catalog = skill_catalog(call.services.home)
    entry = _lookup(catalog, params.name)
    if entry.root.plugin:
        raise Fail("invalid_params", "Plugin skills are read-only.", path="$.name")
    try:
        manage.set_locked(settings, entry.skill_dir.name, params.locked)
    except (OSError, ValueError):
        raise Fail("internal", "Cannot update skill locks. Check skills/.usage.json.") from None
    config_files.changed(call.services, "skills")
    return _skill_document(settings, entry)


def _switch_skills(call: Call[Services], names: tuple[str, ...], enabled: bool) -> tuple[str, ...]:
    from hermes.tools.knowledge.skills import ESSENTIAL_SKILLS, string_list

    _, catalog = skill_catalog(call.services.home)
    entries = [_lookup(catalog, name) for name in names]
    load_names = tuple(entry.load_name or entry.name for entry in entries)
    if not enabled and any(entry.name in ESSENTIAL_SKILLS for entry in entries):
        raise Fail("invalid_params", "The agent's own manual cannot be turned off.", path="$.names")

    def change(doc: Document) -> None:
        current = {name.strip() for name in string_list(doc.get(("skills", "disabled"))) if name.strip()}
        updated = current.difference(load_names, (e.name for e in entries)) if enabled else current.union(load_names)
        if updated != current:
            doc.set(("skills", "disabled"), sorted(updated))

    config_files.write(call.services.home, change)
    config_files.changed(call.services, "skills.disabled")
    return load_names


def skills_set_enabled(call: Call[Services], params: m.CapabilitySwitches) -> m.Skills:
    _switch_skills(call, params.names, params.enabled)
    return skills_list(call, m.Empty())


def skills_enable(call: Call[Services], params: m.EnableSkill) -> Skill:
    name, = _switch_skills(call, (params.name,), params.enabled)
    settings, catalog = skill_catalog(call.services.home)
    entry = _lookup(catalog, name)
    command = next((key for key, item in _commands(settings, catalog).items() if item == entry), None)
    return _skill(entry, settings, *_sources(settings), command)


def _lookup(catalog: Catalog, name: str) -> SkillEntry:
    from hermes.tools.knowledge.skills import Ambiguous

    found = catalog.lookup(name.strip())
    if found is None:
        raise Fail("not_found", f"no skill named {name!r}", path="$.name")
    if isinstance(found, Ambiguous):
        raise Fail("conflict", f"several skills are named {name!r}; use one of {', '.join(found.load_names)}",
                   path="$.name")
    return found


type Activity = dict[str, tuple[int, bool]] | None


def _skill(entry: SkillEntry, settings: SkillSettings, bundled: frozenset[str], installed: frozenset[str],
           activity: Activity, command: str | None) -> Skill:
    from hermes.tools.knowledge.skills import ESSENTIAL_SKILLS, TIER_EXTERNAL, TIER_LOCAL

    record = entry.record
    local = entry.root.tier == TIER_LOCAL
    name = entry.load_name or entry.name
    directory = name if entry.root.plugin else entry.skill_dir.name
    count = None if activity is None else activity.get(name, activity.get(directory, (0, False)))[0]
    locked = bool(entry.root.plugin) or (activity is not None and activity.get(directory, (0, False))[1])
    return Skill(name=name, category=entry.list_category or "",
                 description=record.index_description() or record.summary,
                 enabled=not entry.is_disabled(settings.disabled_for(None)),
                 source="plugin" if entry.root.plugin else
                 "hub" if local and entry.rel in installed else "bundled" if local and entry.name in bundled
                 else "external" if entry.root.tier == TIER_EXTERNAL else "user",
                 available=entry.offerable(settings), command=command, usage=count, locked=locked,
                 essential=entry.name in ESSENTIAL_SKILLS)


def _sources(settings: SkillSettings) -> tuple[frozenset[str], frozenset[str], Activity]:
    from hermes.tools.knowledge.skills import hub, manage
    from hermes.tools.knowledge.skills.sync import MANIFEST, read_manifest_file

    try:
        installed = frozenset(str(r.get("install_path", "")) for r in hub.installed(settings.local).values())
    except (OSError, ValueError):
        # The Hub shows the lock error. The remaining skills stay usable.
        installed = frozenset()
    return frozenset(read_manifest_file(settings.local / MANIFEST)), installed, manage.activity(settings)


# Toolsets.


def _platform(table: Table, name: str) -> str:
    return "cli" if table.allowed(name, "cli") else min(table.restrictions[name])


def _toolsets(table: Table, config: dict[str, Any], facts: Facts) -> tuple[Toolset, ...]:
    from hermes.core.config.layers import get
    from hermes.core.scalars import parse_bool
    from hermes.tools.toolsets import platform_toolsets, rows

    checklist = rows(table)
    active = {platform: platform_toolsets(table, config, platform, facts, include_default_mcp=False)
              for platform in {_platform(table, key) for key, _, _ in checklist}}
    result = []
    for name, label, _ in checklist:
        enabled = (parse_bool(get(config, name, "enabled"), True) if name in table.config_only
                   else name in active[_platform(table, name)])
        # The CLI checklist has a leading icon. Keep the text and authored tool order in the GUI.
        title = label.partition(" ")[2].lstrip() if not label[0].isalnum() else label
        row = table.toolsets.get(name)
        tools = row.tools if row and not row.includes else tuple(sorted(table.resolve(name)))
        result.append(Toolset(name=name, description=title, enabled=enabled, tools=tools))
    return tuple(result)


def tools_list(call: Call[Services], params: m.Empty) -> m.Toolsets:
    from hermes.tools.toolsets import Facts, Table

    home = call.services.home
    facts = Facts.read(home.path, config_files.environ(home))
    return m.Toolsets(toolsets=_toolsets(Table.load(), config_files.read(home).merged, facts))


def tools_enable(call: Call[Services], params: m.EnableToolset) -> Toolset:
    batch = m.CapabilitySwitches(names=(params.name,), enabled=params.enabled)
    return next(row for row in tools_set_enabled(call, batch).toolsets if row.name == params.name.strip())


def tools_set_enabled(call: Call[Services], params: m.CapabilitySwitches) -> m.Toolsets:
    from hermes.core.config import layers
    from hermes.tools.toolsets import Facts, Table, platform_toolsets
    from hermes.tools.toolsets.commands import save_platform

    table = Table.load()
    platforms: dict[str, set[str]] = {}
    standalone = set()
    for raw in params.names:
        name = raw.strip()
        if name not in table.configurable_keys | table.plugin_keys:
            raise Fail("not_found", f"no toolset named {raw!r}", path="$.names")
        if name in table.config_only:
            standalone.add(name)
        else:
            platforms.setdefault(_platform(table, name), set()).add(name)
    home = call.services.home
    facts = Facts.read(home.path, config_files.environ(home))

    def change(doc: Document) -> None:
        for name in sorted(standalone):
            if isinstance(doc.get((name,)), dict):
                doc.set((name, "enabled"), params.enabled)
            else:
                doc.set((name,), {"enabled": params.enabled})
        for platform, names in platforms.items():
            config = layers.user_layer(doc.data)
            enabled = platform_toolsets(table, config, platform, facts, include_default_mcp=False)
            updated = enabled | names if params.enabled else enabled - names
            save_platform(doc, table, config, platform, updated)

    snapshot = config_files.write(home, change)
    keys = [f"{name}.enabled" for name in sorted(standalone)] + [f"platform_toolsets.{p}" for p in platforms]
    config_files.changed(call.services, *keys)
    return m.Toolsets(toolsets=_toolsets(table, snapshot.merged, facts))


# Memory.


def memory_get(call: Call[Services], params: m.Empty) -> m.Memory:
    return _memory(call.services.home)


def memory_set(call: Call[Services], params: m.SetMemory) -> m.Memory:
    home = call.services.home
    path = home.mkdir("memories") / _MEMORY_FILES[params.target]
    try:
        with fs.FileLock.beside(path):
            fs.atomic_write(path, params.content)
    except fs.LockTimeout:
        raise Fail("busy", "the agent is writing its memory; retry") from None
    return _memory(home)


def _memory(home: Home) -> m.Memory:
    def text(name: str) -> str:
        try:
            return fs.read_text_tolerant(home.path / "memories" / name)
        except FileNotFoundError:
            return ""

    return m.Memory(memory=text(_MEMORY_FILES["memory"]), user=text(_MEMORY_FILES["user"]))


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


def _speech(home: Home) -> HomeSpeech:
    """Resolve providers and optional engines from the speaking profile on every request."""
    from hermes.tools.media.stt import HomeSpeech
    from pm import Extras, Layout

    environ = config_files.environ(home)
    layout = Layout.resolve({**environ, "HERMES_HOME": str(home.path)})
    packages = Extras.load(layout) if (layout.checkout / "pyproject.toml").is_file() else None
    return HomeSpeech.of(home, environ, packages)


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
    home = call.services.home
    folder = home.mkdir("cache", "voice")
    path = folder / f"rec-{os.urandom(8).hex()}{_AUDIO_SUFFIX.get(mime, '.webm')}"
    try:
        path.write_bytes(audio)
        context = _speech(home)
        heard = dictation.upload(call, path, context)
    finally:
        path.unlink(missing_ok=True)
    if heard.success:
        return m.Transcription(text=dictation.filter_text(context, heard.transcript, params.echo_of))
    if heard.no_speech:
        return m.Transcription(text="")
    raise Fail("internal", heard.error or "transcription failed")


def voice_speak(call: Call[Services], params: m.Speak) -> m.Speech:
    from hermes.tools.media.tts import SynthesisError, speech_clips, spoken_text

    if not (text := spoken_text(params.text)):
        raise Fail("invalid_params", "No text to read aloud", path="$.text")
    try:
        # Leave room for base64 and the response envelope in one 64 MiB transport frame.
        clips = speech_clips(text, _speech(call.services.home), max_bytes=45 * 1024 * 1024)
    except SynthesisError as error:
        raise Fail("internal", str(error)) from error
    first, *remaining = (m.SpeechPart(audio=base64.b64encode(clip.audio).decode("ascii"), mime=clip.mime)
                         for clip in clips)
    return m.Speech(audio=first.audio, mime=first.mime, remaining=tuple(remaining))


def _commands(settings: SkillSettings, catalog: Catalog) -> dict[str, SkillEntry]:
    from hermes.slash.skills import command_entries

    return command_entries(settings, catalog, "cli")


def skill_context(home: Home, session: SessionId, line: str, *, cwd: Path | None = None) -> str:
    """Load up to five leading /skills, as main does, when the queued turn actually starts.
    An admission retry or command completion must never run the skill's preprocessing."""
    from hermes.tools.knowledge.skills import view

    settings, catalog = skill_catalog(home, cwd=cwd)
    commands = _commands(settings, catalog)
    blocks: list[str] = []
    for token in line.split(maxsplit=5)[:5]:
        entry = commands.get(token.lower())
        if entry is None:
            break
        folder = entry.skill_dir
        content = view.preprocess(view.read_text(entry.path), folder, session, settings)
        parts = [f'[The user invoked the "{entry.name}" skill. Follow its instructions.]',
                 content.strip(), f"[Skill directory: {folder}]"]
        files = [file for group in view.linked_files(folder).values() for file in group]
        if files:
            parts.append("Supporting files (relative to the skill directory):\n"
                         + "\n".join(f"- {file}" for file in sorted(files)))
        blocks.append("\n\n".join(parts))
    if not blocks:
        raise ValueError(f"{line.split()[0]} is unavailable in this profile. Check enabled skills.")
    return "\n\n".join(blocks)


# Slash commands: the shared registry (`hermes.slash`), bound in `slash`. Three run here because
# they change what this server publishes: /title and /branch (sessions.changed), /model.

_OWN = frozenset({"title", "branch", "model"})


def _command_folder(call: Call[Services], session: SessionId | None, cwd: str | None = None) -> Path | None:
    from hermes.rpc.handlers.projects import directory

    if session is not None and (row := call.services.catalog.get(session)) is not None:
        return Path(row.cwd) if row.cwd else None
    return directory(cwd) if cwd else None


def commands_list(call: Call[Services], params: m.CommandScope) -> m.Commands:
    from hermes.rpc.handlers import slash as _slash

    listed = _slash.listed(_strings(call.services.home)[0])
    cwd = _command_folder(call, params.session, params.cwd)
    skills = _commands(*skill_catalog(call.services.home, cwd=cwd))
    extra = (Command(name=key[1:], description=entry.record.index_description(), category="Skills")
             for key, entry in sorted(skills.items()))
    return m.Commands(commands=(*listed, *extra))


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
    cwd = _command_folder(call, params.session) if command is None else None
    if command is None and f"/{word.lower()}" in _commands(*skill_catalog(call.services.home, cwd=cwd)):
        from hermes.rpc.handlers import turns

        session = params.session or SessionId("skill_" + hashlib.sha256(params.request.encode()).hexdigest()[:20])
        create = None if params.session else m.NewSession()
        turns.send(call, m.Send(session=session, request=params.request, text=line, skill=True, create=create))
        return m.CommandResult(output=f"Invoked /{word.lower()}.", session=session if create else None)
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
