"""Slack: Socket Mode in, the Web API out, through slack_sdk (as `main`; the `slack` extra).

Configured by `SLACK_BOT_TOKEN` (`xoxb-`; several, comma-separated, for several workspaces, plus
the workspaces in `<home>/slack_tokens.json`) and `SLACK_APP_TOKEN` (`xapp-`, Socket Mode). The
`slack:` block (or `platforms.slack`, `platforms.slack.extra`) holds `main`'s options:
`require_mention`, `free_response_channels`, `allowed_channels`, `ignored_channels`,
`require_mention_channels`, `strict_mention`, `thread_require_mention`, `ignore_other_user_mentions`,
`mention_patterns`, `allow_bots`, `api_human_users`, `disable_dms`, `reply_in_thread`,
`dm_top_level_threads_as_sessions`, `reply_broadcast`, `unfurl_links`, `unfurl_media`,
`markdown_blocks`, `reactions`, `typing_status_text`, `proxy_url`; `base_url` points the Web API
elsewhere (a stand-in). Most have a `SLACK_*` variable (`options.py`).

In: slack_sdk's Socket Mode client (`socket_mode.py`). An event is acknowledged after the
gateway admitted it, so one lost in between is delivered again (with `retry_attempt`) and the
ledger drops it by its `ts`. A slash command is acknowledged at once with `main`'s ephemeral
"Running `/x`…" (Slack shows an error after 3 s and never redelivers one), and its reply replaces
that line through the command's `response_url`, visible to its sender only. A button press is
acknowledged at once and becomes a message whose text is the button's data. `inbound.py` says
which events become messages and how chats, threads and workspaces map.

Out: `chat.postMessage` with `main`'s mrkdwn (`markup.py`), in the conversation's thread;
`chat.update`, `chat.delete`, `reactions.add/remove`, `agents.sessions.setStatus` as the typing line
("is thinking..."), files with `files.getUploadURLExternal` and `files.completeUploadExternal`. A
message is at most 39 000 characters. `ratelimited` (HTTP 429) carries `Retry-After`; a missing,
archived or left channel is gone.
"""

import asyncio
import contextlib
import dataclasses
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.i18n import Strings
from hermes.core.image_bytes import extension, sniff
from hermes.core.secret import Secret
from hermes.gateway.adapter import Command, Fatal, ReactionObserver, Sink
from hermes.gateway.platforms import approval_card
from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.platforms.proxy import resolve as proxy_url
from hermes.gateway.platforms.slack.api import GONE, REJECTED, Api, SlackError
from hermes.gateway.platforms.slack.inbound import BUTTON_PREFIX, Memory, Reader, Recent, Workspace
from hermes.gateway.platforms.slack.markup import to_mrkdwn
from hermes.gateway.platforms.slack.options import Options
from hermes.gateway.platforms.slack.socket_mode import Envelope, Socket
from hermes.gateway.types import (
    AdapterCaps,
    Buttons,
    ChatRef,
    Decision,
    Identity,
    ImageLinks,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    OutApproval,
    Outbound,
    OutFile,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    Resolution,
    SendResult,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.slack")

MAX_LEN = 39_000   # Slack takes 40 000 characters; `main` kept a margin
SECTION_MAX = 3000
APPROVAL_FALLBACK = "⚠️ Command approval required: {command}"   # platform.slack.approval.fallback_text
APPROVAL_REASON_BUDGET = 500                                    # `main`'s _EA_REASON_BUDGET for Slack
_APPROVAL_STYLES = {Decision.ONCE: "primary", Decision.DENY: "danger"}
MARKDOWN_BLOCK_MAX = 11_500
_ENGLISH = Strings()   # the words a pressed card shows (`main` worded them in the display language)
THINKING = "is thinking..."                       # platform.slack.status.thinking
STILL_WORKING = "still working… ({elapsed})"      # platform.slack.status.still_working
RUNNING = "Running `/{command}`…"                 # platform.slack.slash.running
_REJECTED_BLOCKS = frozenset({"invalid_blocks", "msg_too_long", "too_many_blocks"})
_EMOJI = {"👀": "eyes", "✅": "white_check_mark", "❌": "x", "👍": "+1", "👎": "-1", "🔥": "fire", "❤️": "heart",
          "🎉": "tada", "🤔": "thinking_face", "⚠️": "warning", "⏳": "hourglass_flowing_sand", "🙏": "pray"}
_MESSAGES = ("message", "app_mention")   # a mention arrives as both, with one ts
_REACTIONS = ("reaction_added", "reaction_removed")
_TS = re.compile(r"^\d+\.\d+$")
_KEEP = 5000
PICTURES = 10   # files one `files_upload_v2` shares as one message (`main`'s chunk)
CAPS = AdapterCaps(max_len=MAX_LEN, length=Length.CHARS, edit=True, delete=True, typing=True, typing_every=4.0,
                   reactions=True, threads=True, buttons=True, max_parts=20, command_prefix="!",
                   inline_text_files=True,
                   files=frozenset({MediaKind.IMAGE, MediaKind.DOCUMENT, MediaKind.VOICE, MediaKind.AUDIO,
                                    MediaKind.VIDEO}), image_links=ImageLinks.FILE, pictures=PICTURES)


class SlackAdapter:
    caps = CAPS

    def __init__(self, api: Api, bot_tokens: Sequence[Secret], app_token: Secret, options: Options, *,
                 proxy: str | None = None) -> None:
        self.api = api
        self.bot_tokens = tuple(bot_tokens)
        self.app_token = app_token
        self.options = options
        self.proxy = proxy
        self.memory = Memory()
        self.reader: Reader | None = None
        self.commands: frozenset[str] = frozenset()
        self._socket: Socket | None = None
        self._closed = asyncio.Event()
        self._slash: OrderedDict[str, tuple[str, str, str]] = OrderedDict()   # trigger -> url, channel, user
        self._typing: OrderedDict[tuple[str, str], float] = OrderedDict()
        self._reacted: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._dms: dict[tuple[str, str], str] = {}
        self._reaction_turns: Recent[str] = Recent()   # ids of reaction turns: no message has them
        self._reactions_heard: Recent[str] = Recent()  # reactions the hooks heard: Slack redelivers what it saw unacked
        self._observer: ReactionObserver | None = None

    def observe_reactions(self, observer: ReactionObserver) -> None:
        """The gateway's hooks see every reaction (`reaction:added`/`reaction:removed`), routed or not."""
        self._observer = observer

    # --- connection ---------------------------------------------------------------------------

    async def connect(self) -> Identity:
        self._closed.clear()
        spaces: dict[str, Workspace] = {}
        for token in self.bot_tokens:
            space = await self._authenticate(token)
            spaces.setdefault(space.team, space)
            log.info("slack: authenticated as @%s in workspace %s", space.name, space.team)
        self.reader = Reader(self.api, self.options, spaces, self.memory)
        self.reader.commands = self.commands
        primary = next(iter(spaces.values()))
        return Identity(primary.bot_user, primary.name)

    async def _authenticate(self, token: Secret) -> Workspace:
        try:
            found = await self.api.call("auth.test", token)
        except SlackError as error:
            if error.code in REJECTED:
                raise Fatal(f"Slack bot token rejected ({error.code}): regenerate the Bot User OAuth Token "
                            "(xoxb-...) and update SLACK_BOT_TOKEN, then restart the gateway.") from None
            raise
        if not found.get("bot_id"):
            log.warning("slack: the token for workspace %s is a user token, not a bot token (xoxb-...); mentions "
                        "of that person will look like mentions of the bot", found.get("team"))
        return Workspace(str(found.get("team_id") or ""), token, str(found.get("user_id") or ""),
                         str(found.get("bot_id") or "") or None, str(found.get("user") or "") or None)

    async def listen(self, sink: Sink) -> None:
        # The SDK's connect retries a refused token forever, so the token is checked once first.
        try:
            await self.api.call("apps.connections.open", self.app_token)
        except SlackError as error:
            if error.code in REJECTED:
                raise Fatal(f"Slack app token rejected ({error.code}): create an app-level token (xapp-...) "
                            "with the connections:write scope and set SLACK_APP_TOKEN.") from None
            raise
        self._socket = socket = await Socket.open(self.app_token, self.api.client(self.app_token), self.proxy)
        try:
            if self._closed.is_set():   # closed while the connection was opening
                return
            async for envelope in socket.envelopes():
                await self._envelope(socket, envelope, sink)
        finally:
            with contextlib.suppress(Exception):
                await socket.close()

    async def _envelope(self, socket: Socket, envelope: Envelope, sink: Sink) -> None:
        if envelope.kind == "slash_commands":
            await self._command(socket, envelope, sink)
            return
        if envelope.kind == "interactive":
            await socket.ack(envelope.id)   # Slack wants it within 3 s and never sends a press again
        inbound = await self._read(envelope)
        if inbound is not None:
            await sink(inbound)
        if envelope.kind != "interactive":
            await socket.ack(envelope.id)

    async def _read(self, envelope: Envelope) -> Inbound | None:
        """The message an envelope carries, if any. A payload this code cannot read is logged and
        acknowledged, or Slack would deliver it again and again."""
        reader = self.reader
        assert reader is not None
        payload = envelope.payload
        try:
            if envelope.kind == "interactive":
                return reader.press(payload) if payload.get("type") == "block_actions" else None
            if envelope.kind == "slash_commands":
                return await reader.slash(payload)
            event = payload.get("event")
            if envelope.kind == "events_api" and isinstance(event, dict) and event.get("type") in _MESSAGES:
                return await reader.message(event, payload)
            if envelope.kind == "events_api" and isinstance(event, dict) and event.get("type") in _REACTIONS:
                return await self._reaction(reader, event, payload)
        except Exception:
            log.exception("slack: an %s envelope could not be read and was skipped", envelope.kind)
        return None

    async def _reaction(self, reader: Reader, event: dict[str, Any], payload: Mapping[str, Any]) -> Inbound | None:
        """The hooks hear the reaction first (their errors never block it); the turn it starts, if any, is a
        message under the reaction's own id, which no reply threads under and no reaction marks."""
        context, synthetic = await reader.reaction(event, payload)
        heard = f"{event.get('type')}:{event.get('event_ts')}:{event.get('user')}:{event.get('reaction')}"
        if context is not None and self._observer is not None and heard not in self._reactions_heard:
            self._reactions_heard.add(heard)
            await self._observer(context)   # the hooks log their own errors and never raise (`Hooks.emit`)
        if synthetic is None:
            return None
        inbound = await reader.message(synthetic, payload, force=True)
        if inbound is not None:
            self._reaction_turns.add(inbound.message_id)
        return inbound

    async def _command(self, socket: Socket, envelope: Envelope, sink: Sink) -> None:
        """A slash command: acknowledged at once with "Running" (its reply replaces that line, so it
        must come first; Slack never sends a command again), then handed to the gateway."""
        reader = self.reader
        assert reader is not None
        payload = envelope.payload
        if reader.slash_gated(str(payload.get("channel_id") or "")):
            await socket.ack(envelope.id)
            return
        name = str(payload.get("command") or "").lstrip("/")
        await socket.ack(envelope.id, {"response_type": "ephemeral", "text": RUNNING.format(command=name)})
        inbound = await self._read(envelope)
        if inbound is None:
            return
        if payload.get("response_url") and inbound.text.startswith("/"):
            # A command's reply goes back privately to whoever typed it; a free-form `/hermes question` is public.
            self._slash[inbound.message_id] = (str(payload["response_url"]), inbound.chat.chat_id,
                                               inbound.sender.id or "")
            _trim(self._slash)
        await sink(inbound)

    # --- out ----------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return to_mrkdwn(text)

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat
        if chat.chat_id in self.options.ignored_channels:
            return SendResult.refused("ignored_channel")
        if out.file is None and not out.buttons and out.target.reply_to and out.target.reply_to in self._slash:
            return await self._ephemeral(self._slash.pop(out.target.reply_to), out.text)
        if out.file is not None:
            return await self._send_files(out, (out.file,), out.file.caption or out.text or None)
        if isinstance(out.native, OutPictures):
            files = tuple(item for item in out.native.items if isinstance(item, OutFile))
            return await self._send_files(out, files, "\n".join(f.caption for f in files if f.caption) or None)
        card = out.native if isinstance(out.native, OutApproval) else None
        text = APPROVAL_FALLBACK.format(command=card.command[:100]) if card is not None else to_mrkdwn(out.text)
        if not text.strip():
            return SendResult.ok(None)   # Slack refuses an empty message; there is nothing to show
        space, channel = await self._place(chat)
        args: dict[str, Any] = {"channel": channel, "text": text, "mrkdwn": True, **(self.options.unfurl or {})}
        thread = self._thread(out.target)
        if thread:
            args["thread_ts"] = thread
            if self.options.reply_broadcast and out.target.reply_to:
                args["reply_broadcast"] = True
        args |= self._blocks(out, text)
        result = await self._write("chat.postMessage", space.token, args)
        if result.outcome.value == "ok" and result.message_id:
            self.memory.wrote.add((space.team, result.message_id))
            if thread:
                self.memory.wrote.add((space.team, thread))
            self._typing.pop((channel, thread or ""), None)
        return result

    def _blocks(self, out: Outbound, text: str) -> dict[str, Any]:
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            return {"blocks": resolved_blocks(out.native, text)}
        if isinstance(out.native, OutApproval):
            return {"blocks": approval_blocks(out.native)}
        if out.buttons:
            return {"blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": text[:SECTION_MAX]}},
                               *_actions(out.buttons)]}
        if self.options.markdown_blocks and out.text.strip() and len(out.text) <= MARKDOWN_BLOCK_MAX:
            return {"blocks": [{"type": "markdown", "text": out.text}]}
        return {}

    def _thread(self, target: ReplyTarget) -> str | None:
        """The thread a write goes to: the conversation's (a top-level channel message's answer
        opens one under it), else the message answered. With `reply_in_thread: false` a thread that
        is only the answered message itself is no thread (`main`'s rule)."""
        thread, reply_to = target.chat.thread_id, target.reply_to
        if reply_to in self._reaction_turns:
            reply_to = None
        if not self.options.reply_in_thread:
            return None if thread and thread == reply_to else thread
        if thread:
            return thread
        return reply_to if reply_to and _TS.match(reply_to) else None

    async def _write(self, method: str, token: Secret, args: dict[str, Any]) -> SendResult:
        try:
            found = await self.api.call(method, token, args)
        except NotSent as error:
            return SendResult.refused(str(error))
        except Lost as error:
            return SendResult.unknown(str(error))
        except SlackError as error:
            if error.code in _REJECTED_BLOCKS and args.get("blocks"):
                log.info("slack: blocks refused (%s); sending the text alone", error.code)
                return await self._write(method, token, {k: v for k, v in args.items() if k != "blocks"})
            return SendResult.refused(str(error), retry_after=error.retry_after, gone=error.code in GONE)
        return SendResult.ok(str(found.get("ts") or args.get("ts") or "") or None)

    async def _ephemeral(self, slash: tuple[str, str, str], markdown: str) -> SendResult:
        """A slash command's reply, seen only by its sender: it replaces the "Running" line through
        the command's `response_url`, else `chat.postEphemeral`; never a public post."""
        url, channel, user = slash
        text = to_mrkdwn(markdown) or " "
        try:
            status = await self.api.respond(url, {"response_type": "ephemeral", "replace_original": True,
                                                  "text": text})
            if 200 <= status < 300:
                return SendResult.ok(None)
            log.warning("slack: the command's response_url answered HTTP %s; trying chat.postEphemeral", status)
        except (NotSent, Lost) as error:
            log.warning("slack: the command's response_url failed (%s); trying chat.postEphemeral", error)
        space = await self._space_for(channel)
        result = await self._write("chat.postEphemeral", space.token, {"channel": channel, "user": user, "text": text})
        return SendResult.ok(None) if result.outcome.value == "ok" else result

    async def _send_files(self, out: Outbound, files: tuple[OutFile, ...], caption: str | None) -> SendResult:
        """*files* as one message with *caption* as its text. A picture the reply linked is named
        `image_<n>.<ext>` (its place among the message's files, its type from its bytes), a file by its own
        name, as `main` named them (`adapter_image_batch.collect_image_uploads`)."""
        named: list[tuple[str, bytes]] = []
        for file in files:
            path = Path(file.path)
            try:
                data = await asyncio.to_thread(path.read_bytes)
            except OSError as error:
                return SendResult.refused(f"cannot read {path.name}: {error}")
            kind = sniff(data) or "image/png"
            named.append((f"image_{len(named)}.{extension(kind)}" if file.url else path.name, data))
        space, channel = await self._place(out.target.chat)
        try:
            found = await self.api.upload(space.token, files=named, channel=channel, thread_ts=self._thread(out.target),
                                          comment=to_mrkdwn(caption) if caption else None)
        except NotSent as error:
            return SendResult.refused(str(error))
        except Lost as error:
            return SendResult.unknown(str(error))
        except SlackError as error:
            return SendResult.refused(str(error), retry_after=error.retry_after, gone=error.code in GONE)
        shared = found.get("files") or [{}]
        return SendResult.ok(str(shared[0].get("id") or "") or None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Slack replies stream by edits")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        space, channel = await self._place(out.target.chat)
        text = to_mrkdwn(out.text)[:MAX_LEN]
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            text = resolution_text(out.native.resolved)
        args: dict[str, Any] = {"channel": channel, "ts": message_id, "text": text} | self._blocks(out, text)
        result = await self._write("chat.update", space.token, args)
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        space, channel = await self._place(chat)
        return (await self._write("chat.delete", space.token, {"channel": channel, "ts": message_id})).outcome.value \
            == "ok"

    async def typing(self, chat: ChatRef) -> None:
        """The status line under the thread ("is thinking...", after 30 s how long it has been).
        Slack shows it only in a thread and clears it when the bot answers there."""
        thread = chat.thread_id
        if not thread or chat.chat_id in self.options.ignored_channels or (
                chat.is_dm and not self.options.reply_in_thread):
            return
        started = self._typing.setdefault((chat.chat_id, thread), time.monotonic())
        _trim(self._typing)
        status = self.options.status_text or _status(time.monotonic() - started)
        space = await self._space_for(chat.chat_id, chat.scope_id)
        try:
            await self.api.call("agents.sessions.setStatus", space.token,
                                {"channel_id": chat.chat_id, "thread_ts": thread, "status": status})
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: the status line could not be set: %s", error)

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        if not self.options.reactions or message_id in self._reaction_turns:
            return
        space = await self._space_for(chat.chat_id, chat.scope_id)
        key = (chat.chat_id, message_id)
        try:
            if previous := self._reacted.pop(key, None):
                await self.api.call("reactions.remove", space.token,
                                    {"channel": chat.chat_id, "timestamp": message_id, "name": previous})
            if emoji:
                name = _EMOJI.get(emoji, emoji.strip(":"))
                await self.api.call("reactions.add", space.token,
                                    {"channel": chat.chat_id, "timestamp": message_id, "name": name})
                self._reacted[key] = name
                _trim(self._reacted)
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: reaction on %s failed: %s", message_id, error)

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        """A file's bytes with the bot token of the workspace it belongs to (`files-pri/T…-F…`)."""
        team = re.search(r"/files-(?:pri|tmb)/(T[A-Z0-9]+)-", media.ref)
        reader = self.reader
        assert reader is not None
        space = reader.spaces.get(team.group(1) if team else "", reader.primary)
        return await self.api.download(media.ref, space.token, limit)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("Slack cannot look a message up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        """Slack's slash commands come from the app's manifest; the names are kept so `!cmd`
        and `/hermes cmd` reach the same commands."""
        self.commands = frozenset(c.name for c in commands)
        if self.reader is not None:
            self.reader.commands = self.commands

    async def close(self) -> None:
        self._closed.set()
        if self._socket is not None:
            with contextlib.suppress(Exception):
                await self._socket.close()

    # --- where a write goes -------------------------------------------------------------------

    async def _place(self, chat: ChatRef) -> tuple[Workspace, str]:
        """The workspace that owns *chat* and the channel to write to (a bare member id `U…`/`W…`,
        as a cron job may name it, opens the DM with `conversations.open`)."""
        space = await self._space_for(chat.chat_id, chat.scope_id)
        channel = chat.chat_id
        if channel[:1] in ("U", "W"):
            key = (space.team, channel)
            if key not in self._dms:
                try:
                    found = await self.api.call("conversations.open", space.token, {"users": channel})
                    self._dms[key] = str((found.get("channel") or {}).get("id") or channel)
                except (SlackError, NotSent, Lost) as error:
                    log.warning("slack: could not open a DM with %s (the im:write scope?): %s", channel, error)
                    return space, channel
            channel = self._dms[key]
        return space, channel

    async def _space_for(self, channel: str, team: str | None = None) -> Workspace:
        reader = self.reader
        if reader is None:
            raise Fatal("Slack is not connected")
        if team and team in reader.spaces:
            return reader.spaces[team]
        return reader.spaces.get(reader.channel_team.get(channel, ""), reader.primary)


def _actions(buttons: Buttons) -> list[dict[str, Any]]:
    """One Block Kit `actions` block per row; the data rides in each button's `value`."""
    blocks: list[dict[str, Any]] = []
    for r, row in enumerate(buttons):
        elements: list[dict[str, Any]] = []
        for i, button in enumerate(row):
            element: dict[str, Any] = {"type": "button", "text": {"type": "plain_text", "text": button.label[:75],
                                                                  "emoji": True},
                                       "action_id": f"{BUTTON_PREFIX}_{r}_{i}", "value": button.data[:2000]}
            choice = button.data.split(":")[1] if button.data.count(":") >= 2 else ""
            if choice in ("once", "approve"):
                element["style"] = "primary"
            elif choice in ("deny", "cancel"):
                element["style"] = "danger"
            elements.append(element)
        blocks.append({"type": "actions", "elements": elements})
    return blocks


def _card_text(card: OutApproval) -> str:
    """The card's mrkdwn: the header in bold, the command in a fence its backticks cannot close, the reason cut
    to 500 characters, the deadline line."""
    code = approval_card.fence(card.command)
    text = (f":warning: *{card.header}*\n{code}\n{card.command}\n{code}\n"
            f"{card.reason_label}: {approval_card.fit(card.reason, APPROVAL_REASON_BUDGET)}")
    return text + (f"\n\n{card.deadline}" if card.deadline else "")


def resolution_text(resolution: Resolution) -> str:
    """What a pressed card came to, in `main`'s Slack words (`platform.slack.approval.resolved_*` by the
    clicker's name; a card no longer waiting: `platform.shared.approval_expired`)."""
    if resolution.decision is None:
        return _ENGLISH("platform.shared.approval_expired")
    return _ENGLISH(f"platform.slack.approval.resolved_{resolution.decision.value}", user=resolution.by or "unknown")


def resolved_blocks(card: OutApproval, decision: str) -> list[dict[str, Any]]:
    """A pressed card as `main`'s Slack rewrote it (`_finalize_interactive_message`): the card's first section
    without its deadline line, then a context line with what the press came to; no buttons."""
    section = _sections(_card_text(dataclasses.replace(card, deadline=None)))[0]
    return [{"type": "section", "text": {"type": "mrkdwn", "text": section}},
            {"type": "context", "elements": [{"type": "mrkdwn", "text": decision[:SECTION_MAX]}]}]


def approval_blocks(card: OutApproval) -> list[dict[str, Any]]:
    """The approval card as `main`'s Slack drew it: its mrkdwn section (`_card_text`) over one row of
    buttons, Allow Once in the primary style and Deny in the danger one."""
    text = _card_text(card)
    elements: list[dict[str, Any]] = []
    for choice in card.choices:
        element: dict[str, Any] = {"type": "button", "text": {"type": "plain_text", "text": choice.button.label[:75]}}
        if style := _APPROVAL_STYLES.get(choice.decision):
            element["style"] = style
        elements.append(element | {"action_id": f"{BUTTON_PREFIX}_{choice.decision.value}",
                                   "value": choice.button.data[:2000]})
    sections = [{"type": "section", "text": {"type": "mrkdwn", "text": part}} for part in _sections(text)]
    return [*sections, {"type": "actions", "elements": elements}]


def _sections(text: str) -> list[str]:
    """*text* in parts of at most one section's 3000 characters, cut at a line break where there is one (a card
    past it is never cut short: `main` sent the whole command ahead of a shortened card instead)."""
    parts: list[str] = []
    while len(text) > SECTION_MAX:
        cut = text.rfind("\n", 0, SECTION_MAX)
        cut = cut if cut > 0 else SECTION_MAX
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return [*parts, text]


def _status(elapsed: float) -> str:
    if elapsed < 30:
        return THINKING
    minutes, seconds = divmod(int(elapsed), 60)
    return STILL_WORKING.format(elapsed=f"{minutes}m{seconds:02d}s" if minutes else f"{seconds}s")


def _trim(cache: OrderedDict[Any, Any]) -> None:
    while len(cache) > _KEEP:
        cache.popitem(last=False)


_MISSING = ("{name} not configured. Use `hermes gateway setup` or add it to your active profile's ~/.hermes/.env "
            "file, then restart the gateway.")


def _bot_tokens(raw: Secret, home: Path) -> list[Secret]:
    """The comma-separated tokens, then those saved per workspace in `slack_tokens.json` (the one
    place a token is read as text: to split it)."""
    tokens = [Secret(t.strip()) for t in raw.reveal().split(",") if t.strip()]
    saved_file = home / "slack_tokens.json"
    try:
        saved = json.loads(saved_file.read_text(encoding="utf-8-sig")) if saved_file.exists() else {}
    except (OSError, ValueError) as error:
        log.warning("slack: could not read %s: %s", saved_file, error)
        saved = {}
    for entry in saved.values() if isinstance(saved, dict) else ():
        token = entry.get("token") if isinstance(entry, dict) else None
        if isinstance(token, str) and token.strip() and Secret(token.strip()) not in tokens:
            tokens.append(Secret(token.strip()))
    return tokens


def create(settings: PlatformSettings, home: Home) -> SlackAdapter:
    raw = settings.token or settings.secret("SLACK_BOT_TOKEN")
    app_token = settings.secret("SLACK_APP_TOKEN", "app_token")
    if raw is None:
        raise Fatal(_MISSING.format(name="SLACK_BOT_TOKEN"))
    if app_token is None:
        raise Fatal(_MISSING.format(name="SLACK_APP_TOKEN"))
    tokens = _bot_tokens(raw, home.path)
    proxy = proxy_url(settings, configured=settings.extra.get("proxy_url"))
    if proxy and not proxy.lower().startswith(("http://", "https://")):   # the Web API client and the socket take
        log.info("slack: ignoring the unsupported proxy scheme of %s", proxy.split("://", 1)[0])   # HTTP only
        proxy = None
    base = str(settings.extra.get("base_url") or "https://slack.com/api")
    return SlackAdapter(Api(base, proxy=proxy), tokens, app_token, Options.parse(settings), proxy=proxy)
