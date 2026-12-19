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
import json
import os
import tempfile
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from hermes_plugin.memory import is_core_memory_provider

from hermes.core import fs
from hermes.core.config import layers
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import MemorySection
from hermes.core.i18n import Strings
from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.plugins import MemoryState, memory_backends, plugin_commands, profile_skill_dirs
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, dictation, projects, sessions, settings, voice, wake
from hermes.rpc.handlers import slash as _slash
from hermes.rpc.server import Call, Fail, Handlers, ParamPath
from hermes.rpc.types import Attachment, Command, ModelChoice, RequestId, SessionId, Skill, Toolset
from hermes.slash import registry, split
from hermes.slash.skills import bundle_commands, command_entries, described, explicit_command, scope
from hermes.tools.knowledge.skills import (
    ESSENTIAL_SKILLS,
    TIER_EXTERNAL,
    TIER_LOCAL,
    Ambiguous,
    SkillSettings,
    load_catalog,
    string_list,
)
from hermes.tools.knowledge.skills.sync import MANIFEST, read_manifest_file
from hermes.tools.media.tts import SynthesisError, speech_clips, spoken_text
from hermes.tools.toolsets import Facts, Table, platform_toolsets, rows
from hermes.tools.toolsets.commands import save_platform

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.tools.knowledge.skills import Catalog, SkillEntry

_MEMORY_FILES = {"memory": "MEMORY.md", "user": "USER.md"}


def register(handlers: Handlers[Services]) -> None:
    from hermes.rpc.handlers import completion, connectors, mcp, skill_hub, terminal_backends

    connectors.register(handlers)
    mcp.register(handlers)
    terminal_backends.register(handlers)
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
    handlers.add(m.MEMORY_STATUS)(memory_status)
    handlers.add(m.COMMANDS_LIST)(commands_list)
    handlers.add(m.COMMANDS_RUN)(commands_run)
    handlers.add(m.FILES_COMPLETE)(completion.Files().complete)
    handlers.add(m.ATTACHMENTS_PUT)(attachments_put)
    handlers.add(m.ATTACHMENTS_ADD_PATH)(attachments_add_path)
    handlers.add(m.VOICE_TRANSCRIBE)(voice_transcribe)
    handlers.add(m.VOICE_STREAM)(dictation.control)
    handlers.add(m.VOICE_SPEAK)(voice_speak)
    handlers.add(m.VOICE_RENDER)(voice.render)
    handlers.add(m.VOICE_LIVE_STATUS)(voice.status)
    handlers.add(m.VOICE_LIVE_SESSION)(voice.session)
    handlers.add(m.VOICE_ELEVENLABS_VOICES)(voice.elevenlabs_voices)
    handlers.add(m.WAKE_CONTROL)(wake.control)


# Skills.


def skill_catalog(home: Home, *, cwd: Path | None = None) -> tuple[SkillSettings, Catalog]:
    """The home's skills (the bundled ones were synced in when the server first used the agent
    stack, `_app.Modules`)."""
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
    try:
        installed = frozenset(str(r.get("install_path", "")) for r in hub.installed(settings.local).values())
    except (OSError, ValueError):
        # The Hub shows the lock error. The remaining skills stay usable.
        installed = frozenset()
    return frozenset(read_manifest_file(settings.local / MANIFEST)), installed, manage.activity(settings)


# Toolsets.


def _platform(table: Table, name: str) -> str:
    return "cli" if table.allowed(name, "cli") else min(table.restrictions[name])


def _toolsets(table: Table, config: dict[str, object], facts: Facts) -> tuple[Toolset, ...]:
    checklist = rows(table)
    active = {platform: platform_toolsets(table, config, platform, facts, include_default_mcp=False)
              for platform in {_platform(table, key) for key, _, _ in checklist}}
    result = []
    for name, label, _ in checklist:
        enabled = (parse_bool(layers.get(config, name, "enabled"), True) if name in table.config_only
                   else name in active[_platform(table, name)])
        # The CLI checklist has a leading icon. Keep the text and authored tool order in the GUI.
        title = label.partition(" ")[2].lstrip() if not label[0].isalnum() else label
        row = table.toolsets.get(name)
        tools = row.tools if row and not row.includes else tuple(sorted(table.resolve(name)))
        result.append(Toolset(name=name, description=title, enabled=enabled, tools=tools))
    return tuple(result)


def tools_list(call: Call[Services], params: m.Empty) -> m.Toolsets:
    home = call.services.home
    facts = Facts.read(home.path, config_files.environ(home))
    return m.Toolsets(toolsets=_toolsets(Table.load(), config_files.read(home).merged, facts))


def tools_enable(call: Call[Services], params: m.EnableToolset) -> Toolset:
    batch = m.CapabilitySwitches(names=(params.name,), enabled=params.enabled)
    return next(row for row in tools_set_enabled(call, batch).toolsets if row.name == params.name.strip())


def tools_set_enabled(call: Call[Services], params: m.CapabilitySwitches) -> m.Toolsets:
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


_STATUS: dict[MemoryState, m.MemoryProviderStatus] = {MemoryState.AVAILABLE: "ready", MemoryState.UNAVAILABLE: "unavailable", MemoryState.FAILED: "unavailable",
           MemoryState.DISABLED: "disabled", MemoryState.REMOTE: "remote", MemoryState.INACTIVE: "installed",
           MemoryState.LEGACY: "not_in_version"}


def memory_status(call: Call[Services], params: m.Empty) -> m.MemoryStatus:
    """External memory providers other than the ones a plugin here provides are not part of this version
    (SPEC-v1 decision 10): a profile that saved one keeps its setting and uses built-in memory."""
    home = call.services.home
    environ = config_files.environ(home)
    config = config_files.store(home).load(lookup=environ.get)
    saved = (config.view(MemorySection).provider or "").strip()
    active = "" if is_core_memory_provider(saved) else saved
    rows = [m.MemoryProvider(name=row.name, status=_STATUS[row.state])
            for row in memory_backends(home, environ, home.path, config, active)]
    if active and all(row.name != active for row in rows):
        rows.insert(0, m.MemoryProvider(name=active, status="not_in_version"))
    return m.MemoryStatus(active=active, providers=tuple(rows))


def _memory(home: Home) -> m.Memory:
    def text(name: str) -> str:
        try:
            return fs.read_text_tolerant(home.path / "memories" / name)
        except FileNotFoundError:
            return ""

    return m.Memory(memory=text(_MEMORY_FILES["memory"]), user=text(_MEMORY_FILES["user"]))


# Files and attachments.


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


def _remove_recording(path: Path, identity: os.stat_result) -> None:
    with suppress(FileNotFoundError):
        if os.path.samestat(identity, path.lstat()):
            path.unlink()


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
    voice.check_owner(call)
    home = call.services.home
    folder = home.mkdir("cache", "voice")
    suffix = _AUDIO_SUFFIX.get(mime, ".webm")
    with ExitStack() as cleanup:
        with tempfile.NamedTemporaryFile(dir=folder, prefix="rec-", suffix=suffix, delete=False) as recording:
            path = Path(recording.name)
            identity = os.fstat(recording.fileno())
            cleanup.callback(_remove_recording, path, identity)
            recording.write(audio)
        voice.check_owner(call)
        context = voice.context(home)
        if not os.path.samestat(identity, path.lstat()):
            raise Fail("conflict", "This recording is no longer available.")
        heard = dictation.upload(call, path, context)
    voice.check_owner(call)
    if heard.success:
        return m.Transcription(text=dictation.filter_text(context, heard.transcript, params.echo_of))
    if heard.no_speech:
        return m.Transcription(text="")
    raise Fail("internal", heard.error or "transcription failed")


def voice_speak(call: Call[Services], params: m.Speak) -> m.Speech:
    if not (text := spoken_text(params.text)):
        raise Fail("invalid_params", "No text to read aloud", path="$.text")

    voice.check_owner(call)
    try:
        # Leave room for the clip text, base64 and envelope in one 64 MiB frame.
        clips = speech_clips(text, voice.context(call.services.home), max_bytes=45 * 1024 * 1024,
                             check_owner=lambda: voice.check_owner(call))
    except SynthesisError as error:
        raise Fail("internal", str(error)) from error
    # Reserve one MiB for the RPC envelope. Account for padding, escaped
    # strings and object keys even with very small provider split limits.
    size = sum(4 * ((len(clip.audio) + 2) // 3)
               + len(json.dumps((clip.text, clip.mime), ensure_ascii=False).encode()) + 64 for clip in clips)
    if size > 63 * 1024 * 1024:
        raise Fail("invalid_params", "The spoken reply is too large. Read a shorter reply.", path="$.text")
    first, *remaining = (m.SpeechPart(audio=base64.b64encode(clip.audio).decode("ascii"),
                                      mime=clip.mime, text=clip.text) for clip in clips)
    voice.check_owner(call)
    return m.Speech(audio=first.audio, mime=first.mime, text=first.text, remaining=tuple(remaining))


def _commands(settings: SkillSettings, catalog: Catalog) -> dict[str, SkillEntry]:
    bundles = bundle_commands(settings.home, settings.environ)
    return {key: entry for key, entry in command_entries(settings, catalog, "cli").items() if key not in bundles}


# Slash commands: the shared registry (`hermes.slash`), bound in `slash`; `slash.OWN` run here.


def _command_folder(call: Call[Services], params: m.CommandScope | m.RunCommand) -> Path | None:
    if params.session is not None and (row := call.services.catalog.get(params.session)) is not None:
        return Path(row.cwd) if row.cwd else None
    if isinstance(params, m.RunCommand):
        cwd = params.create.cwd if params.create is not None else None
        return projects.directory(cwd, path=ParamPath("$.create.cwd")) if cwd else None
    return projects.directory(params.cwd) if params.cwd else None


def commands_list(call: Call[Services], params: m.CommandScope) -> m.Commands:
    strings, environ, _config = _strings(call.services.home)
    listed = _slash.listed(strings)
    cwd = _command_folder(call, params)
    # The enabled plugins' commands, under `main`'s catalog heading (tui_gateway command_discovery).
    builtin = frozenset(name for command in registry().commands for name in command.names)
    plugins = (Command(name=row.name, description=row.description or "Plugin command", aliases=row.aliases,
                       args=row.args, category="Plugin commands")
               for row in plugin_commands(call.services.home, environ, cwd, builtin))
    settings, catalog = skill_catalog(call.services.home, cwd=cwd)
    entries = command_entries(settings, catalog, "cli")
    # What `/reload skills` later compares with: the skill commands this client was offered (`main`'s
    # `commands.catalog` publishes them the same way).
    call.services.skills_offered.offer(scope(settings, "cli"), described(entries))
    descriptions = {key: entry.record.index_description() for key, entry in entries.items()}
    if selector := explicit_command(settings, catalog, "cli"):
        descriptions.setdefault("/skill", selector.description)
    descriptions.update({key: b.description for key, b in bundle_commands(settings.home, settings.environ).items()})
    extra = (Command(name=key[1:], description=description, category="Skills")
             for key, description in sorted(descriptions.items()))
    return m.Commands(commands=(*listed, *plugins, *extra))


def commands_run(call: Call[Services], params: m.RunCommand) -> m.CommandResult:
    line = params.line.strip()
    if not line.startswith("/") or len(line) < 2:
        raise Fail("invalid_params", "a command starts with /", path="$.line")
    word, rest = split(line)
    command = registry().resolve(word)
    if command is not None and command.name in _slash.CLIENT:
        raise Fail("invalid_params", f"/{command.name} is drawn by the client, not run on the server", path="$.line")
    if command is not None and command.name in _slash.OWN:
        match command.name:
            case "title":
                return _title(call, params.session, rest)
            case "branch":
                return _branch(call, params.session, params.request, rest)
            case _:
                return _model(call, params.session, rest)
    # A skill reads the conversation's folder; any command in a draft reads the draft's (`create.cwd`).
    draft = params.session is None or call.services.catalog.get(params.session) is None
    cwd = _command_folder(call, params) if command is None or draft else None
    strings, environ, config = _strings(call.services.home)
    return _slash.run(call, params, environ, config, strings, cwd=cwd)


def _strings(home: Home) -> tuple[Strings, dict[str, str], JsonObject]:
    """(strings in the profile's language, the environment a turn sees, the effective config)."""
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
    session = _session(session, "title")
    if not rest:
        title = sessions.get(call, m.SessionRef(session=session)).title
        return m.CommandResult(output=f"Title: **{title}**" if title else "This session has no title.")
    updated = sessions.update(call, m.UpdateSession(session=session, title=rest))
    return m.CommandResult(output=f"Session titled **{updated.title}**.")


def _branch(call: Call[Services], session: SessionId | None, request: RequestId, rest: str) -> m.CommandResult:
    session = _session(session, "branch")
    # The new id follows from the request, so a retried /branch finds the branch it made.
    new = SessionId("branch_" + hashlib.sha256(f"{session}\0{request}".encode()).hexdigest()[:20])
    if call.services.catalog.get(new) is None:
        sessions.branch(call, m.BranchSession(session=session, request=request, new_session=new, title=rest or None))
    return m.CommandResult(output="Branched into a new session.", session=new)


def _model(call: Call[Services], session: SessionId | None, rest: str) -> m.CommandResult:
    current = sessions.get(call, m.SessionRef(session=session)) if session is not None else None
    active = (ModelChoice(provider=current.provider, model=current.model)
              if current and current.model and current.provider else None)
    plan = settings.models_plan(call, m.ModelCommand(args=rest, current=active))
    step = plan.step
    if isinstance(step, m.ModelPick):
        route = active or settings.models_list(call, m.Empty()).current
        text = f"Model: **{route.model}**" if route else "No model is set; pass one: /model NAME"
        return m.CommandResult(output=text)
    choice = step.choice
    if session is not None:
        sessions.update(call, m.UpdateSession(session=session, model=choice, reasoning=step.reasoning))
    elif not plan.persist:
        raise Fail("invalid_params", "Select a session or use /model NAME --global.", path="$.session")
    if plan.persist:
        try:
            settings.models_set_default(call, m.SetDefaultModel(choice=choice, reasoning=step.reasoning,
                                                                revision=plan.revision))
        except Fail as error:
            if session is None:
                raise
            return m.CommandResult(output="Conversation changed, but saving the default failed. " + error.message)
    scope = "the default for new sessions" if plan.persist else "this session's model"
    return m.CommandResult(output=f"**{choice.model}** ({choice.provider}) is now {scope}.")
