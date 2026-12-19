"""The chat commands the gateway answers itself, in `main`'s words (`gateway/slash_commands*.py`,
`locales/en.yaml` `gateway.*`).

`/stop`, `/new` (`/reset`) with `main`'s confirmation (`approvals.destructive_slash_confirm`,
default on; skipped while a turn runs; buttons where the platform has them), `/queue`, `/steer`,
`/approve` and `/deny` (a pending exec approval, else a pending confirmation), `/busy`, `/sethome`,
`/status`, `/platforms`, `/restart`. Button presses arrive as the button's data: `sc:<choice>:<id>` answers a
confirmation, `ea:<choice>:<id>` an exec approval. A typed name is read through the shared slash
registry (`hermes.slash`: aliases, `_` for `-`, retired names); every command the gateway does not
answer itself runs there (`inbound.slash_host`), except mid-turn when its busy policy is `reject`, which `main`
refuses; a name the registry does not know is unknown.
"""

import asyncio
import contextlib
import datetime
import logging
import secrets
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from hermes.core.background import ProcId
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.ids import SessionId
from hermes.gateway import texts
from hermes.gateway.adapter import VoiceChannels
from hermes.gateway.config import HomeChannel
from hermes.gateway.delivery.feed import Later
from hermes.gateway.inbound import answers, slash_host
from hermes.gateway.inbound.answers import Answered
from hermes.gateway.inbound.routing import live_session
from hermes.gateway.slash_access import policy, shown
from hermes.gateway.types import Button, ChatRef, Inbound, ReplyTarget, Sender
from hermes.rpc.types import ClarifyQuestion, TurnId
from hermes.slash import Busy, registry, split
from hermes.slash.reply import Choice, Pick, SkillLine
from hermes.tools.exec.egress import report

if TYPE_CHECKING:
    from hermes.core.i18n import Strings
    from hermes.gateway.config import GatewaySettings
    from hermes.gateway.inbound.routing import Route
    from hermes.gateway.process.runtime import Platform, Runtime
    from hermes.slash.skills import ChatSkill

log = logging.getLogger("hermes.gateway.commands")

@dataclass(frozen=True, slots=True)
class Confirm:
    """A destructive command waiting for the user's yes."""

    id: str
    command: str
    title: str
    requester: Sender
    chat: ChatRef
    then: str = ""   # the slash line to run once approved (`/undo now 2`); empty: `/new` with `title`


@dataclass(frozen=True, slots=True)
class Asking:
    """A command waiting for its user's pick (`slash.Pick`, e.g. a plugin's `ask_choice`): asked as `main` asks
    it in a chat, as a clarify question (gateway/plugin_command_choice.py), and run again with the answer."""

    line: str
    pick: Pick
    requester: Sender
    chat: ChatRef

    def question(self) -> ClarifyQuestion:
        """The pick as the clarify question a typed reply is read against (`inbound.answers`)."""
        return ClarifyQuestion(id="pick", question=self.pick.title, choices=tuple(_shown(c) for c in self.pick.choices))


def _shown(choice: Choice) -> str:
    """`main`'s shown label: the description rides after the label (`plugin_choices._options`)."""
    return f"{choice.label} — {choice.detail}" if choice.detail else choice.label


def confirm_buttons(confirm_id: str, labels: Strings) -> tuple[tuple[Button, ...], ...]:
    return ((Button(labels("platform.telegram.slash_confirm.approve_once"), f"sc:once:{confirm_id}"),
             Button(labels("platform.telegram.slash_confirm.always_approve"), f"sc:always:{confirm_id}")),
            (Button(labels("platform.telegram.slash_confirm.cancel"), f"sc:cancel:{confirm_id}"),))


class Commands:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.confirms: dict[str, Confirm] = {}
        self.asking: dict[SessionId, Asking] = {}   # a command's pick waiting for its user, per conversation
        # The turn `/stop` asked to stop, per session: it unwinds for a moment after "Stopped" is said, and
        # `main` treats the session as idle from that answer on (`_interrupt_and_clear_session`).
        self.stopping: dict[str, TurnId] = {}

    async def handle(self, served: Platform, inbound: Inbound, target: ReplyTarget, request: str, text: str, *,
                     hooks: bool = True) -> None:
        """*hooks*: whether the user's `command:<name>` hooks are asked first (not again for the command
        one of them rewrote this one to, as `main`)."""
        rt = self.runtime
        prefix = served.adapter.caps.command_prefix
        name, _, rest = text[len(prefix):].partition(" ") if text.startswith(prefix) else text[1:].partition(" ")
        name, rest = name.split("@", 1)[0].lower().replace("_", "-"), rest.strip()
        command = registry().resolve(name)
        typed, name = name, command.name if command is not None else name
        route = rt.router.route(inbound.chat, inbound.sender, inbound.message_id)
        session = route.session
        # Answers use the pending question's authority, including its own slash floor.
        feed = rt.feeds.get(session)
        waiting = feed is not None and bool(feed.prompts)
        answering = ((name in ("approve", "deny") and waiting)
                     or (name in ("approve", "deny", "always", "cancel") and session in self.confirms and not waiting))
        if (command is not None and name != "start" and not answering
                and (refused := self._refused(served, inbound, name, rest))):
            await rt.say(session, target, refused)
            return
        turn = rt.app.services.live.running(route.live_session)
        if turn != self.stopping.get(session):
            self.stopping.pop(session, None)   # that turn is over
        running = turn is not None and session not in self.stopping
        if hooks and command is not None and not answering and not running and rt.hooks.hooks:
            # `main` asks them only with no turn running: a slow hook must not hold up /stop for a live agent
            decision = await rt.hooks.decide(name, {"platform": inbound.chat.platform, "user_id": inbound.sender.id,
                                                    "command": name, "raw_command": typed, "args": rest,
                                                    "raw_args": rest})
            if decision is not None and decision.kind == "rewrite":
                rewritten = f"{prefix}{decision.command} {decision.args}".strip()
                await self.handle(served, replace(inbound, text=rewritten), target, request, rewritten, hooks=False)
                return
            if decision is not None:
                said = decision.message if decision.kind == "handled" else (
                    decision.message or rt.labels("gateway.hooks.command_blocked", command=typed))
                if said:
                    await rt.say(session, target, said)
                return
        if answering and not waiting:
            await self.answer_confirm(served, inbound, target, {"approve": "once", "deny": "cancel"}.get(name, name))
            return
        # `hermes pause` holds what would start a turn: a name `main`'s command table does not know (a skill,
        # a retired or mistyped name) and `/retry`, refused before it rewinds anything (main c4199a773a).
        if (command is None or name == "retry") and await rt.held(route, target, [request]):
            return
        if command is None and registry().replacement(typed) is None and await self._plugin(
                served, inbound, target, session, f"/{typed} {rest}".rstrip(), running=running):
            return   # an enabled plugin's command (main runs them in chats)
        match name:
            case "start":
                return
            case "stop":
                await self._stop(served, target, route)
            case "new":
                await self._new(served, inbound, target, route, typed, rest, running=running)
            case "queue":
                await self._queue(served, inbound, target, route, request, rest, running=running)
            case "steer":
                await self._steer(served, inbound, target, route, request, rest, running=running)
            case "approve":
                # `main`'s arguments: "all", "session", "always" in any order ("always" beats "session")
                words = rest.lower().split()
                choice = "always" if "always" in words else "session" if "session" in words else "once"
                await rt.answer_approvals(session, served, inbound, target, choice, every="all" in words)
            case "deny":
                # a leading "all" denies every open approval; the rest is the reason relayed to the agent
                tokens = rest.split()
                every = bool(tokens) and tokens[0].lower() == "all"
                reason = (rest[len(tokens[0]):].strip() if every else rest)[:280].strip()
                await rt.answer_approvals(session, served, inbound, target, "deny", every=every,
                                          reason=reason or None)
            case "voice" if served.voice is not None:
                action = rest.strip().lower()
                action = "join" if action == "channel" else action
                if action in ("join", "leave") and isinstance(served.adapter, VoiceChannels):
                    reply = await served.voice.channel(served.adapter, inbound.chat, inbound.sender.id, action)
                else:
                    channels = served.adapter if isinstance(served.adapter, VoiceChannels) else None
                    info = channels.voice_info(inbound.chat) if channels is not None else None
                    reply = await asyncio.to_thread(served.voice.command, inbound.chat, rest, channels=channels,
                                                    info=info)
                await rt.say(session, target, reply)
            case "busy":
                await rt.say(session, target, self._busy(rest))
            case "sethome":
                await rt.say(session, target, rt.labels("gateway.busy.slash_rejected", command=typed) if running else
                             await asyncio.to_thread(self._sethome, served, inbound))
            case "status":
                await rt.say(session, target, await asyncio.to_thread(self._status, served, inbound, route, running))
            case "platforms":
                await rt.say(session, target, self._platforms(rest))
            case "whoami":
                await rt.say(session, target, self._whoami(served, inbound))
            case "restart":
                await rt.say(session, target, rt.labels("gateway.restart.restarting"))
                rt.request_restart(inbound.chat)
            case _ if command is None and registry().replacement(typed) is None:
                skill = await asyncio.to_thread(slash_host.skill_check, rt, inbound.chat.platform, session, typed, rest)
                if skill is None:
                    await rt.say(session, target, rt.labels("gateway.unknown_command", command=typed))
                elif refused := self._skill_refusal(served, inbound, typed, rest, skill):
                    await rt.say(session, target, refused)
                else:
                    await rt._send(route, inbound, target, [request], f"/{typed} {rest}".rstrip(),
                                   "queue", skill=True, skill_revision=skill.revision)
            case _ if running and command is not None and command.busy is Busy.REJECT:
                await rt.say(session, target, rt.labels("gateway.busy.slash_rejected", command=typed))
            case _:
                line = f"/{typed} {rest}".rstrip()
                later = self._deliverer(session, target)
                try:
                    answer, seed, asked, pick = await asyncio.to_thread(
                        slash_host.run, rt, inbound, session, line, running=running,
                        admin=self._admin(served, inbound), deliver=later, picked=())
                    if pick is not None:
                        await self._offer(session, target, Asking(line, pick, inbound.sender, inbound.chat))
                        return
                    if asked is not None:
                        await self._ask(served, inbound, target, route, Confirm(
                            secrets.token_hex(4), asked.command, "", inbound.sender, inbound.chat, asked.then),
                            asked.detail)
                        return
                    if answer:
                        await rt.say(session, target, answer)
                finally:
                    later.replied()
                # `main`'s gate passed the command; `/retry` was held above, before it rewound
                if isinstance(seed, SkillLine):   # a retried skill turn: as first sent, its skill unchanged
                    await rt._send(route, inbound, target, [request], str(seed), "queue", skill=True,
                                   skill_revision=seed.revision, skill_replay=seed.replay, pausable=False)
                elif seed:   # a command that starts a turn (/retry, /blueprint): the chat's next turn
                    await rt._send(route, inbound, target, [request], str(seed), "queue", pausable=False)

    async def _plugin(self, served: Platform, inbound: Inbound, target: ReplyTarget, session: SessionId, line: str,
                      *, running: bool) -> bool:
        """Answer *line* when an enabled plugin owns its command; False when none does."""
        rt = self.runtime
        later = self._deliverer(session, target)
        try:
            plugin = await asyncio.to_thread(slash_host.run_plugin, rt, inbound, session, line, running=running,
                                             admin=self._admin(served, inbound), deliver=later, picked=())
            if plugin is None:
                return False
            answer, _seed, _asked, pick = plugin
            if pick is not None:
                await self._offer(session, target, Asking(line, pick, inbound.sender, inbound.chat))
            elif answer:
                await rt.say(session, target, answer)
            return True
        finally:
            later.replied()

    def _skill_refusal(self, served: Platform, inbound: Inbound, name: str, rest: str, skill: ChatSkill) -> str:
        from hermes.gateway import slash_access

        if denied := self._refused(served, inbound, name, rest):
            return denied
        if skill.admin_only:
            rule = slash_access.policy(served.settings.extra, inbound.chat.chat_type)
            if not rule.is_admin(inbound.sender.id) and not rule.is_admin(inbound.sender.id_alt):
                return "⛔ Selecting this skill by name is admin-only here."
        for command in skill.also:
            if denied := self._refused(served, inbound, command, ""):
                return denied
        return skill.problem

    def _whoami(self, served: Platform, inbound: Inbound) -> str:
        """`main`'s gateway `/whoami`: the platform, DM or group, the sender's id, their tier and, for a
        user, the commands they may run (the always-allowed floor first)."""

        labels, chat = self.runtime.labels, inbound.chat
        rule = policy(served.settings.extra, chat.chat_type)
        dm = chat.chat_type.value in ("dm", "direct", "private", "")
        user = inbound.sender.id or "?"
        head = labels("gateway.whoami.header", platform=chat.platform,
                      scope=labels("gateway.whoami.scope_dm" if dm else "gateway.whoami.scope_group"), user_id=user)
        if not rule.enabled:
            return head + labels("gateway.whoami.tier_unrestricted")
        if rule.is_admin(user):
            return head + labels("gateway.whoami.tier_admin")
        runnable = list(dict.fromkeys(["help", "whoami", *sorted(rule.runnable)]))
        return head + labels("gateway.whoami.tier_user", commands=", ".join(map(shown, runnable)))

    @staticmethod
    def _admin(served: Platform, inbound: Inbound) -> bool:
        """The sender is on the chat's admin list, or the chat has none (`slash_access`)."""
        rule = policy(served.settings.extra, inbound.chat.chat_type)
        return rule.is_admin(inbound.sender.id) or rule.is_admin(inbound.sender.id_alt)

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
        if not running and self.runtime.settings.confirm_new:
            await self._ask(served, inbound, target, route,
                            Confirm(secrets.token_hex(4), name, title, inbound.sender, inbound.chat),
                            self.runtime.labels("gateway.confirm.detail_new"))
            return
        await self._reset(inbound, target, route, title)

    async def _ask(self, served: Platform, inbound: Inbound, target: ReplyTarget, route: Route, confirm: Confirm,
                   detail: str) -> None:
        """`main`'s destructive-command question, with buttons where the platform has them."""
        self.confirms[route.session] = confirm
        labels = self.runtime.labels
        buttons = confirm_buttons(confirm.id, labels) if served.adapter.caps.buttons else ()
        prompt = labels("gateway.confirm.destructive_prompt", command=confirm.command, detail=detail,
                        prefix=served.adapter.caps.command_prefix)
        await self.runtime.say(route.session, target, prompt, buttons=buttons)

    async def answer_confirm(self, served: Platform, inbound: Inbound, target: ReplyTarget, choice: str,
                             confirm_id: str | None = None) -> None:
        rt = self.runtime
        route = rt.router.route(inbound.chat, inbound.sender, inbound.message_id)
        confirm = self.confirms.get(route.session)
        if (confirm is None or (confirm_id is not None and confirm.id != confirm_id)
                or not rt.same_chat(served, confirm.chat, inbound)):
            await rt.say(route.session, target, rt.labels("platform.telegram.slash_confirm.already_resolved"))
            return
        rule = policy(served.settings.extra, confirm.chat.chat_type)
        if denied := rt.settings.approvals.refusal(rule, inbound.sender, confirm.requester, confirm.command, rt.labels):
            await rt.say(route.session, target, denied)
            return
        del self.confirms[route.session]
        if choice == "cancel":
            await rt.say(route.session, target, rt.labels("gateway.confirm.cancelled", command=confirm.command))
            return
        suffix = ""
        if choice == "always":
            saved = await asyncio.to_thread(_save, rt, ("approvals", "destructive_slash_confirm"), False)
            suffix = rt.labels("gateway.confirm.destructive_optout" if saved else
                               "gateway.confirm.destructive_optout_save_failed")
        if not confirm.then:
            await self._reset(inbound, target, route, confirm.title, suffix=suffix)
            return
        running = rt.app.services.live.running(route.live_session) is not None
        later = self._deliverer(route.session, target)
        try:
            answer, _seed, _asked, _pick = await asyncio.to_thread(
                slash_host.run, rt, inbound, route.session, confirm.then, running=running, deliver=later)
            await rt.say(route.session, target, answer + suffix)
        finally:
            later.replied()

    async def _offer(self, session: SessionId, target: ReplyTarget, asking: Asking) -> None:
        self.asking[session] = asking
        question = asking.question()
        await self.runtime.say(session, target, texts.clarify_card(question.question, question.choices))

    async def answer_pick(self, served: Platform, inbound: Inbound, target: ReplyTarget, session: SessionId,
                          text: str) -> Answered:
        """A chat message while a command waits for its user's pick, read as `main` reads a typed clarify reply: a
        choice (its number or words) runs the command again with it, and its answer (or its next question) is
        said; "skip" cancels it (the command's own cancel words); a selection that picks nothing waits for
        another try; prose is no answer: the pick is dropped (cancelled) and the message goes on as the chat's
        next message. Someone else's message is no answer at all, and neither is a command: as `main` (run_inbound
        `_hm_clarify_reply`: "the user wanted a command, not to answer the clarify. Leave it pending"), a command
        leaves the question waiting, and a command that asks one of its own replaces it."""
        asking = self.asking.get(session)
        rt = self.runtime
        if (asking is None or inbound.sender.id != asking.requester.id
                or not rt.same_chat(served, asking.chat, inbound)):
            return Answered.NO
        read = answers.read(asking.question(), text)
        if isinstance(read, answers.Retry):
            return Answered.YES
        del self.asking[session]
        keys = {_shown(choice): choice.key for choice in asking.pick.choices}
        key = keys.get(read.value, "") if isinstance(read, answers.Picked) and isinstance(read.value, str) else ""
        running = rt.app.services.live.running(live_session(session)) is not None
        ran = slash_host.run_plugin if registry().resolve(split(asking.line)[0]) is None else slash_host.run
        later = self._deliverer(session, target)
        try:
            again = await asyncio.to_thread(ran, rt, inbound, session, asking.line, running=running,
                                            admin=self._admin(served, inbound), deliver=later,
                                            picked=(*asking.pick.picked, key))
            if again is None:   # its plugin is gone meanwhile
                return Answered.MOVED_ON if isinstance(read, answers.Prose) else Answered.YES
            answer, _seed, _asked, pick = again
            if pick is not None:
                await self._offer(session, target, replace(asking, pick=pick))
            elif answer:
                await rt.say(session, target, answer)
        finally:
            later.replied()
        return Answered.MOVED_ON if isinstance(read, answers.Prose) else Answered.YES

    def _deliverer(self, session: SessionId, target: ReplyTarget) -> Later:
        """What the command sends the chat that sent it, later and from any thread (`feed.Later`); what comes before
        the command's reply waits for `Later.replied`."""
        return Later(asyncio.get_running_loop(), self.runtime.feed(session), target)

    async def _reset(self, inbound: Inbound, target: ReplyTarget, route: Route, title: str, *,
                     suffix: str = "") -> None:
        rt = self.runtime
        await asyncio.to_thread(rt.app.services.live.interrupt, route.live_session, None)
        old, new = rt.router.reset(inbound.chat, inbound.sender, inbound.message_id, time.time())
        labels = rt.labels
        header = (labels("gateway.reset.header_titled", title=title) if title else
                  labels("gateway.reset.header_default" if old else "gateway.reset.header_new"))
        info = _session_info(rt.settings, labels)
        body = f"{header}\n\n{info}" if info else header
        tip = labels.random_tip()
        if tip:
            body += labels("gateway.reset.tip", tip=tip)
        await rt.say(route.session, target, body + suffix)
        await asyncio.to_thread(rt.app.services.engine.ended, route.live_session, "reset")   # plugins' session.end
        ended = {"platform": inbound.chat.platform, "user_id": inbound.sender.id, "session_key": route.key}
        await rt.hooks.emit("session:end", dict(ended))
        await rt.hooks.emit("session:reset", dict(ended))
        # the old conversation's answer may still be on the wire: the new one's writes come after it
        rt.feed(new.session).follow(rt.feed(route.session))   # (the new row is stored with its first turn)

    # --- stop, queue and steer ------------------------------------------------------------------

    async def _stop(self, served: Platform, target: ReplyTarget, route: Route) -> None:
        """Stop the running turn and the background processes this chat's conversation started (`main`'s
        gateway/stop_processes.py: the set is taken before the stop, so a turn that starts after it keeps its
        own); what the chat queued is held, never run by itself, until `/queue` runs it or `/queue clear` drops
        it (`main` cancelled it: REASONS.md); a new message goes first."""
        rt = self.runtime
        services, key = rt.app.services, route.live_session

        def stop() -> tuple[TurnId | None, list[ProcId]]:
            running = [process.id for process in services.engine.processes(key) if not process.finished]
            return services.live.interrupt(key, None, hold=True), running

        later = self._deliverer(route.session, target)   # what ends meanwhile is told after the reply (`main`)
        try:
            stopped, running = await asyncio.to_thread(stop)
            ended = [await asyncio.to_thread(services.engine.stop_process, key, process) for process in running]
            killed = sum(1 for process in ended if process is not None and process.finished)
            if stopped is None and not killed:
                await rt.say(route.session, target, rt.labels("gateway.stop.no_active"))
                return
            if stopped is not None:
                self.stopping[route.session] = stopped
            said = rt.labels("gateway.stop.stopped")
            if killed:
                said += "\n" + rt.labels("gateway.stop.processes_stopped", count=killed)
            held = sum(item.held for item in await asyncio.to_thread(services.live.queued, key))
            if held:
                prefix = served.adapter.caps.command_prefix
                said += "\n" + rt.labels("gateway.stop.held_one" if held == 1 else "gateway.stop.held_other",
                                         count=held, prefix=prefix)
            await rt.say(route.session, target, said)
        finally:
            later.replied()

    async def _queue(self, served: Platform, inbound: Inbound, target: ReplyTarget, route: Route, request: str,
                     rest: str, *, running: bool) -> None:
        rt = self.runtime
        if not rest and not inbound.media:   # a bare caption on a photo is a turn (`main` cb77a97eef)
            await self._release(target, route)
            return
        if rest.lower() == "clear" and not inbound.media:   # the verb in its exact form only (`main`'s registry)
            await self._clear(target, route)
            return
        text, attachments = await rt.prepared(served, inbound, rest) if inbound.media else (rest, ())
        # while a Stop holds the chat's queue, this joins it (held too); with nothing held it is sent as usual
        receipt = await rt._send(route, inbound, target, [request], text, "queue", attachments, hold=True)
        if receipt is None or receipt.status != "queued" or receipt.duplicate:
            return
        if running:
            await rt.say(route.session, target, rt.labels("gateway.queue.queued"))
        elif any(item.request == receipt.request and item.held
                 for item in await asyncio.to_thread(rt.app.services.live.queued, route.live_session)):
            await rt.say(route.session, target, rt.labels("gateway.queue.queued_held",
                                                          prefix=served.adapter.caps.command_prefix))

    async def _release(self, target: ReplyTarget, route: Route) -> None:
        """Bare `/queue`: run what a Stop held, oldest first; with nothing held, `main`'s usage line."""
        rt, live = self.runtime, self.runtime.app.services.live
        held = sum(item.held for item in await asyncio.to_thread(live.queued, route.live_session))
        if not held:
            await rt.say(route.session, target, rt.labels("gateway.queue.usage"))
            return
        await rt.say(route.session, target, rt.labels(
            "gateway.queue.released_one" if held == 1 else "gateway.queue.released_other", count=held))
        await asyncio.to_thread(live.resume, route.live_session)

    async def _clear(self, target: ReplyTarget, route: Route) -> None:
        """`/queue clear`: drop every message the chat queued, held or not (`main`'s terminal UI words)."""
        rt, live = self.runtime, self.runtime.app.services.live
        waiting = await asyncio.to_thread(live.queued, route.live_session)
        dropped = 0
        for item in waiting:
            dropped += await asyncio.to_thread(live.unqueue, route.live_session, item.request)
        key = ("cli.queue.empty" if not dropped else "cli.queue.cleared_one" if dropped == 1
               else "cli.queue.cleared_other")
        await rt.say(route.session, target, rt.labels(key, count=dropped))

    async def _steer(self, served: Platform, inbound: Inbound, target: ReplyTarget, route: Route, request: str,
                     rest: str, *, running: bool) -> None:
        rt = self.runtime
        if inbound.media:   # a steer carries words only: it all goes as the next turn (`main` 01c3262c4e)
            await self._queue(served, inbound, target, route, request, rest, running=running)
            return
        if not rest:
            await rt.say(route.session, target, rt.labels("gateway.steer.usage_idle"))
            return
        await rt._send(route, inbound, target, [request], rest, "steer" if running else "queue")

    # --- settings ------------------------------------------------------------------------------

    def _busy(self, rest: str) -> str:
        rt = self.runtime
        arg = rest.strip().lower()
        if not arg or arg == "status":
            mode = rt.settings.busy_mode
            behavior = rt.labels(f"gateway.busy.behavior_{mode}_short")
            return rt.labels("gateway.busy.status", mode=mode, behavior=behavior)
        if arg not in ("queue", "steer", "interrupt"):
            return rt.labels("gateway.busy.unknown_mode", arg=rest.strip())
        if not _save(rt, ("display", "busy_input_mode"), arg):
            return rt.labels("gateway.busy.save_failed")
        rt.settings = replace(rt.settings, busy_mode=arg)
        return rt.labels("gateway.busy.set", mode=arg, behavior=rt.labels(f"gateway.busy.behavior_{arg}_long"))

    def _sethome(self, served: Platform, inbound: Inbound) -> str:
        """`platforms.<p>.home_channel` in config.yaml (canonical) and `<P>_HOME_CHANNEL` in `.env`."""
        chat = inbound.chat
        name = chat.name or chat.chat_id
        home = {"platform": chat.platform, "chat_id": chat.chat_id, "name": name}
        if chat.thread_id:
            home["thread_id"] = chat.thread_id
        store = ConfigStore(self.runtime.home.path)
        try:
            store.set(("platforms", chat.platform, "home_channel"), home)
        except (OSError, Unreadable, ValueError) as error:
            return self.runtime.labels("gateway.set_home.save_failed", error=str(error))
        prefix = served.settings.name.upper()
        variable = served.home_env or f"{prefix}_HOME_CHANNEL"
        # Config.yaml holds the channel. The variables serve older readers.
        with contextlib.suppress(OSError, Unreadable, ValueError):
            store.update_env(lambda env: (env.set(variable, chat.chat_id),
                                          env.set(f"{variable}_THREAD_ID", chat.thread_id or "")))
        served.settings = replace(served.settings, home_channel=HomeChannel(chat.chat_id, chat.thread_id, name))
        return self.runtime.labels("gateway.set_home.success", name=name, chat_id=chat.chat_id)

    def _platforms(self, rest: str) -> str:
        """The owning runtime's live links only. A borrowed bot or a shared relay is not ours to stop."""
        from hermes.gateway.platforms import BY_NAME
        from hermes.gateway.process.supervisor import LinkState

        t = self.runtime.labels
        links = {key: served.link for key, served in self.runtime.platforms.items()}
        parts = rest.lower().split(maxsplit=1)
        action = parts[0] if parts else "list"
        if action == "list":
            online = ", ".join(sorted(key for key, link in links.items() if link.up))
            lines = [t("gateway.platform.header"),
                     t("gateway.platform.connected", platforms=online or t("gateway.shared.none_marker"))]
            for key, link in links.items():
                if link.state is LinkState.PAUSED:
                    lines.append(t("gateway.platform.item_paused", name=key, reason=link.reason))
                elif link.state is LinkState.RETRYING:
                    lines.append(t("gateway.platform.item_retrying", name=key, attempts=link.attempts))
            if len(lines) == 2:
                lines.append(t("gateway.platform.none_failed"))
            return "\n".join(lines)
        if action not in {"pause", "resume"}:
            return t("gateway.platform.usage")
        if len(parts) == 1:
            return t("gateway.platform.usage_action", action=action)
        key = parts[1]
        link = links.get(key)
        if link is None and key not in BY_NAME:
            return t("gateway.platform.unknown", name=key)
        if link is None or link.shared or link.state not in {LinkState.RETRYING, LinkState.PAUSED}:
            return t(f"gateway.platform.not_queued_{action}", name=key)
        if action == "pause":
            paused = link.pause(t("gateway.platform.reason_manual"))
            return t("gateway.platform.paused" if paused else "gateway.platform.already_paused", name=key)
        return t("gateway.platform.resumed" if link.resume() else "gateway.platform.already_retrying", name=key)

    def _status(self, served: Platform, inbound: Inbound, route: Route, running: bool) -> str:
        """The session's status, then the egress firewall's section. A sender admitted only by `status-egress`
        gets the egress status alone, never the session's (`main`'s `/egress`, folded into `/status`)."""
        rt = self.runtime
        if not self._may(served, inbound, "status") and self._may(served, inbound, "status-egress"):
            return report.status_text(rt.home.path, rt.environ, rt.tree)
        row = rt.app.services.catalog.get(route.session)
        entry = rt.router.routes.get(rt.router.scope, route.key) or {}
        created = _stamp(entry.get("created_at"))
        updated = _stamp(entry.get("updated_at"))
        model, provider = rt.settings.model, rt.settings.provider
        tokens = (row.input_tokens + row.output_tokens + row.cache_read_tokens + row.reasoning_tokens) if row else 0
        labels = rt.labels
        lines = [labels("gateway.status.header"), "", labels("gateway.status.session_id", session_id=route.session)]
        if row is not None and row.title:
            lines.append(labels("gateway.status.title", title=row.title))
        lines += [labels("gateway.status.created", timestamp=created),
                  labels("gateway.status.last_activity", timestamp=updated),
                  labels("gateway.status.model_provider", model=model, provider=provider) if provider else
                  labels("gateway.status.model", model=model),
                  labels("gateway.status.tokens", tokens=f"{tokens:,}"),
                  labels("gateway.status.agent_running",
                         state=labels("gateway.status.state_yes" if running else "gateway.status.state_no"))]
        connected = sorted(name for name, up in rt.platforms.items() if up.link.up)
        if connected:
            lines.append(labels("gateway.status.platforms", platforms=", ".join(connected)))
        if self._may(served, inbound, "status-egress"):
            lines += report.status_section(rt.home.path, rt.environ, rt.tree)
        return "\n".join(lines)

    @staticmethod
    def _may(served: Platform, inbound: Inbound, key: str) -> bool:
        """Whether the sender holds permission *key* under the chat's admin gating (either of their ids)."""
        rule = policy(served.settings.extra, inbound.chat.chat_type)
        return any(rule.can_run(user, key) for user in (inbound.sender.id, inbound.sender.id_alt) if user) \
            or rule.can_run(None, key)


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
    return name in _OWN or registry().resolve(name) is not None or registry().replacement(name) is not None


def _save(runtime: Runtime, path: tuple[str, ...], value: Any) -> bool:
    try:
        ConfigStore(runtime.home.path).set(path, value)
    except (OSError, Unreadable, ValueError):
        return False
    return True


def _session_info(settings: GatewaySettings, labels: Strings) -> str:
    if not settings.model:
        return ""
    return "\n".join((labels("gateway.session.info_model", model=settings.model),
                      labels("gateway.session.info_provider", provider=settings.provider or "openrouter")))


def _stamp(raw: object) -> str:
    try:
        return datetime.datetime.fromisoformat(str(raw)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
