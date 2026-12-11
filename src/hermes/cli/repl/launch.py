"""`hermes`, `hermes chat`: the flags parsed once into a `Launch`, and the session it names.

A launch either answers one query and exits (`-q` with `-Q`, `--oneshot`, or no terminal), or
runs the REPL (seeded with the `-q` text on a terminal). `--resume ID` and `--continue [NAME]`
name a stored session; resolving them reads `state.db` and never creates it.
"""

import enum
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import Context, NotBuilt
from hermes.cli.table import Root
from hermes.cli.table.chat import Chat

if TYPE_CHECKING:
    from hermes.agent import SessionOptions
    from hermes.core.ids import SessionId

class Mode(enum.Enum):
    REPL = "repl"
    SINGLE = "single"        # `-q` answered on stdout, with the query line, tool lines and summary
    QUIET = "quiet"          # `-Q`: only the reply on stdout, the session id on stderr


@dataclass(frozen=True, slots=True)
class Launch:
    mode: Mode
    query: str | None
    resume: str | None              # `--resume ID` (or `latest`)
    continue_name: str | bool       # `--continue [NAME]`: False when absent, True for the most recent
    create_if_missing: bool
    options: Options
    stream_json: bool = False


@dataclass(frozen=True, slots=True)
class Options:
    """The flags that shape the session (`SessionOptions`'s fields), kept apart from the agent so the
    REPL can draw its prompt before the agent is imported."""

    source: str = "cli"
    oneshot: bool = False
    model: str | None = None
    provider: str | None = None
    reasoning: str | None = None
    toolsets: tuple[str, ...] | None = None
    skills: tuple[str, ...] = ()
    usage_file: str | None = None
    yolo: bool = False
    accept_hooks: bool = False
    pass_session_id: bool = False
    checkpoints: bool = False
    ignore_user_config: bool = False
    ignore_rules: bool = False

    def session(self) -> SessionOptions:
        from hermes.agent import SessionOptions

        return SessionOptions(**asdict(self))


def new_session_id() -> SessionId:
    """A new conversation's id in main's format: `local-` and 64 hex digits (main derives them
    from its gateway's identities; nothing reads that derivation back)."""
    from hermes.core.ids import new_local_session_id

    return new_local_session_id()


def parse(ctx: Context[Root] | Context[Chat]) -> Launch:
    args = ctx.args
    other = next((flag for given, flag in _other_launch(args, ctx.root) if given), None)
    command = "hermes chat" if ctx.invocation.command_word == "chat" else "hermes"
    if other:
        raise NotBuilt(f"{command} {other}")
    chat = args if isinstance(args, Chat) else None
    if chat is not None and chat.output_format == "stream-json":
        raise NotBuilt(f"{command} --format stream-json")
    query = _query(chat) if chat is not None else None
    quiet = chat is not None and chat.quiet
    oneshot = chat is not None and chat.oneshot_exit
    terminal = _isatty(sys.stdin) and _isatty(sys.stdout)
    if query is None:
        mode = Mode.REPL
    elif quiet:
        mode = Mode.QUIET
    elif oneshot or not terminal:
        mode = Mode.SINGLE
    else:
        mode = Mode.REPL
    # One query answered with nobody to ask: no clarify tool, no steering, stored as a one-shot run.
    single = mode is not Mode.REPL
    source = (chat.source if chat is not None else None) or ("oneshot" if single else "cli")
    chosen = options(args, ctx.root, ctx.environ, source=source)
    return Launch(mode=mode, query=query, resume=args.resume, continue_name=args.continue_last or False,
                  create_if_missing=bool(chat is not None and chat.create_if_missing),
                  options=replace(chosen, oneshot=True) if single else chosen)


def _other_launch(args: Root | Chat, root: Root) -> tuple[tuple[object, str], ...]:
    """Flags that select another program around the chat (the terminal UI, a worktree, a profiler), in the
    order they are named when refused."""
    chat = args if isinstance(args, Chat) else None
    return ((args.tui, "--tui"), (args.tui_native, "--native"), (args.tui_dev, "--dev"),
            (args.worktree, "--worktree"), (args.in_dir, "--in"), (root.cpu_profile, "--cpu-profile"),
            *(((chat.image, "--image"), (chat.base_url, "--base-url"), (chat.api_key, "--api-key"),
               (chat.max_turns, "--max-turns"), (chat.run_budget, "--run-budget")) if chat is not None else ()))


def options(args: Root | Chat, root: Root, environ: Mapping[str, str], *, source: str) -> Options:
    safe = bool(args.safe_mode)
    return Options(
        source=source, model=args.model, provider=args.provider, reasoning=args.reasoning,
        toolsets=_split(args.toolsets),
        skills=tuple(name for value in args.skills or () for name in _split(value) or ()),
        usage_file=root.usage_file, yolo=bool(args.yolo), accept_hooks=bool(args.accept_hooks),
        pass_session_id=bool(args.pass_session_id), checkpoints=bool(args.checkpoints),
        ignore_user_config=safe or bool(args.ignore_user_config) or environ.get("HERMES_IGNORE_USER_CONFIG") == "1",
        ignore_rules=safe or bool(args.ignore_rules))


def _query(chat: Chat) -> str | None:
    path = chat.query_file
    if path:
        return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    return chat.query


def _isatty(stream: object) -> bool:
    isatty = getattr(stream, "isatty", None)
    try:
        return bool(isatty()) if callable(isatty) else False
    except (AttributeError, ValueError, OSError):
        return False


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())


class Target(enum.Enum):
    NEW = "new"
    FOUND = "found"
    MISSING = "missing"          # `--resume ID`: the conversation says so and exits 1
    NO_MATCH = "no_match"        # `--continue NAME`: refused on stderr before anything starts
    NO_PREVIOUS = "no_previous"  # bare `--continue` with no earlier conversation


@dataclass(frozen=True, slots=True)
class Resolved:
    target: Target
    session_id: str | None = None
    asked: str = ""                 # what the user named, for the not-found message


# A finite `hermes -z` / `chat -q` run is chat history too: `--continue` chains on it.
_CHAT_SOURCES = ("cli", "oneshot")


def resolve(home: Path, launch: Launch, cwd: Path) -> Resolved:
    """The stored session `--resume` / `--continue` name, read-only. `--resume latest` and a bare
    `--continue` take the most recent chat started in this workspace, else anywhere."""
    named = launch.resume if launch.resume not in (None, "latest") else (
        launch.continue_name if isinstance(launch.continue_name, str) and launch.resume is None else None)
    if launch.resume is None and launch.continue_name is False:
        return Resolved(Target.NEW)
    from hermes.store.sessions import SessionReader, open_state_reader

    db = open_state_reader(home)
    found = None
    if db is not None:
        try:
            reader = SessionReader(db)
            found = _by_name(reader, named) if named is not None else _latest(reader, cwd)
        finally:
            db.close()
    if found:
        return Resolved(Target.FOUND, found, named or "")
    if named is None:
        return Resolved(Target.NO_PREVIOUS)
    return Resolved(Target.MISSING if launch.resume is not None else Target.NO_MATCH, asked=named)


def _by_name(reader: Any, name: str) -> str | None:
    from hermes.store.sessions import SessionFilter

    found = reader.resolve_id(name)
    if found:
        return found
    for item in reader.list_conversations(SessionFilter(listable_only=False), -1):
        if item.title == name:
            return item.id
    return None


def _latest(reader: Any, cwd: Path) -> str | None:
    from hermes.store.sessions import SessionFilter

    listed = reader.list_conversations(SessionFilter(sources=_CHAT_SOURCES), -1)
    workspace = _workspace(cwd)
    here = next((item.id for item in listed if item.workspace == workspace), None)
    return here or (listed[0].id if listed else None)


def _workspace(cwd: Path) -> str:
    """The git repo root holding *cwd*, else *cwd* itself."""
    for folder in (cwd, *cwd.parents):
        if (folder / ".git").exists():
            return str(folder)
    return str(cwd)
