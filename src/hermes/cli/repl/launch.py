"""`hermes`, `hermes chat`: the flags parsed once into a `Launch`, and the session it names.

A launch either answers one query and exits (`-q` with `-Q`, `--oneshot`, or no terminal), or
runs the REPL (seeded with the `-q` text on a terminal). `--resume ID` and `--continue [NAME]`
name a stored session; resolving them reads `state.db` and never creates it.
"""

import enum
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from string import Template
from typing import TYPE_CHECKING, Any

from hermes.cli.context import Context, NotBuilt
from hermes.cli.repl.directory import pinned

if TYPE_CHECKING:
    from hermes.agent import SessionOptions
    from hermes.core.ids import SessionId
    from hermes.store.sessions import SessionReader

# Flags the one-query path cannot honour (the agent has no wall-clock run budget yet).
_OTHER_LAUNCH = {"run_budget": "--run-budget"}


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
    images: tuple[Path, ...] = ()
    no_restore_cwd: bool = False


@dataclass(frozen=True, slots=True)
class Options:
    """The flags that shape the session (`SessionOptions`'s fields), kept apart from the agent so the
    REPL can draw its prompt before the agent is imported."""

    source: str = "cli"
    oneshot: bool = False
    stream_deltas: bool = False
    model: str | None = None
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    reasoning: str | None = None
    max_turns: int | None = None
    toolsets: tuple[str, ...] | None = None
    skills: tuple[str, ...] = ()
    usage_file: str | None = None
    yolo: bool = False
    accept_hooks: bool = False
    pass_session_id: bool = False
    checkpoints: bool = False
    ignore_user_config: bool = False
    ignore_rules: bool = False
    hygiene: bool = False           # `chat -q` answers over `main`'s gateway runtime: its session hygiene first

    def session(self) -> SessionOptions:
        from hermes.agent import SessionOptions

        return SessionOptions(**asdict(self))


def new_session_id() -> SessionId:
    """A new conversation's id in main's format: `local-` and 64 hex digits (main derives them
    from its gateway's identities; nothing reads that derivation back)."""
    from hermes.core.ids import new_local_session_id

    return new_local_session_id()


def parse(ctx: Context) -> Launch:
    args = ctx.args
    other = next((flag for dest, flag in _OTHER_LAUNCH.items() if getattr(args, dest, None)), None)
    command = "hermes chat" if ctx.invocation.command_word == "chat" else "hermes"
    if other:
        raise NotBuilt(f"{command} {other}")
    query, images = attachments(read_query(args), getattr(args, "image", None), ctx.environ)
    streaming = getattr(args, "output_format", None) == "stream-json"
    quiet = bool(getattr(args, "quiet", False)) or streaming
    oneshot = getattr(args, "oneshot_exit", False) is True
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
    chosen = options(args, ctx.environ, source=getattr(args, "source", None) or ("oneshot" if single else "cli"))
    return Launch(mode=mode, query=query, resume=getattr(args, "resume", None),
                  continue_name=getattr(args, "continue_last", False) or False,
                  create_if_missing=bool(getattr(args, "create_if_missing", False)), images=images,
                  no_restore_cwd=pinned(args),
                  options=replace(chosen, oneshot=True, stream_deltas=streaming, hygiene=True) if single else chosen)


def options(args: Any, environ: Mapping[str, str], *, source: str) -> Options:
    safe = bool(getattr(args, "safe_mode", False))
    return Options(
        source=source, model=getattr(args, "model", None), provider=getattr(args, "provider", None),
        base_url=getattr(args, "base_url", None), api_key=getattr(args, "api_key", None),
        max_turns=getattr(args, "max_turns", None),
        reasoning=getattr(args, "reasoning", None), toolsets=_split(getattr(args, "toolsets", None)),
        skills=tuple(name for value in getattr(args, "skills", None) or () for name in _split(value) or ()),
        usage_file=getattr(args, "usage_file", None), yolo=bool(getattr(args, "yolo", False)),
        accept_hooks=bool(getattr(args, "accept_hooks", False)),
        pass_session_id=bool(getattr(args, "pass_session_id", False)),
        checkpoints=bool(getattr(args, "checkpoints", False)),
        ignore_user_config=safe or bool(getattr(args, "ignore_user_config", False))
        or environ.get("HERMES_IGNORE_USER_CONFIG") == "1",
        ignore_rules=safe or bool(getattr(args, "ignore_rules", False)))


class QueryError(ValueError):
    """The requested query did not make it into the process."""


def read_query(args: Any) -> str | None:
    path = getattr(args, "query_file", None)
    if not path:
        return getattr(args, "query", None)
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise QueryError(f"cannot read --query-file {path}: {exc}") from exc
    if not text.strip():
        raise QueryError(f"--query-file {path} is empty")
    return text


_IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif", ".svg", ".ico"}
_IMAGE_END = re.compile("(?:" + "|".join(re.escape(ext) for ext in _IMAGES) + r""")["']?(?=\s|$)""", re.I)


def attachments(query: str | None, image: str | None,
                 environ: Mapping[str, str]) -> tuple[str | None, tuple[Path, ...]]:
    """A pasted image may precede the prompt. Unlike --image, a miss is ordinary prose."""
    paths: list[Path] = []
    prompt = (query or "").strip()
    if re.match(r"""^["']?(?:/|~|\.\.?/|[a-zA-Z]:[/\\])|^file://""", prompt):
        # Try complete filenames, including spaces, without stat'ing every word in a long prompt.
        for match in _IMAGE_END.finditer(prompt):
            try:
                path = _image(prompt[:match.end()], environ)
            except QueryError:
                continue
            paths.append(path)
            query = prompt[match.end():].strip() or f"[User attached image: {path.name}]"
            break
    if image:
        paths.append(_image(image, environ))
        query = query or "[image attached]"
    return query, tuple(dict.fromkeys(paths))


def _image(raw: str, environ: Mapping[str, str]) -> Path:
    """An explicit local --image. Never turn a remote URL into a download."""
    token = raw.strip()
    if token[:1] in ('"', "'") and token[:1] == token[-1:]:
        token = token[1:-1].strip()
    token = Template(token.replace("\\ ", " ")).safe_substitute(environ)
    try:
        if token.startswith("file://"):
            path = Path.from_uri(token)
        else:
            if token.startswith("~/") and "HOME" in environ:
                token = str(Path(environ["HOME"]) / token[2:])
            if os.name != "nt" and len(token) > 2 and token[1:3] in (":/", ":\\") and token[0].isalpha():
                token = f"/mnt/{token[0].lower()}/" + token[3:].replace("\\", "/")
            path = Path(token).expanduser()
        if not path.is_absolute():
            path = Path(environ.get("TERMINAL_CWD") or Path.cwd()) / path
        path = path.resolve(strict=True)
        if not path.is_file():
            raise FileNotFoundError
    except (OSError, ValueError, RuntimeError):
        raise QueryError(f"Image file not found: {raw}") from None
    if path.suffix.lower() not in _IMAGES:
        raise QueryError(f"Not a supported image file: {path}")
    return path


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
    reserved: bool = False


# A finite `hermes -z` / `chat -q` run is chat history too: `--continue` chains on it.
_CHAT_SOURCES = ("cli", "oneshot")


def resolve(home: Path, launch: Launch, cwd: Path) -> Resolved:
    """The stored session `--resume` / `--continue` name, read-only. `--resume latest` and a bare
    `--continue` take the most recent chat started in this workspace, else anywhere."""
    named = launch.resume if launch.resume not in (None, "latest") else (
        launch.continue_name if isinstance(launch.continue_name, str) and launch.resume is None else None)
    if launch.resume is None and launch.continue_name is False:
        return Resolved(Target.NEW)
    from hermes.core.ids import stored_session_id
    from hermes.store.session_rows import is_reserved
    from hermes.store.sessions import inspect_history

    with inspect_history(home) as reader:
        if reader is not None:
            found = _by_name(reader, named) if named is not None else _latest(reader, cwd)
            if found:
                return Resolved(Target.FOUND, found, named or "", is_reserved(reader.db, stored_session_id(found)))
    if named is None:
        return Resolved(Target.NO_PREVIOUS)
    return Resolved(Target.MISSING if launch.resume is not None else Target.NO_MATCH, asked=named)


def _by_name(reader: SessionReader, name: str) -> str | None:
    from hermes.store.sessions import SessionFilter

    found = reader.resolve_id(name)
    if found:
        return found
    for item in reader.list_conversations(SessionFilter(listable_only=False), -1):
        if item.title == name:
            return item.id
    return None


def _latest(reader: SessionReader, cwd: Path) -> str | None:
    from hermes.core.worktrees import workspace
    from hermes.store.sessions import SessionFilter

    listed = reader.list_conversations(SessionFilter(sources=_CHAT_SOURCES), -1)
    folder = str(workspace(cwd))
    here = next((item.id for item in listed if item.workspace == folder), None)
    return here or (listed[0].id if listed else None)
