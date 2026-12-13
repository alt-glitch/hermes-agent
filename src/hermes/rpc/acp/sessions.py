"""What an editor is shown about a session: its list row, the model picker, the modes and pickers,
its lineage (`_meta.hermes.sessionProvenance`), its usage, and its transcript replayed as updates.
Also what `initialize` and `authenticate` read: the configured provider and its credentials."""

import os
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from importlib import metadata
from typing import TYPE_CHECKING, Any, NewType

from acp.schema import (
    AgentMessageChunk,
    AgentPlanUpdate,
    AgentThoughtChunk,
    AuthMethodAgent,
    ModelInfo,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
    SessionInfo,
    SessionMode,
    SessionModelState,
    SessionModeState,
    TerminalAuthMethod,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    Usage,
    UserMessageChunk,
)

from hermes import secrets as secret_sources
from hermes.rpc.acp import tool_calls
from hermes.rpc.types import (
    Message,
    ModelChoice,
    ReasoningPart,
    Session,
    SessionId,
    TextPart,
    ToolCallPart,
    ToolResultPart,
)

EditorSessionId = NewType("EditorSessionId", str)
"""An editor can hold a compression tip while Hermes works on the conversation root."""

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.store.catalog import SessionRow

type Json = Any

SETUP_METHOD = "hermes-setup"
EDIT_POLICY_OPTION = "edit_approval_policy"
REASONING_OPTION = "reasoning_effort"
# mode id -> (edit approval policy, name, description)
MODES: dict[str, tuple[str, str, str]] = {
    "default": ("ask", "Default", "Ask before edits."),
    "accept_edits": ("workspace_session", "Accept Edits",
                     "Auto-allow workspace and temp-dir edits; still asks for sensitive paths."),
    "dont_ask": ("session", "Don't Ask", "Auto-allow file edits for this session except sensitive paths."),
}
POLICY_TO_MODE = {policy: mode for mode, (policy, _name, _text) in MODES.items()}
REASONING_LEVELS = ("default", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")


def version() -> str:
    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"


# The configured provider.


def route(home: Home) -> Any:
    """The profile's model route, or None when its config names none this build can call."""
    from hermes.core.config.env import EnvFile
    from hermes.core.config.store import ConfigStore
    from hermes.model import RouteError, RouteRequest, resolve

    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(os.environ)
    except FileNotFoundError:
        dotenv = {}
    environ = secret_sources.for_home(home.path, {**os.environ, **dotenv})
    config = ConfigStore(home.path).load(lookup=environ.get)
    try:
        request = RouteRequest.from_section(config.get("model"), dict(config.get("agent") or {}), config=config.data)
        return resolve(request, environ)
    except RouteError:
        return None


def provider(home: Home) -> str | None:
    """The provider whose credentials are present: the one an editor may authenticate with."""
    found = route(home)
    return found.provider.strip().lower() if found is not None and found.api_key.reveal().strip() else None


def auth_methods(home: Home) -> list[AuthMethodAgent | TerminalAuthMethod]:
    """A fresh install has no credentials, so the terminal setup is always offered; a configured
    provider is offered first."""
    methods: list[AuthMethodAgent | TerminalAuthMethod] = []
    if (name := provider(home)) is not None:
        methods.append(AuthMethodAgent(
            id=name, name=f"{name} runtime credentials",
            description=f"Authenticate Hermes using the currently configured {name} runtime credentials."))
    methods.append(TerminalAuthMethod(
        id=SETUP_METHOD, name="Configure Hermes provider", type="terminal", args=["--setup"],
        description="Open Hermes' interactive model/provider setup in a terminal. "
                    "Use this when Hermes has not been configured on this machine yet."))
    return methods


# Directories.


def local_cwd(cwd: Json) -> str:
    """The editor's working directory as this machine names it: an editor on Windows talking to
    Hermes in WSL sends `E:\\work` or `\\\\wsl.localhost\\distro\\...`."""
    text = str(cwd or "").strip() or "."
    if (len(text) > 1 and text[1] == ":") or text.startswith("\\\\"):
        from hermes.core.paths import WinPath
        from hermes.core.platform import is_wsl

        if is_wsl() and (posix := WinPath.parse(text).to_wsl()) is not None:
            return posix
    return text


def same_dir(cwd: str) -> str:
    """A directory spelled so two spellings of it compare equal (`~`, symlinks such as macOS
    `/var` and `/private/var`, Windows drives seen from WSL)."""
    path = os.path.expanduser(local_cwd(cwd))
    try:
        return os.path.realpath(path)
    except OSError:
        return os.path.normpath(path)


# Records.


def info(session: Session) -> SessionInfo:
    """A `session/list` row."""
    leaf = os.path.basename((session.cwd or "").rstrip("/\\"))
    title = (session.title or "").strip() or session.preview.strip() or leaf or "New thread"
    return SessionInfo(cwd=session.cwd or ".", session_id=session.id, title=title,
                       updated_at=datetime.fromtimestamp(session.last_active_at or session.started_at,
                                                         tz=UTC).isoformat())


def parse_choice(text: str, current: ModelChoice | None) -> ModelChoice | None:
    """A picker id: `provider:model`, or a bare model on the current provider."""
    text = text.strip()
    if not text:
        return None
    head, sep, tail = text.partition(":")
    if sep and head and "/" not in head and tail:
        return ModelChoice(provider=head, model=tail)
    return ModelChoice(provider=current.provider if current else "", model=text)


def choice_id(choice: ModelChoice) -> str:
    return f"{choice.provider}:{choice.model}" if choice.provider else choice.model


def models(current: ModelChoice) -> SessionModelState:
    """The picker: the current model only, until the wire serves a model catalog (`models.list`)."""
    return SessionModelState(available_models=[ModelInfo(model_id=choice_id(current), name=current.model)],
                             current_model_id=choice_id(current))


def modes(mode: str) -> SessionModeState:
    return SessionModeState(available_modes=[SessionMode(description=text, id=key, name=name)
                                             for key, (_policy, name, text) in MODES.items()], current_mode_id=mode)


def config_options(mode: str, current: ModelChoice | None, reasoning: str) -> list[SessionConfigOptionSelect]:
    """The composer's pickers (Zed draws them only from these): edits, model, reasoning effort."""
    def select(key: str, name: str, category: str, value: str,
               choices: list[tuple[str, str]]) -> SessionConfigOptionSelect:
        return SessionConfigOptionSelect(current_value=value,
                                         options=[SessionConfigSelectOption(name=n, value=v) for v, n in choices],
                                         category=category, id=key, name=name, type="select")

    options = [select(EDIT_POLICY_OPTION, "Edits", "mode", MODES[mode][0],
                      [(policy, name) for policy, name, _text in MODES.values()])]
    if current is not None:
        options.append(select("model", "Model", "model", choice_id(current), [(choice_id(current), current.model)]))
    levels = REASONING_LEVELS if reasoning == "default" else REASONING_LEVELS[1:]
    options.append(select(REASONING_OPTION, "Reasoning effort", "thought_level", reasoning, [(v, v) for v in levels]))
    return options


def provenance(editor_id: EditorSessionId, key: SessionId, row: SessionRow | None) -> dict[str, Json]:
    """Where the editor's id sits: the conversation's root, its current row (a compression moves
    it), and the conversation it was branched from."""
    current = row.tip if row is not None else key
    found: dict[str, Json] = {"acpSessionId": editor_id, "currentHermesSessionId": current,
                              "rootHermesSessionId": key, "parentHermesSessionId": row.parent if row else None,
                              "sessionKind": "continuation" if current != key else "root"}
    if current == key:
        found["compressionDepth"] = 0
    return found


def usage(row: SessionRow | None) -> Usage | None:
    """The session's counters, as a prompt's reply carries them."""
    if row is None:
        return None
    return Usage(input_tokens=row.input_tokens, output_tokens=row.output_tokens,
                 total_tokens=row.input_tokens + row.output_tokens, thought_tokens=row.reasoning_tokens or None,
                 cached_read_tokens=row.cache_read_tokens or None)


# The transcript.


type Replayed = (UserMessageChunk | AgentMessageChunk | AgentThoughtChunk | ToolCallStart | ToolCallProgress
                 | AgentPlanUpdate)


def replay(services: Services, key: SessionId) -> Iterator[Replayed]:
    """The stored transcript as the updates that draw it."""
    return updates_of(_transcript(services, key))


def updates_of(messages: Iterable[Message]) -> Iterator[Replayed]:
    """What the user said, the model's thoughts and replies, and each tool call with its result."""
    calls: dict[str, tuple[str, dict[str, Any]]] = {}
    for message in messages:
        for part in message.parts:
            match part:
                case TextPart() if message.role == "user" and part.text:
                    yield UserMessageChunk(session_update="user_message_chunk", content=_text(part.text))
                case TextPart() if message.role == "assistant" and part.text:
                    yield AgentMessageChunk(session_update="agent_message_chunk", content=_text(part.text))
                case ReasoningPart() if part.text:
                    yield AgentThoughtChunk(session_update="agent_thought_chunk", content=_text(part.text))
                case ToolCallPart():
                    args = tool_calls.arguments_of(part.arguments)
                    calls[part.call] = (part.name or "unknown_tool", args)
                    yield tool_calls.started(part.call, part.name or "unknown_tool", args)
                case ToolResultPart():
                    name, args = calls.pop(part.call, (part.name, {}))
                    if not part.call or not name:
                        continue
                    yield tool_calls.finished(part.call, name, part.content, args, is_error=part.is_error)
                    if name == "todo" and (panel := tool_calls.plan(part.content)) is not None:
                        yield panel
                case _:
                    pass


def _text(text: str) -> TextContentBlock:
    return TextContentBlock(type="text", text=text)


def _transcript(services: Services, key: SessionId) -> list[Message]:
    from hermes.rpc import methods as m
    from hermes.rpc.handlers import sessions
    from hermes.rpc.server import Call, Connection, Fail

    call = Call(Connection(send=lambda text: None), services)
    pages: list[tuple[Message, ...]] = []
    before = None
    while True:
        try:
            page = sessions.messages(call, m.ReadMessages(session=key, before=before, limit=sessions.MAX_PAGE))
        except Fail:
            break
        pages.append(page.messages)
        if not page.more or not page.messages:
            break
        before = page.messages[0].id
    return [message for page in reversed(pages) for message in page]

