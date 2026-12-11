"""The chat commands the gateway answers itself, in `main`'s words (`gateway/slash_commands*.py`,
`locales/en.yaml` `gateway.*`).

`/stop`, `/new` (`/reset`) with `main`'s confirmation (`approvals.destructive_slash_confirm`,
default on; skipped while a turn runs; buttons where the platform has them), `/queue`, `/steer`,
`/approve` and `/deny` (a pending exec approval, else a pending confirmation), `/busy`, `/sethome`,
`/status`, `/restart`. Button presses arrive as the button's data: `sc:<choice>:<id>` answers a
confirmation, `ea:<choice>:<id>` an exec approval. A typed name is read through the shared slash
registry (`hermes.slash`: aliases, `_` for `-`, retired names); every command the gateway does not
answer itself runs there (`_slash`), except mid-turn when its busy policy is `reject`, which `main`
refuses; a name the registry does not know is unknown.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import logging
import secrets
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from hermes.gateway import _texts as texts
from hermes.gateway.types import Button, Inbound, ReplyTarget
from hermes.rpc.types import SessionId, TurnId
from hermes.slash import Busy

if TYPE_CHECKING:
    from hermes.gateway._routing import Route
    from hermes.gateway._runtime import Platform, Runtime

log = logging.getLogger("hermes.gateway.commands")

CONFIRM_DETAIL = "This starts a fresh session and discards the current conversation history."
_BEHAVIOR = {"queue": ("queues for next turn", "Messages will be queued for the next turn while Hermes is busy."),
             "steer": ("steers into current run (after next tool call)",
                       "Messages will be steered into the current run (after the next tool call)."),
             "interrupt": ("interrupts current run", "Messages will interrupt the current run while Hermes is busy.")}


@dataclass(frozen=True, slots=True)
class Confirm:
    """A destructive command waiting for the user's yes."""

    id: str
    command: str
    title: str


def confirm_buttons(confirm_id: str) -> tuple[tuple[Button, ...], ...]:
    return ((Button("✅ Approve Once", f"sc:once:{confirm_id}"),
             Button("🔒 Always Approve", f"sc:always:{confirm_id}")),
            (Button("❌ Cancel", f"sc:cancel:{confirm_id}"),))


def confirm_text(command: str, prefix: str) -> str:
    return (f"⚠️ **Confirm /{command}**\n\n{CONFIRM_DETAIL}\n\nChoose:\n• **Approve Once** — proceed this time only\n"
            "• **Always Approve** — proceed and silence this prompt permanently\n• **Cancel** — keep current "
            f"conversation\n\n_Text fallback: reply `{prefix}approve`, `{prefix}always`, or `{prefix}cancel`._")


class Commands:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.confirms: dict[str, Confirm] = {}
        # The turn `/stop` asked to stop, per session: it unwinds for a moment after "Stopped" is said, and
        # `main` treats the session as idle from that answer on (`_interrupt_and_clear_session`).
        self.stopping: dict[str, TurnId] = {}

    async def handle(self, served: Platform, inbound: Inbound, target: ReplyTarget, request: str, text: str) -> None:
        rt = self.runtime
        prefix = served.adapter.caps.command_prefix
        name, _, rest = text[len(prefix):].partition(" ") if text.startswith(prefix) else text[1:].partition(" ")
        name, rest = name.split("@", 1)[0].lower().replace("_", "-"), rest.strip()
        command = _registry().resolve(name)
        typed, name = name, command.name if command is not None else name
        if command is not None and name != "start" and (refused := self._refused(served, inbound, name, rest)):
            await rt.say(rt.router.route(inbound.chat, inbound.sender, inbound.message_id).session, target, refused)
            return
        route = rt.router.route(inbound.chat, inbound.sender, inbound.message_id)
        turn = rt.app.services.live.running(SessionId(route.session))
        session = route.session
        if turn != self.stopping.get(session):
            self.stopping.pop(session, None)   # that turn is over
        running = turn is not None and session not in self.stopping
        if name in ("approve", "always", "cancel", "deny") and session in self.confirms and \
                not rt.feed(session).prompts:
            await self.answer_confirm(served, inbound, target, {"approve": "once", "deny": "cancel"}.get(name, name))
            return
        match name:
            case "start":
                return
            case "stop":
                stopped = await asyncio.to_thread(rt.app.services.live.interrupt, SessionId(session), None)
                if stopped is not None:
                    self.stopping[session] = stopped
                await rt.say(session, target, texts.STOPPED if stopped else texts.NO_ACTIVE)
            case "new":
                await self._new(served, inbound, target, route, typed, rest, running=running)
            case "queue":
                await self._queue(served, inbound, target, route, request, rest, running=running)
            case "steer":
                await self._steer(served, inbound, target, route, request, rest, running=running)
            case "approve" | "deny":
                word = "approve" if name == "approve" else "deny"
                if rest.lower() in ("session", "always") and name == "approve":
                    word = rest.lower()
                if not await rt._answer_prompt(session, target, word):
                    await rt.say(session, target, texts.NO_PENDING_APPROVE if name == "approve" else
                                 texts.NO_PENDING_DENY)
            case "busy":
                await rt.say(session, target, self._busy(rest))
            case "sethome":
                await rt.say(session, target, texts.SLASH_REJECTED.format(command=typed) if running else
                             await asyncio.to_thread(self._sethome, served, inbound))
            case "status":
                await rt.say(session, target, await asyncio.to_thread(self._status, route, running))
            case "restart":
                await rt.say(session, target, texts.RESTARTING)
                rt.request_restart(inbound.chat)
            case _ if command is None and _registry().replacement(typed) is None:
                await rt.say(session, target, texts.UNKNOWN_COMMAND.format(command=typed))
            case _ if running and command is not None and command.busy is Busy.REJECT:
                await rt.say(session, target, texts.SLASH_REJECTED.format(command=typed))
            case _:
                from hermes.gateway import _slash

                answer = await asyncio.to_thread(_slash.run, rt, inbound.chat.platform, session,
                                                 f"/{typed} {rest}".rstrip(), running=running)
                if answer:
                    await rt.say(session, target, answer)

    @staticmethod
    def _refused(served: Platform, inbound: Inbound, name: str, rest: str) -> str | None:
        """`main`'s admin gating (`slash_access`): the refusal when this sender may not run it."""
        from hermes.gateway import slash_access

        rule = slash_access.policy(served.settings.extra, inbound.chat.chat_type)
        sender = inbound.sender
        refused = slash_access.denial(rule, sender.id, name, rest)
        if refused is not None and sender.id_alt is not None:   # listed under the person's other id (Signal's uuid)
            refused = slash_access.denial(rule, sender.id_alt, name, rest) and refused
        if refused is not None:
            log.info("Slash command /%s denied for %s:%s (not admin, not in user_allowed_commands)", name,
                     inbound.chat.platform, sender.id)
            return refused
        return None

    # --- /new and its confirmation -------------------------------------------------------------

    async def _new(self, served: Platform, inbound: Inbound, target: ReplyTarget, route: Route, name: str,
                   title: str, *, running: bool) -> None:
        if not running and _confirm_on(self.runtime.tree):
            confirm = Confirm(secrets.token_hex(4), name, title)
            self.confirms[route.session] = confirm
            buttons = confirm_buttons(confirm.id) if served.adapter.caps.buttons else ()
            await self.runtime.say(route.session, target, confirm_text(name, served.adapter.caps.command_prefix),
                                   buttons=buttons)
            return
        await self._reset(inbound, target, route, title)

    async def answer_confirm(self, served: Platform, inbound: Inbound, target: ReplyTarget, choice: str,
                             confirm_id: str | None = None) -> None:
        rt = self.runtime
        route = rt.router.route(inbound.chat, inbound.sender, inbound.message_id)
        confirm = self.confirms.get(route.session)
        if confirm is None or (confirm_id is not None and confirm.id != confirm_id):
            await rt.say(route.session, target, "This prompt has already been resolved.")
            return
        del self.confirms[route.session]
        if choice == "cancel":
            await rt.say(route.session, target, f"🟡 /{confirm.command} cancelled. Conversation unchanged.")
            return
        suffix = ""
        if choice == "always":
            suffix = texts.DESTRUCTIVE_OPTOUT if await asyncio.to_thread(_save, rt, ("approvals",
                                                                                     "destructive_slash_confirm"),
                                                                         False) else texts.DESTRUCTIVE_OPTOUT_FAILED
        await self._reset(inbound, target, route, confirm.title, suffix=suffix)

    async def _reset(self, inbound: Inbound, target: ReplyTarget, route: Route, title: str, *,
                     suffix: str = "") -> None:
        rt = self.runtime
        await asyncio.to_thread(rt.app.services.live.interrupt, SessionId(route.session), None)
        old, new = rt.router.reset(inbound.chat, inbound.sender, inbound.message_id, time.time())
        header = (texts.RESET_TITLED.format(title=title) if title else
                  texts.RESET_EXISTING if old else texts.RESET_NEW)
        info = _session_info(rt.tree)
        body = f"{header}\n\n{info}" if info else header
        await rt.say(route.session, target, body + texts.reset_tip() + suffix)
        # the old conversation's answer may still be on the wire: the new one's writes come after it
        rt.feed(new.session).follow(rt.feed(route.session))   # (the new row is stored with its first turn)

    # --- queue and steer ------------------------------------------------------------------------

    async def _queue(self, served: Platform, inbound: Inbound, target: ReplyTarget, route: Route, request: str,
                     rest: str, *, running: bool) -> None:
        rt = self.runtime
        if not rest:
            await rt.say(route.session, target, texts.QUEUE_USAGE)
            return
        await rt._send(route, inbound, target, [request], rest, "queue")
        if running:
            await rt.say(route.session, target, texts.QUEUED_CMD)

    async def _steer(self, served: Platform, inbound: Inbound, target: ReplyTarget, route: Route, request: str,
                     rest: str, *, running: bool) -> None:
        rt = self.runtime
        if not rest:
            await rt.say(route.session, target, texts.STEER_USAGE)
            return
        await rt._send(route, inbound, target, [request], rest, "steer" if running else "queue")

    # --- settings ------------------------------------------------------------------------------

    def _busy(self, rest: str) -> str:
        rt = self.runtime
        arg = rest.strip().lower()
        if not arg or arg == "status":
            mode = rt.settings.busy_mode
            return texts.BUSY_STATUS.format(mode=mode, behavior=_BEHAVIOR[mode][0])
        if arg not in _BEHAVIOR:
            return texts.BUSY_UNKNOWN.format(arg=rest.strip())
        if not _save(rt, ("display", "busy_input_mode"), arg):
            return texts.BUSY_SAVE_FAILED
        rt.settings = replace(rt.settings, busy_mode=arg)  # type: ignore[arg-type]
        return texts.BUSY_SET.format(mode=arg, behavior=_BEHAVIOR[arg][1])

    def _sethome(self, served: Platform, inbound: Inbound) -> str:
        """`platforms.<p>.home_channel` in config.yaml (canonical) and `<P>_HOME_CHANNEL` in `.env`."""
        from hermes.core.config.store import ConfigStore
        from hermes.gateway.config import HomeChannel

        chat = inbound.chat
        name = chat.name or chat.chat_id
        home = {"platform": chat.platform, "chat_id": chat.chat_id, "name": name}
        if chat.thread_id:
            home["thread_id"] = chat.thread_id
        store = ConfigStore(self.runtime.home.path)
        try:
            store.set(("platforms", chat.platform, "home_channel"), home)
        except Exception as error:
            return texts.SETHOME_FAILED.format(error=error)
        prefix = served.settings.name.upper()
        variable = served.home_env or f"{prefix}_HOME_CHANNEL"
        with contextlib.suppress(Exception):   # config.yaml holds it; the variables serve older readers
            store.update_env(lambda env: (env.set(variable, chat.chat_id),
                                          env.set(f"{variable}_THREAD_ID", chat.thread_id or "")))
        served.settings = replace(served.settings, home_channel=HomeChannel(chat.chat_id, chat.thread_id, name))
        return texts.SETHOME_OK.format(name=name, chat_id=chat.chat_id)

    def _status(self, route: Route, running: bool) -> str:
        rt = self.runtime
        row = rt.app.services.catalog.get(route.session)
        entry = rt.router.routes.get(rt.router.scope, route.key) or {}
        created = _stamp(entry.get("created_at"))
        updated = _stamp(entry.get("updated_at"))
        model, provider = _model(rt.tree)
        tokens = (row.input_tokens + row.output_tokens + row.cache_read_tokens + row.reasoning_tokens) if row else 0
        lines = [texts.STATUS_HEADER, "", f"**Session ID:** `{route.session}`"]
        title = row.title if row is not None else None
        if title:
            lines.append(f"**Title:** {title}")
        lines += [f"**Created:** {created}", f"**Last Activity:** {updated}",
                  f"**Model:** `{model}` ({provider})" if provider else f"**Model:** `{model}`",
                  f"**Lifetime tokens billed:** {tokens:,} _(not your current context size; use `/context`)_",
                  f"**Agent Running:** {'Yes ⚡' if running else 'No'}"]
        connected = sorted(name for name, served in rt.platforms.items() if served.identity is not None)
        if connected:
            lines.append("**Connected Platforms:** " + ", ".join(connected))
        return "\n".join(lines)


_OWN = frozenset({"start", "approve", "always", "cancel", "deny"})   # answered here, beyond the registry's names


def is_command(text: str, prefix: str) -> bool:
    """Whether *text* is a command. With the platform's own `/` every `/word` is one (an unknown one
    is answered as unknown); where `/` belongs to the client (`!` on Slack and Matrix) only a name
    the gateway or the shared registry knows is, so `!nice work` reaches the model as `main` let it."""
    if text.startswith("/"):
        return True
    if prefix == "/" or not text.startswith(prefix):
        return False
    name = text[len(prefix):].split(" ", 1)[0].split("@", 1)[0].lower().replace("_", "-")
    if not name:
        return False
    return name in _OWN or _registry().resolve(name) is not None or _registry().replacement(name) is not None


def _registry() -> Any:
    from hermes.slash import registry

    return registry()


def _confirm_on(tree: Any) -> bool:
    from hermes.core.scalars import parse_bool

    approvals = tree.get("approvals") if isinstance(tree.get("approvals"), dict) else {}
    return parse_bool(approvals.get("destructive_slash_confirm"), default=True)


def _save(runtime: Runtime, path: tuple[str, ...], value: Any) -> bool:
    from hermes.core.config.store import ConfigStore

    try:
        ConfigStore(runtime.home.path).set(path, value)
    except Exception:
        return False
    return True


def _model(tree: Any) -> tuple[str, str]:
    model = tree.get("model")
    if isinstance(model, dict):
        return str(model.get("default") or model.get("model") or ""), str(model.get("provider") or "")
    return str(model or ""), ""


def _session_info(tree: Any) -> str:
    model, provider = _model(tree)
    if not model:
        return ""
    return f"◆ Model: `{model}`\n◆ Provider: {provider or 'openrouter'}"


def _stamp(raw: Any) -> str:
    try:
        return datetime.datetime.fromisoformat(str(raw)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
