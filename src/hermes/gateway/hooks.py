"""Gateway event hooks: the user's Python run at points of the gateway's life (`main`'s `gateway/hooks.py`).

A hook is a directory `<home>/hooks/<name>/` holding `HOOK.yaml` (`name`, `description`, `events`) and
`handler.py` with `handle(event_type, context)`, plain or `async`. Each served profile loads its own home's
hooks once, when its runtime starts, so one profile's handlers never see another's messages (main
0c74353c86, 819517fbac). A handler's failure is logged and never stops the gateway or the other handlers.

Events and their context (the keys `main` passes, the same dict to every handler of one emit):
`gateway:startup` {platforms} (each served profile's own, once its platforms are started; `main` told only the
launch profile, after its first connects, so a platform that never connects is listed here);
`session:start` {platform, user_id, session_id, session_key};
`session:end` and `session:reset` {platform, user_id, session_key} (a `/new`); `agent:start` {platform, user_id,
chat_id, thread_id ("" outside a thread), chat_type (`main`'s: "dm", "group", "channel", "thread", ...), session_id,
message (500 characters)}; `agent:step` {platform, user_id, session_id, iteration, tool_names, tools};
`agent:end` is agent:start's plus response (500 characters), model, provider; `command:<name>` {platform,
user_id, command, raw_command, args, raw_args}, whose handlers may answer `{"decision": "deny" | "handled" |
"rewrite", ...}` (`Decision`). A handler subscribed to `<base>:*` hears every `<base>:<anything>`; a bare
`<base>` hears nothing but itself.
"""

import asyncio
import dataclasses
import importlib.util
import inspect
import logging
import sys
import zlib
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Final, Literal

from hermes.core.config.yaml import YamlError, parse
from hermes.gateway.inbound.routing import live_session
from hermes.rpc import events as ev
from hermes.rpc.types import TextPart, ToolResultPart

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

log = logging.getLogger("hermes.gateway.hooks")

type Handle = Callable[[str, dict[str, Any]], object]
MESSAGE_CHARS: Final = 500


@dataclasses.dataclass(frozen=True, slots=True)
class Hook:
    name: str
    description: str
    events: tuple[str, ...]
    path: Path
    handle: Handle = dataclasses.field(repr=False)


@dataclasses.dataclass(frozen=True, slots=True)
class Decision:
    """What `command:<name>` handlers decided, the first one that said anything (`main`'s order)."""

    kind: Literal["deny", "handled", "rewrite"]
    message: str | None = None
    command: str = ""   # rewrite: the command to run instead, with *args*
    args: str = ""


class Hooks:
    """The hooks one profile loaded, by the events they subscribe to."""

    def __init__(self, hooks: Sequence[Hook] = ()) -> None:
        self.hooks = tuple(hooks)
        self._by_event: dict[str, list[Handle]] = {}
        for hook in self.hooks:
            for event in hook.events:
                self._by_event.setdefault(event, []).append(hook.handle)

    @classmethod
    async def load(cls, home: Path) -> Hooks:
        """Every valid hook under `<home>/hooks`, in name order (each read and imported off the loop); an invalid
        one is skipped with the reason."""
        found: list[Hook] = []
        for directory in await asyncio.to_thread(_directories, home / "hooks"):
            loaded, hook = await _user(f"error loading hook {directory.name}",
                                       lambda folder=directory: asyncio.to_thread(_load, folder))
            if loaded and isinstance(hook, Hook):
                found.append(hook)
                log.info("hooks: loaded hook '%s' for events: %s", hook.name, list(hook.events))
        if found:
            log.info("%d hook(s) loaded", len(found))
        return cls(found)

    def handlers(self, event: str) -> list[Handle]:
        """Exact subscribers first, then `<base>:*` ones."""
        found = list(self._by_event.get(event, ()))
        if ":" in event:
            found.extend(self._by_event.get(f"{event.split(':', 1)[0]}:*", ()))
        return found

    async def emit(self, event: str, context: dict[str, Any]) -> None:
        await self.collect(event, context)

    async def collect(self, event: str, context: dict[str, Any]) -> list[object]:
        """Run *event*'s handlers in order; what each returned that is not None."""
        results: list[object] = []
        for handle in self.handlers(event):
            ran, result = await _user(f"error in handler for '{event}'",
                                      lambda handle=handle: handle(event, context))
            if ran and result is not None:
                results.append(result)
        return results

    async def decide(self, command: str, context: dict[str, Any]) -> Decision | None:
        """`command:<command>`'s handlers' decision; None when none intercepts (they only observed)."""
        for result in await self.collect(f"command:{command}", context):
            if not isinstance(result, dict):
                continue
            kind = str(result.get("decision", "")).strip().lower()
            message = result.get("message")
            text = message if isinstance(message, str) and message else None
            if kind in ("deny", "handled"):
                return Decision(kind, text)
            if kind == "rewrite":
                name = str(result.get("command_name", "")).strip().lstrip("/")
                if name:
                    return Decision("rewrite", text, name, str(result.get("raw_args", "")).strip())
        return None


@dataclasses.dataclass(slots=True)
class _Turn:
    context: dict[str, Any]   # agent:start's, which agent:end extends
    iteration: int = 0
    calls: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)   # the latest tool round
    round_of: str = ""        # the assistant message that made that round
    response: str = ""


class SessionHooks:
    """One conversation's agent events as `session:start` and `agent:*` (its feed hands them over in order).

    Only a chat's turns are heard (a turn from the desktop or the terminal has no chat). `agent:step` is told
    before each model call with the round of tool calls the previous call made (`main`'s step callback); the
    first call's round is empty."""

    def __init__(self, runtime: Runtime, session: str) -> None:
        self.runtime = runtime
        self.session = session
        self.turns: dict[str, _Turn] = {}

    async def observe(self, event: ev.Event) -> None:
        hooks = self.runtime.hooks
        match event:
            case ev.TurnStarted(turn=turn, request=request, message=message):
                await self._started(hooks, turn, request, "".join(
                    part.text for part in message.parts if isinstance(part, TextPart)))
            case ev.MessageStarted(turn=turn) if turn in self.turns:
                state = self.turns[turn]
                state.iteration += 1
                tools = list(state.calls.values())
                context = state.context
                await hooks.emit("agent:step", {
                    "platform": context["platform"], "user_id": context["user_id"], "session_id": self.session,
                    "iteration": state.iteration, "tool_names": [tool["name"] for tool in tools], "tools": tools})
            case ev.ToolStarted(turn=turn, message=message, call=call, name=name, arguments=arguments) \
                    if turn in self.turns:
                state = self.turns[turn]
                if state.round_of != message:
                    state.round_of, state.calls = message, {}
                state.calls[call] = {"name": name, "result": None, "arguments": arguments}
            case ev.MessageCommitted(message=message, turn=turn) if turn is not None and turn in self.turns:
                state = self.turns[turn]
                for part in message.parts:
                    if isinstance(part, ToolResultPart) and part.call in state.calls:
                        state.calls[part.call]["result"] = part.content
                text = "".join(part.text for part in message.parts if isinstance(part, TextPart)).strip()
                if message.role == "assistant" and text and not any(p.kind == "tool_call" for p in message.parts):
                    state.response = text
            case ev.TurnFinished(turn=turn) if turn in self.turns:
                state = self.turns.pop(turn)
                model, provider = await asyncio.to_thread(self._model)
                await hooks.emit("agent:end", state.context | {
                    "response": state.response[:MESSAGE_CHARS], "model": model, "provider": provider})
            case _:
                pass

    async def _started(self, hooks: Hooks, turn: str, request: str, text: str) -> None:
        target = self.runtime.target_of(request)
        if target is None:
            return
        chat = target.chat
        opened = self.runtime.pending.get(self.session)   # the conversation's first turn (`main`: a new entry)
        sender = await asyncio.to_thread(self.runtime.ledger.contributor, self.session, request)
        user = sender.id if sender is not None else (opened.sender.id if opened is not None else None)
        if opened is not None:
            await hooks.emit("session:start", {"platform": chat.platform, "user_id": user,
                                               "session_id": self.session, "session_key": opened.key})
        context: dict[str, Any] = {
            "platform": chat.platform, "user_id": user, "chat_id": chat.chat_id or "",
            "thread_id": str(chat.thread_id) if chat.thread_id else "", "chat_type": chat.chat_type.value,
            "session_id": self.session, "message": text[:MESSAGE_CHARS]}
        self.turns[turn] = _Turn(context)
        await hooks.emit("agent:start", dict(context))

    def _model(self) -> tuple[str, str]:
        session = self.runtime.app.services.live.describe(live_session(self.session))
        if session is None:
            return "", ""
        return session.model or "", session.provider or ""


async def _user(what: str, call: Callable[[], object]) -> tuple[bool, object]:
    """Run the user's code (an import, a handler; plain or awaitable): whatever it raises is logged, never passed on,
    so one broken hook stops neither the others nor the gateway."""
    try:
        result = call()
        if inspect.isawaitable(result):
            result = await result
    except asyncio.CancelledError:
        raise
    except Exception as error:
        log.warning("hooks: %s: %s", what, error)
        return False, None
    return True, result


def _directories(root: Path) -> list[Path]:
    return sorted(path for path in root.iterdir() if path.is_dir()) if root.is_dir() else []


def _load(directory: Path) -> Hook | None:
    manifest_path, handler_path = directory / "HOOK.yaml", directory / "handler.py"
    if not manifest_path.is_file() or not handler_path.is_file():
        return None
    try:
        manifest = parse(manifest_path.read_text(encoding="utf-8"))
    except YamlError:
        manifest = None
    if not manifest:
        return _skip(directory.name, "invalid HOOK.yaml")
    name = str(manifest.get("name") or directory.name)
    events = manifest.get("events") or []
    if isinstance(events, str):
        events = [events]
    if not events:
        return _skip(name, "no events declared")
    module = _import(handler_path, name)
    if module is None:
        return _skip(name, "could not load handler.py")
    handle = getattr(module, "handle", None)
    if not callable(handle):
        return _skip(name, "no 'handle' function found")
    return Hook(name, str(manifest.get("description") or ""), tuple(str(event) for event in events), directory,
                handle)


def _import(path: Path, name: str) -> ModuleType | None:
    """*path* as a module, in `sys.modules` while its body runs so forward references resolve (main
    718e4e2e7e). The name carries the directory's checksum: two profiles' hooks of one name stay apart."""
    module_name = f"hermes_hook_{name}_{zlib.crc32(str(path.parent).encode()):08x}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    return module


def _skip(name: str, reason: str) -> None:
    log.warning("hooks: skipping %s: %s", name, reason)
