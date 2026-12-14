"""Slack events as the gateway's `Inbound` values, with `main`'s rules for which ones count.

A `message` (or `app_mention`, the same message seen twice) becomes an `Inbound` keyed by its `ts`,
so the same message delivered again, as an `app_mention` or after a reconnect, is one ledger entry
and acts once. An edit (`message_changed`) is the edited message under its original `ts`: an edit
of a message the bot already answered is that message again and is dropped by the ledger, while an
edit that adds a mention to an ignored message wakes the bot once, as in `main`.

Where it lives: a 1:1 DM (`im`) and a group DM (`mpim`, shared by its members) are DMs, everything
else a group; the workspace is the scope; the thread is the reply thread (`thread_ts`), or for a
top-level message the thread its answer opens (its own `ts`: a DM unless
`dm_top_level_threads_as_sessions: false`, a channel unless `reply_in_thread: false`).

Which messages count outside a 1:1 DM (`main`'s gate, in order): `allowed_channels`;
`ignore_other_user_mentions`; `strict_mention`; `thread_require_mention`; a free-response channel;
a mention (`<@bot>`, in the text or the message's blocks, or a `mention_patterns` match); for a
thread reply without one, a thread the bot wrote in or was mentioned in, or whose first message the
bot wrote or mentions it (looked up once with `conversations.replies`). Own messages are always
dropped, other bots' by `allow_bots`; joins, topic changes, deletions and other housekeeping
subtypes are not someone speaking.
"""

import logging
import re
import time
from collections import OrderedDict
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from hermes.core.secret import Secret
from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.platforms.slack.api import Api, SlackError
from hermes.gateway.platforms.slack.options import Options
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ThreadId, ids

log = logging.getLogger("hermes.gateway.platforms.slack")

_SPOKEN = frozenset({None, "", "file_share", "thread_broadcast", "me_message", "bot_message", "document_mention"})
_USER_MENTION = re.compile(r"<@([A-Z0-9]+)(?:\|[^<>]*)?>")
_LEADING_MENTION = re.compile(r"\s*<@([^>|\s]+)(?:\|[^>]*)?>")
_AUDIO_EXT = {"audio/ogg": ".ogg", "audio/opus": ".ogg", "audio/mpeg": ".mp3", "audio/mp3": ".mp3",
              "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/webm": ".webm", "audio/mp4": ".m4a",
              "audio/x-m4a": ".m4a", "audio/m4a": ".m4a", "audio/aac": ".m4a", "audio/flac": ".flac",
              "audio/x-flac": ".flac"}
_STT_EXT = frozenset({".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".wav", ".webm", ".ogg", ".aac", ".flac"})
_ROOT_TTL = 60.0
# `main`'s reaction names as the characters a typed message would carry (`_REACTION_EMOJI_MAP`).
_EMOJI = {"thumbsup": "👍", "+1": "👍", "thumbsdown": "👎", "-1": "👎", "white_check_mark": "✅",
          "heavy_check_mark": "✅", "x": "❌", "no_entry": "⛔", "warning": "⚠️", "rotating_light": "🚨",
          "eyes": "👀", "rocket": "🚀", "tada": "🎉", "fire": "🔥", "wave": "👋"}
BUTTON_PREFIX = "hermes_btn"
_KEEP = 5000


@dataclass(frozen=True, slots=True)
class Workspace:
    """One workspace the bot is installed in, as `auth.test` reported it."""

    team: str
    token: Secret
    bot_user: str
    bot_id: str | None = None
    name: str | None = None


class Recent[K]:
    """The last `size` keys seen, oldest dropped first."""

    def __init__(self, size: int = _KEEP) -> None:
        self.size = size
        self.items: OrderedDict[K, None] = OrderedDict()

    def add(self, key: K) -> None:
        self.items[key] = None
        self.items.move_to_end(key)
        while len(self.items) > self.size:
            self.items.popitem(last=False)

    def __contains__(self, key: object) -> bool:
        return key in self.items


class Memory:
    """Threads the bot takes part in, so an unmentioned reply there reaches it: where it wrote
    (filled by the adapter's sends) and where it was mentioned. Keys are `(team, thread ts)`."""

    def __init__(self) -> None:
        self.wrote: Recent[tuple[str, str]] = Recent()
        self.mentioned: Recent[tuple[str, str]] = Recent()


class Reader:
    """Turns event payloads into `Inbound` values for the workspaces in *spaces*."""

    def __init__(self, api: Api, options: Options, spaces: Mapping[str, Workspace], memory: Memory) -> None:
        self.api = api
        self.options = options
        self.spaces = dict(spaces)
        self.primary = next(iter(self.spaces.values()))
        self.memory = memory
        self.commands: frozenset[str] = frozenset()
        self.channel_team: OrderedDict[str, str] = OrderedDict()   # channel -> the workspace it was seen in
        self._users: OrderedDict[tuple[str, str], tuple[str, bool]] = OrderedDict()
        self._chats: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._roots: dict[tuple[str, str, str], tuple[float, str, str]] = {}
        self._teams: OrderedDict[tuple[str, str], str] = OrderedDict()   # (workspace, user) -> the user's own

    # --- messages -----------------------------------------------------------------------------

    async def message(self, event: dict[str, Any], body: Mapping[str, Any], *, force: bool = False) -> Inbound | None:
        """*force*: a reaction's turn (`main`'s `_hermes_force_process`), which skips only the mention rule."""
        if event.get("subtype") == "message_changed":
            event = _edited(event) or {}
        team = self.team(event, body)
        channel = str(event.get("channel") or "")
        if team is None or not channel or channel in self.options.ignored_channels:
            return None
        space = self.spaces.get(team, self.primary)
        kind = str(event.get("channel_type") or ("im" if channel.startswith("D") else ""))
        if (kind == "im" or channel.startswith("D")) and self._foreign(event, team):
            log.info("slack: a DM from a user of another organization (%s) was ignored", event.get("user"))
            return None
        if _own(event, space) or not await self._bot_allowed(event, space, team, channel):
            return None
        if event.get("subtype") not in _SPOKEN:
            return None
        if kind in ("im", "mpim") and self.options.disable_dms:
            return None
        ts = str(event.get("ts") or "")
        raw = str(event.get("text") or "")
        routing = _mention_text(event) or raw
        mentioned = f"<@{space.bot_user}>" in routing or any(p.search(routing) for p in self.options.mention_patterns)
        thread = self._thread(event, kind, ts)
        admitted = True if kind == "im" else await self._admits(event, channel, team, space, routing,
                                                                 mentioned=mentioned, force=force)
        if admitted is False:
            return None
        _remember(self.channel_team, channel, team)
        probe = self.bang(raw.lstrip())
        text = probe if probe != raw.lstrip() else raw
        if mentioned:
            text = text.replace(f"<@{space.bot_user}>", "").strip()
            if not text.startswith("/"):
                text = self.bang(text)
            if thread and not self.options.strict_mention and not self.options.thread_require_mention:
                self.memory.mentioned.add((team, thread))
        if not text.startswith("/"):
            text = await self._named(text, team, space)
        user = str(event.get("user") or "")
        name, is_bot = await self.user(user, team, space) if user else (None, True)
        return Inbound(
            chat=ChatRef("slack", ids.chat_id(channel), ChatType.DM if kind in ("im", "mpim") else ChatType.GROUP,
                         thread_id=ids.thread_id(thread) if thread is not None else None,
                         scope_id=team or None, shared=kind == "mpim", name=await self.chat_name(channel, team, space)),
            sender=Sender(ids.user_id(user) if user else None, name,
                          is_bot=is_bot or _declares_bot(event, self.options.api_human_users)),
            message_id=ids.platform_message_id(ts), text=text, at=_seconds(ts), media=await self._media(event, space),
            reply_to=ids.platform_message_id(str(event["thread_ts"])) if event.get("thread_ts")
            and event.get("thread_ts") != ts else None,
            addressed=admitted is True)

    def team(self, event: Mapping[str, Any], body: Mapping[str, Any]) -> str | None:
        """The installed workspace an event belongs to (`authorizations[0]`, then the envelope's
        team, then the event's: in a channel shared with another organization the event's own
        team can be the sender's); None when it names none and several are installed."""
        found: list[str] = []
        for authorization in (body.get("authorizations") or [])[:1]:
            if isinstance(authorization, dict) and authorization.get("team_id"):
                found.append(str(authorization["team_id"]))
        for payload in (body, event):
            team = payload.get("team_id") or payload.get("team")
            if isinstance(team, dict):
                team = team.get("id")
            if isinstance(team, str) and team:
                found.append(team)
        for team in found:
            if team in self.spaces:
                return team
        return self.primary.team if len(self.spaces) == 1 else None

    def _foreign(self, event: Mapping[str, Any], team: str) -> bool:
        author = next((v for v in (event.get("user_team"), event.get("team")) if isinstance(v, str) and
                       v.startswith("T")), "")
        return bool(author) and author != team and author not in self.spaces

    async def _bot_allowed(self, event: dict[str, Any], space: Workspace, team: str, channel: str) -> bool:
        """Whether a message survives `allow_bots` (a person's always does)."""
        user = str(event.get("user") or "")
        is_bot = _declares_bot(event, self.options.api_human_users)
        if not is_bot and user and not event.get("client_msg_id"):
            is_bot = (await self.user(user, team, space))[1]
        if not is_bot or self.options.allow_bots == "all":
            return True
        return self.options.allow_bots == "mentions" and f"<@{space.bot_user}>" in _mention_text(event)

    def _thread(self, event: Mapping[str, Any], kind: str, ts: str) -> str | None:
        raw = str(event.get("thread_ts") or "") or None
        if event.get("_hermes_no_thread_response"):   # a reaction handed to a channel: answered top-level there
            return raw
        if kind in ("im", "mpim"):
            return raw or (ts if self.options.dm_threads and ts else None)
        if raw and raw != ts:
            return raw
        return ts if self.options.reply_in_thread and ts else None

    async def _admits(self, event: Mapping[str, Any], channel: str, team: str, space: Workspace, routing: str, *,
                      mentioned: bool, force: bool = False) -> bool | None:
        """`main`'s channel and group-DM gate. None: an unmentioned reply in a thread this process
        has not seen the bot in; the gateway admits it when the thread already has a conversation
        (`PlatformSpec.thread_follows`, `main`'s active-session check, A:4178), which a restart keeps."""
        options = self.options
        if options.allowed_channels and channel not in options.allowed_channels:
            return False
        own = {space.bot_user, self.primary.bot_user}
        if options.ignore_other_user_mentions and not mentioned and not _mentions(routing, own):
            leading = _LEADING_MENTION.match(routing)
            if leading and leading.group(1) not in own:
                return False
        if force:
            return True
        raw_thread = str(event.get("thread_ts") or "")
        reply = bool(raw_thread) and raw_thread != str(event.get("ts") or "")
        free = options.free(channel)
        if (not free and options.strict_mention and not mentioned) or (
                options.thread_require_mention and reply and not mentioned):
            return False
        if free or mentioned:
            return True
        if raw_thread and await self._follows(channel, raw_thread, team, space, reply=reply):
            return True
        return None if reply else False

    async def _follows(self, channel: str, thread: str, team: str, space: Workspace, *, reply: bool) -> bool:
        """An unmentioned message in a thread the bot is part of."""
        if (reply and (team, thread) in self.memory.wrote) or (team, thread) in self.memory.mentioned:
            return True
        if not reply:
            return False
        author, text = await self._root(channel, thread, team, space)
        if author == space.bot_user:
            self.memory.wrote.add((team, thread))
            return True
        if f"<@{space.bot_user}>" in text:
            if not self.options.strict_mention:
                self.memory.mentioned.add((team, thread))
            return True
        return False

    async def _root(self, channel: str, thread: str, team: str, space: Workspace) -> tuple[str, str]:
        """Who wrote a thread's first message and what it says (cached a minute)."""
        key = (team, channel, thread)
        cached = self._roots.get(key)
        if cached is not None and time.monotonic() - cached[0] < _ROOT_TTL:
            return cached[1], cached[2]
        try:
            found = await self.api.call("conversations.replies", space.token,
                                        {"channel": channel, "ts": thread, "limit": 1, "inclusive": True})
            first = (found.get("messages") or [{}])[0]
            root = (str(first.get("user") or ""), str(first.get("text") or ""))
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: could not read the start of thread %s: %s", thread, error)
            root = ("", "")
        if len(self._roots) >= _KEEP:
            self._roots.clear()
        self._roots[key] = (time.monotonic(), *root)
        return root

    # --- reactions ----------------------------------------------------------------------------

    async def reaction(self, event: Mapping[str, Any], body: Mapping[str, Any]) -> tuple[dict[str, Any] | None,
                                                                                         dict[str, Any] | None]:
        """A `reaction_added`/`reaction_removed` event as `main` reads it (`_handle_slack_reaction`): the hooks'
        `reaction:<action>` context (every reaction on a message but the bot's own), and the message-shaped event
        of the turn it starts when `reaction_triggers` routes it (`reaction:<action>:<emoji>` from the reactor,
        in the reacted-to message's thread or the configured target), else None."""
        item = _dict(event.get("item"))
        channel, ts = str(item.get("channel") or ""), str(item.get("ts") or "")
        name, user = str(event.get("reaction") or ""), str(event.get("user") or "")
        if item.get("type") != "message" or not (channel and ts and name and user):
            return None, None
        team = self.channel_team.get(channel) or self.team(event, body) or ""
        space = self.spaces.get(team, self.primary)
        if user in (space.bot_user, self.primary.bot_user):
            return None, None
        action = "removed" if event.get("type") == "reaction_removed" else "added"
        context = {"platform": "slack", "event_name": f"reaction:{action}", "reaction": name, "user_id": user,
                   "item_user_id": event.get("item_user"), "item_type": item.get("type"), "channel_id": channel,
                   "message_ts": ts, "team_id": team, "event_ts": event.get("event_ts"), "raw_event": dict(event)}
        triggers = self.options.reaction_triggers
        if triggers is None or (triggers and name.strip(":") not in triggers):
            return context, None
        thread = await self._reacted_thread(channel, ts, str(event.get("item_user") or ""), team, space,
                                            mine_only=not triggers)
        if thread is None:
            return context, None
        synthetic: dict[str, Any] = {
            "type": "message", "user": user, "text": f"reaction:{action}:{_EMOJI.get(name, name)}",
            "channel": channel, "ts": str(event.get("event_ts") or f"reaction-{ts}-{name}-{user}"),
            "thread_ts": thread, "_hermes_reaction": {"name": name, "action": action, "reacted_to_ts": ts,
                                                      "event_ts": event.get("event_ts")}}
        if team:
            synthetic["team"] = team
        target, target_thread = self.options.reaction_target
        if target:
            synthetic["channel"] = target
            synthetic["channel_type"] = "im" if target.startswith("D") else "channel"
            if target_thread:
                synthetic["thread_ts"] = target_thread
            else:
                del synthetic["thread_ts"]
                synthetic["_hermes_no_thread_response"] = True
        # A DM's turn carries the reactor's own workspace, so the other-organization gate judges it (`main` 880a24897a).
        dm = channel.startswith("D") or str(synthetic["channel"]).startswith("D")
        if dm and (own := await self._user_team(user, team, space)):
            synthetic["user_team"] = own
        return context, synthetic

    async def _reacted_thread(self, channel: str, ts: str, author: str, team: str, space: Workspace, *,
                              mine_only: bool) -> str | None:
        """The thread a reaction's turn goes to (the reacted-to message's), or None to drop it: without a list of
        emoji only a reaction on the bot's own message starts a turn. A failed lookup keeps the message itself."""
        try:
            found = await self.api.call("conversations.replies", space.token,
                                        {"channel": channel, "ts": ts, "limit": 1, "inclusive": True})
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: reaction thread lookup for %s failed: %s", ts, error)
            return ts
        messages = found.get("messages") or []
        if not messages:
            return ts
        first = _dict(messages[0])
        thread = str(first.get("thread_ts") or first.get("ts") or ts)
        author = author or str(first.get("user") or "")
        if mine_only and author and author != space.bot_user:
            return None
        return thread

    async def _user_team(self, user: str, team: str, space: Workspace) -> str:
        """The workspace a member belongs to (`users.info`, remembered), or "" when unknown."""
        key = (team, user)
        if key in self._teams:
            return self._teams[key]
        try:
            found = _dict((await self.api.call("users.info", space.token, {"user": user})).get("user"))
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: users.info team lookup for %s failed: %s", user, error)
            return ""
        own = found.get("team_id")
        if not (isinstance(own, str) and own.startswith("T")):
            return ""
        _remember(self._teams, key, own)
        return own

    def bang(self, text: str) -> str:
        """A leading `!cmd` of a known command as `/cmd` (Slack keeps `/` for its own commands in
        threads); `!nice work` stays as written."""
        if not text.startswith("!") or len(text) < 2:
            return text
        word = text[1:].split(maxsplit=1)[0] if text[1:].split() else ""
        name = word.split("@", 1)[0].lower()
        return "/" + text[1:] if name and "/" not in name and name in self.commands else text

    async def _named(self, text: str, team: str, space: Workspace) -> str:
        """Other people's `<@U…>` mentions as `@Name`, so the model can tell who is addressed."""
        if "<@" not in text:
            return text
        names = {uid: (await self.user(uid, team, space))[0] or uid for uid in set(_USER_MENTION.findall(text))}
        return _USER_MENTION.sub(lambda m: "@" + (names[m.group(1)].strip() or m.group(1)), text)

    # --- slash commands and buttons -----------------------------------------------------------

    def slash_gated(self, channel: str) -> bool:
        """A slash command in a channel the bot must not answer in (ignored, or outside
        `allowed_channels`, where only a 1:1 DM still gets an answer)."""
        allowed = self.options.allowed_channels
        return channel in self.options.ignored_channels or (bool(allowed) and not channel.startswith("D")
                                                              and channel not in allowed)

    async def slash(self, payload: Mapping[str, Any]) -> Inbound | None:
        """A native `/command args` (or the older `/hermes <command> args`) as a message whose
        text is the command; keyed by its `trigger_id`, which its reply is sent against."""
        channel, user = str(payload.get("channel_id") or ""), str(payload.get("user_id") or "")
        trigger = str(payload.get("trigger_id") or "")
        if not channel or not trigger or (channel.startswith("D") and self.options.disable_dms):
            return None
        team = self.team({}, {"team_id": payload.get("team_id")})
        space = self.spaces.get(team or "", self.primary)
        if team:
            _remember(self.channel_team, channel, team)
        name, _is_bot = await self.user(user, team or "", space) if user else (None, False)
        return Inbound(
            chat=ChatRef("slack", ids.chat_id(channel), ChatType.DM if channel.startswith("D") else ChatType.GROUP,
                         thread_id=_slash_thread(payload), scope_id=team or None),
            sender=Sender(ids.user_id(user) if user else None, name), message_id=ids.platform_message_id(trigger),
            text=self._slash_text(payload), at=time.time())

    def _slash_text(self, payload: Mapping[str, Any]) -> str:
        name = str(payload.get("command") or "").lstrip("/").strip()
        args = str(payload.get("text") or "")
        if name not in ("hermes", ""):
            return f"/{name} {args}" if args else f"/{name}"
        words = args.strip().split()
        first = words[0] if words else ""
        mapped = "/compress" if first == "compact" else f"/{first}" if first in self.commands else ""
        if mapped:
            rest = args.strip()[len(first):].strip()
            return f"{mapped} {rest}" if rest else mapped
        return args.strip() or "/help"

    def press(self, payload: Mapping[str, Any]) -> Inbound | None:
        """A press of one of our Block Kit buttons, as a message whose text is the button's data, in
        the chat and thread of the card it was on."""
        actions = [a for a in payload.get("actions") or () if isinstance(a, dict)
                   and str(a.get("action_id") or "").startswith(BUTTON_PREFIX)]
        message, container = _dict(payload.get("message")), _dict(payload.get("container"))
        channel_info, user = _dict(payload.get("channel")), _dict(payload.get("user"))
        channel = str(channel_info.get("id") or container.get("channel_id") or "")
        if not actions or not channel or channel in self.options.ignored_channels:
            return None
        team = self.team({}, payload)
        mpim = str(channel_info.get("name") or "").startswith("mpdm-")
        thread = str(message.get("thread_ts") or container.get("thread_ts") or "") or None
        stamp = str(actions[0].get("action_ts") or payload.get("trigger_id") or time.time())
        return Inbound(
            chat=ChatRef("slack", ids.chat_id(channel),
                         ChatType.DM if channel.startswith("D") or mpim else ChatType.GROUP,
                         thread_id=ids.thread_id(thread) if thread is not None else None, scope_id=team or None,
                         shared=mpim),
            sender=Sender(ids.user_id(str(user.get("id"))) if user.get("id") else None,
                          str(user.get("name") or user.get("username") or "")
                          or None),
            message_id=ids.platform_message_id(f"act{stamp}"), text=str(actions[0].get("value") or ""),
            at=_seconds(stamp))

    # --- names --------------------------------------------------------------------------------

    async def user(self, user: str, team: str, space: Workspace) -> tuple[str, bool]:
        """A member's display name and whether the account is a bot (`users.info`, remembered)."""
        key = (team, user)
        if key in self._users:
            return self._users[key]
        try:
            found = (await self.api.call("users.info", space.token, {"user": user})).get("user") or {}
            profile = found.get("profile") or {}
            entry = (str(profile.get("display_name") or profile.get("real_name") or found.get("real_name")
                         or found.get("name") or user),
                     bool(found.get("is_bot") or found.get("is_workflow_bot") or profile.get("bot_id")))
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: users.info %s failed: %s", user, error)
            entry = (user, False)
        _remember(self._users, key, entry)
        return entry

    async def chat_name(self, channel: str, team: str, space: Workspace) -> str:
        """A channel's name, or a DM's peer's display name (`conversations.info`, remembered)."""
        key = (team, channel)
        if key in self._chats:
            return self._chats[key]
        try:
            found = (await self.api.call("conversations.info", space.token, {"channel": channel})).get("channel") or {}
            peer = str(found.get("user") or "")
            name = ((await self.user(peer, team, space))[0] if found.get("is_im") and peer else
                    str(found.get("name") or found.get("name_normalized") or channel))
        except (SlackError, NotSent, Lost) as error:
            log.debug("slack: conversations.info %s failed: %s", channel, error)
            name = channel
        _remember(self._chats, key, name)
        return name

    # --- files --------------------------------------------------------------------------------

    async def _media(self, event: Mapping[str, Any], space: Workspace) -> tuple[MediaRef, ...]:
        found: list[MediaRef] = []
        for item in event.get("files") or ():
            if not isinstance(item, dict):
                continue
            if item.get("file_access") == "check_file_info" and item.get("id"):
                try:   # a file shared from another organization arrives as a stub
                    item = (await self.api.call("files.info", space.token, {"file": item["id"]})).get("file") or {}
                except (SlackError, NotSent, Lost) as error:
                    log.warning("slack: could not read file %s: %s", item.get("id"), error)
                    continue
            if ref := media_ref(item):
                found.append(ref)
        return tuple(found)


def media_ref(item: Mapping[str, Any]) -> MediaRef | None:
    """A Slack file as the gateway's `MediaRef`: audio and voice clips are voice (transcribed, as
    `main` sends them to speech-to-text; a clip Slack labels `video/mp4` included), named with an
    extension the transcriber accepts."""
    url = str(item.get("url_private_download") or item.get("url_private") or "")
    if not url:
        return None
    mime = str(item.get("mimetype") or "")
    name = str(item.get("name") or "") or None
    size = item.get("size") if isinstance(item.get("size"), int) else None
    voice_clip = str(item.get("subtype") or "").lower() == "slack_audio" or (name or "").lower().startswith(
        "audio_message")
    if mime.startswith("image/"):
        return MediaRef(MediaKind.IMAGE, url, mime, name, size)
    if mime.startswith("audio/") or (mime.startswith("video/") and voice_clip):
        suffix = PurePosixPath(name or "").suffix.lower()
        if suffix not in _STT_EXT:
            suffix = _AUDIO_EXT.get(mime.split(";", 1)[0].strip().lower(), ".m4a")
        stem = PurePosixPath(name).stem if name else "audio"
        return MediaRef(MediaKind.VOICE, url, mime if mime.startswith("audio/") else "audio/mp4", stem + suffix, size,
                        _duration(item))
    if mime.startswith("video/"):
        return MediaRef(MediaKind.VIDEO, url, mime, name, size, _duration(item))
    return MediaRef(MediaKind.DOCUMENT, url, mime or None, name, size)


def _duration(item: Mapping[str, Any]) -> float | None:
    millis = item.get("duration_ms")
    return millis / 1000 if isinstance(millis, int | float) and millis > 0 else None


# --- event shapes --------------------------------------------------------------------------------


def _edited(event: Mapping[str, Any]) -> dict[str, Any] | None:
    message = event.get("message")
    if not isinstance(message, dict):
        return None
    out = dict(message)
    for key in ("channel", "channel_type", "team", "team_id"):
        if not out.get(key) and event.get(key):
            out[key] = event[key]
    return out


def _own(event: Mapping[str, Any], space: Workspace) -> bool:
    return (bool(event.get("user")) and event.get("user") == space.bot_user) or (
        bool(space.bot_id) and event.get("bot_id") == space.bot_id)


def _declares_bot(event: Mapping[str, Any], humans: Collection[str]) -> bool:
    """The event itself says a bot or an app wrote it (an app's post carries `app_id` and no
    `client_msg_id`, unless its user is listed in `api_human_users`)."""
    if event.get("bot_id") or event.get("bot_profile") or event.get("subtype") == "bot_message":
        return True
    profile = event.get("user_profile")
    if isinstance(profile, dict) and profile.get("is_bot"):
        return True
    return bool(event.get("app_id")) and not event.get("client_msg_id") and event.get("user") not in humans


def _mention_text(event: Mapping[str, Any]) -> str:
    """The text plus the mentions written only in its blocks (not in a quote, which cannot summon)."""
    flat = str(event.get("text") or "")
    found: list[str] = []

    def walk(node: Any, quoted: bool) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item, quoted)
        elif isinstance(node, dict):
            inside = quoted or node.get("type") == "rich_text_quote"
            if node.get("type") == "user" and not inside and node.get("user_id"):
                found.append(f"<@{node['user_id']}>")
            for key in ("elements", "element"):
                if node.get(key) is not None:
                    walk(node[key], inside)

    walk(event.get("blocks") or [], False)
    extra = [m for m in found if m not in flat]
    return (flat.strip() + "\n" + " ".join(extra)).strip() if extra else flat


def _mentions(text: str, users: set[str]) -> bool:
    return any(re.search(rf"<@{re.escape(u)}(?:\|[^>]*)?>", text) for u in users if u)


def _slash_thread(payload: Mapping[str, Any]) -> ThreadId | None:
    """The thread a slash command was typed in, where Slack says (top level, `message` or
    `container`; `thread_ts` before `message_ts`)."""
    places = [payload, *(payload[k] for k in ("message", "container") if isinstance(payload.get(k), dict))]
    for key in ("thread_ts", "message_ts"):
        for place in places:
            if place.get(key):
                return ids.thread_id(str(place[key]))
    return None


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _seconds(ts: str) -> float:
    try:
        return float(ts)
    except ValueError:
        return 0.0


def _remember[K, V](cache: OrderedDict[K, V], key: K, value: V) -> None:
    cache[key] = value
    while len(cache) > _KEEP:
        cache.popitem(last=False)
