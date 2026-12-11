"""Buzz (Block's Nostr-based community platform): a NIP-42 relay subscription in, the `buzz` CLI out.

Configured by `BUZZ_RELAY_URL` (or `relay_url`) and `BUZZ_PRIVATE_KEY` (an nsec or hex key; else the
`BUZZ_CREDENTIALS_FILE`/`credentials_file` JSON, else `~/.config/buzz/*credentials*.json`), with
`BUZZ_CLI_PATH`/`cli_path` (`buzz` on PATH, then `~/bin/buzz`), `BUZZ_CHANNELS`/`channels` (all joined
when empty), `BUZZ_TRANSPORT`/`transport` (`auto`, `websocket`, `poll`), `BUZZ_POLL_INTERVAL`
(4 s), `BUZZ_REQUIRE_MENTION` (true), `BUZZ_ALLOWED_USERS`/`BUZZ_REACTION_ONLY_USERS` (npub or hex),
`BUZZ_AUTH_TAG` (NIP-OA), `BUZZ_REPLY_IN_THREAD`/`BUZZ_REPLY_TO_MODE`, `attachment_hosts`. The
environment wins over the platform's block, as on `main`.

`connect` asks the CLI who we are (`users get`) and which conversations exist (`channels list`,
`dms list`), and puts each watched one at its cursor (`cursors`, kept where `main` kept it) or at its
newest events. `listen` signs the relay's NIP-42 challenge (`nostr`) and subscribes to every
conversation from its cursor, or polls `messages get` when the socket cannot authenticate (`auto`)
or `poll` is set; events become messages in `inbound`, and each message is marked 👀 once handed on.
Out: `messages send` (Markdown, which Buzz renders; mentions of members resolved to tags) threaded
under the conversation's thread root, `messages edit`, `messages delete`, `reactions add`, files with
`--file`. 4,096 characters per message.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import tempfile
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.buzz import cursors as _cursors
from hermes.gateway.platforms.buzz import nostr
from hermes.gateway.platforms.buzz.client import Cli, Ran
from hermes.gateway.platforms.buzz.inbound import KINDS, Channel, Me, Policy, names_me, tags_me, translate
from hermes.gateway.platforms.buzz.settings import Settings, read
from hermes.gateway.platforms.http_client import Lost, NotSent, Web
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    MediaKind,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.buzz")

CAPS = AdapterCaps(max_len=4096, edit=True, delete=True, reactions=True, threads=True,
                   files=frozenset(MediaKind) - {MediaKind.STICKER})
LIMIT = 50
DISCOVER_EVERY = 5
AUTH_SECONDS = 20.0
IDLE_SECONDS = 300.0
MEMBERSHIP = "hermes-buzz-membership"
SEEN = "\U0001f440"
_UNRESOLVED = re.compile(r"mention '@(?P<name>[^']+)' does not match a current channel member")


class Unauthenticated(ConnectionError):
    """The relay's socket did not authenticate us (`auto` then polls instead)."""


class BuzzAdapter:
    caps = CAPS

    def __init__(self, cli: Cli, config: Settings, cursors: Path) -> None:
        self.cli = cli
        self.config = config
        self.cursor_file = cursors
        self.me = Me("")
        self.policy = Policy(config.relay, config.require_mention, config.allowed, config.reaction_only)
        self.channels: dict[str, Channel] = {}
        self.names: dict[str, str] = {}
        self.meta: dict[str, dict[str, Any]] = {}
        self.restricted: set[str] = set()
        self._restored: dict[str, Channel] | None = None
        self._people: dict[str, str] = {}
        self._members: dict[str, tuple[float, list[str]]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._ws: Any = None
        self._closing = False

    # --- connect ---------------------------------------------------------------------------------

    async def connect(self) -> Identity:
        self._closing = False
        ran = await self.cli.run("users", "get")
        if not ran.ok:
            if ran.code == 2:
                raise ConnectionError(f"Buzz: could not reach {self.config.relay}: {ran.error}")
            raise Fatal(f"Buzz: failed to fetch own profile from {self.config.relay} — {ran.error}")
        profile = next(iter(ran.rows()), {})
        if not profile.get("pubkey"):
            raise ConnectionError("Buzz: 'users get' returned no profile — is the key a member of this community?")
        pubkey = str(profile["pubkey"]).lower()
        self.me = Me(pubkey, nostr.npub(pubkey) or "", str(profile.get("display_name") or "").strip())
        listed = await self.cli.run("channels", "list")
        if not listed.ok:
            raise (ConnectionError if listed.code == 2 else Fatal)(f"Buzz: failed to list channels — {listed.error}")
        for row in listed.rows():
            if row.get("channel_id"):
                self.names[str(row["channel_id"])] = str(row.get("name") or row["channel_id"])
                self.meta[str(row["channel_id"])] = row
        watch = list(self.config.channels) or list(self.names)
        if not watch:
            raise Fatal("Buzz: no channels to watch (configure BUZZ_CHANNELS or join a channel)")
        if self._restored is None:
            self._restored = await asyncio.to_thread(_cursors.load, self.cursor_file, pubkey, self.config.relay)
        for channel_id in watch:
            if channel_id not in self.channels and channel_id not in self.restricted:
                await self._seed(channel_id, "group")
        await self._discover(seed=True)
        await self._save()
        return Identity(pubkey, self.me.name or self.me.npub[:16])

    async def _seed(self, channel_id: str, chat_type: str) -> None:
        """A conversation at its saved cursor, else marked up to its newest events (history is never
        answered; a conversation that cannot be read starts from now)."""
        restored = (self._restored or {}).pop(channel_id, None)
        if restored is not None:
            restored.chat_type = restored.chat_type or chat_type
            self.channels[channel_id] = restored
            return
        channel = self.channels[channel_id] = Channel(chat_type)
        ran = await self.cli.run("messages", "get", "--channel", channel_id, "--limit", str(LIMIT))
        if not ran.ok:
            log.warning("Buzz: could not seed channel %s — %s", channel_id, ran.error)
            channel.last_ts = int(time.time())
            return
        for event in ran.rows():
            if not event.get("id"):
                continue
            channel.see(str(event["id"]))
            channel.last_ts = max(channel.last_ts, int(event.get("created_at") or 0))
            channel.remember(str(event["id"]), str(event.get("pubkey") or "").lower(), event.get("content"))
            self._latch(channel_id, channel, event)

    def _latch(self, channel_id: str, channel: Channel, event: dict[str, Any]) -> None:
        if channel.chat_type == "dm" or not self._dm_shaped(channel_id):
            return
        content = event.get("content")
        if (int(event.get("kind") or 0) == 9 and str(event.get("pubkey") or "").lower() not in ("", self.me.pubkey)
                and tags_me(event, self.me) and isinstance(content, str) and not names_me(content, self.me)):
            channel.chat_type = "dm"

    def _dm_shaped(self, channel_id: str) -> bool:
        meta = self.meta.get(channel_id)
        return meta is not None and str(meta.get("name") or "").strip() == "DM" and not str(
            meta.get("description") or "").strip()

    async def _discover(self, *, seed: bool) -> list[str]:
        """Conversations joined since: DMs (`dms list`, or channels shaped like one) and, when every
        joined channel is watched, new channels. Returns the ones now watched for the first time."""
        before = set(self.channels)
        for dm in (await self.cli.run("dms", "list")).rows():
            dm_id = str(dm.get("dm_id") or "")
            if dm_id and dm_id not in self.channels and dm_id not in self.restricted:
                await self._adopt(dm_id, seed)
                self.names.setdefault(dm_id, "DM")
        listed = await self.cli.run("channels", "list")
        for row in listed.rows():
            channel_id = str(row.get("channel_id") or "")
            if not channel_id or channel_id in self.restricted:
                continue
            self.meta[channel_id] = row
            self.names.setdefault(channel_id, str(row.get("name") or channel_id))
            if self._dm_shaped(channel_id):
                if channel_id in self.channels:
                    self.channels[channel_id].chat_type = "dm"
                else:
                    await self._adopt(channel_id, seed)
            elif channel_id not in self.channels and not seed and not self.config.channels:
                await self._seed(channel_id, "group")
                log.info("Buzz: adopted newly joined channel %s (%s)", channel_id, self.names[channel_id])
        return [c for c in self.channels if c not in before]

    async def _adopt(self, channel_id: str, seed: bool) -> None:
        if seed:
            await self._seed(channel_id, "dm")
            return
        restored = (self._restored or {}).pop(channel_id, None)
        self.channels[channel_id] = restored or Channel("dm")

    async def _save(self) -> None:
        await asyncio.to_thread(_cursors.save, self.cursor_file, self.me.pubkey, self.config.relay, dict(self.channels))

    # --- in --------------------------------------------------------------------------------------

    async def listen(self, sink: Sink) -> None:
        if self.config.transport != "poll":
            try:
                await self._socket(sink)
            except Unauthenticated as error:
                if self.config.transport == "websocket" or self._closing:
                    raise
                log.info("Buzz: WebSocket transport unavailable (%s); polling every %.0f s", error,
                         self.config.poll_interval)
            else:
                return
        await self._poll(sink)

    async def _events(self, channel_id: str, events: list[dict[str, Any]], sink: Sink) -> None:
        channel = self.channels.get(channel_id)
        if channel is None:
            return
        mark = (channel.last_ts, len(channel.seen), next(reversed(channel.seen), None))
        for event in events:
            seen = translate(channel_id, channel, event, self.me, self.policy,
                             dm_shaped=self._dm_shaped(channel_id), name=self.names.get(channel_id))
            if seen.react:
                self._later(self._react(str(event.get("id")), SEEN))
            if seen.inbound is not None:
                await sink(replace(seen.inbound, sender=await self._sender(seen.inbound.sender)))
                self._later(self._react(seen.inbound.message_id, SEEN))
        if (channel.last_ts, len(channel.seen), next(reversed(channel.seen), None)) != mark:
            await self._save()

    async def _sender(self, sender: Sender) -> Sender:
        pubkey = sender.id or ""
        if pubkey not in self._people:
            profile = next(iter((await self.cli.run("users", "get", "--pubkey", pubkey)).rows()), {})
            name = str(profile.get("display_name") or "").strip()
            self._people[pubkey] = name or (nostr.npub(pubkey) or pubkey)[:16]
        return replace(sender, name=self._people[pubkey])

    def _later(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _poll(self, sink: Sink) -> None:
        sweeps = 0
        while not self._closing:
            await asyncio.sleep(self.config.poll_interval)
            sweeps += 1
            if sweeps % DISCOVER_EVERY == 0:
                await self._discover(seed=False)
            for channel_id in list(self.channels):
                channel = self.channels.get(channel_id)
                if channel is None:
                    continue
                args = ["messages", "get", "--channel", channel_id, "--limit", str(LIMIT)]
                ran = await self.cli.run(*args, *(["--since", str(channel.last_ts)] if channel.last_ts else []))
                if ran.ok:
                    await self._events(channel_id, ran.rows(), sink)
                else:
                    log.debug("Buzz: poll of channel %s failed — %s", channel_id, ran.error)

    async def _socket(self, sink: Sink) -> None:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidHandshake

        try:
            ws = await connect(socket_url(self.config.relay), open_timeout=AUTH_SECONDS, ping_interval=20,
                               ping_timeout=20, close_timeout=5, max_size=2_000_000)
        except (OSError, TimeoutError, InvalidHandshake, ValueError) as error:
            raise Unauthenticated(str(error)) from None
        self._ws = ws
        try:
            await self._authenticate(ws)
            subscriptions = await self._subscribe(ws, list(self.channels))
            subscriptions[MEMBERSHIP] = ""
            await _req(ws, MEMBERSHIP, {"kinds": [44100], "#p": [self.me.pubkey], "since": int(time.time()) - 1})
            await self._read(ws, subscriptions, sink)
        except ConnectionClosed as closed:
            if not self._closing:
                raise ConnectionError(f"Buzz relay closed the WebSocket ({closed})") from None
        finally:
            with contextlib.suppress(Exception):
                await ws.close()

    async def _authenticate(self, ws: Any) -> None:
        """NIP-42: the relay's challenge, our signed answer, its OK."""
        try:
            challenge = json.loads(await asyncio.wait_for(ws.recv(), AUTH_SECONDS))
        except (TimeoutError, ValueError):
            raise Unauthenticated("the relay sent no NIP-42 AUTH challenge") from None
        if not isinstance(challenge, list) or len(challenge) < 2 or challenge[0] != "AUTH":
            raise Unauthenticated("Buzz relay did not send a NIP-42 AUTH challenge")
        tag = nostr.auth_tag(self.cli.auth_tag) if self.cli.auth_tag else None
        event = nostr.auth_event(self.cli.key.reveal(), str(challenge[1]), socket_url(self.config.relay), tag)
        await ws.send(json.dumps(["AUTH", event], separators=(",", ":")))
        deadline = time.monotonic() + AUTH_SECONDS
        while True:
            try:
                answer = json.loads(await asyncio.wait_for(ws.recv(), max(deadline - time.monotonic(), 0.01)))
            except (TimeoutError, ValueError):
                raise Unauthenticated("the relay did not answer our NIP-42 AUTH") from None
            if isinstance(answer, list) and answer[:2] == ["OK", event["id"]] and len(answer) >= 4:
                if answer[2] is True:
                    return
                raise Unauthenticated(f"Buzz WebSocket AUTH rejected: {answer[3]}")
            if isinstance(answer, list) and answer and answer[0] in ("NOTICE", "CLOSED"):
                raise Unauthenticated(f"Buzz WebSocket AUTH failed: {answer[-1]}")

    async def _subscribe(self, ws: Any, channel_ids: list[str], first: int = 0) -> dict[str, str]:
        """One subscription per conversation from its cursor (inclusive `since`, repeats dropped by
        id); a conversation without one is new, so its whole recent history is its conversation."""
        subscriptions: dict[str, str] = {}
        for index, channel_id in enumerate(channel_ids, start=first):
            channel = self.channels[channel_id]
            wanted: dict[str, Any] = {"kinds": sorted(KINDS), "#h": [channel_id]}
            wanted |= {"since": max(channel.last_ts - 1, 0)} if channel.last_ts else {"limit": LIMIT}
            subscriptions[f"hermes-buzz-{index}"] = channel_id
            await _req(ws, f"hermes-buzz-{index}", wanted)
        return subscriptions

    async def _read(self, ws: Any, subscriptions: dict[str, str], sink: Sink) -> None:
        every = max(self.config.poll_interval * DISCOVER_EVERY, 1.0)
        next_sweep, quiet_since = time.monotonic() + every, time.monotonic()
        while not self._closing:
            wait = min(next_sweep - time.monotonic(), IDLE_SECONDS - (time.monotonic() - quiet_since))
            try:
                raw = await asyncio.wait_for(ws.recv(), max(wait, 0.01))
                quiet_since = time.monotonic()
            except TimeoutError:
                if time.monotonic() - quiet_since >= IDLE_SECONDS:
                    raise ConnectionError(f"no WebSocket frame for {IDLE_SECONDS:.0f}s") from None
                next_sweep = time.monotonic() + every
                await self._grow(ws, subscriptions)
                continue
            try:
                frame = json.loads(raw)
            except ValueError:
                continue
            if isinstance(frame, list) and frame:
                await self._frame(ws, subscriptions, frame, sink)

    async def _grow(self, ws: Any, subscriptions: dict[str, str]) -> None:
        added = await self._discover(seed=False)
        if added:
            subscriptions |= await self._subscribe(ws, added, first=len(subscriptions) + 1000)
            log.info("Buzz: subscribed to new conversation(s) %s", ", ".join(added))

    async def _frame(self, ws: Any, subscriptions: dict[str, str], frame: list[Any], sink: Sink) -> None:
        kind = frame[0]
        if kind == "EVENT" and len(frame) >= 3 and isinstance(frame[2], dict):
            if frame[1] == MEMBERSHIP:
                await self._grow(ws, subscriptions)
            elif channel_id := subscriptions.get(str(frame[1])):
                await self._events(channel_id, [frame[2]], sink)
        elif kind == "CLOSED":
            detail, closed = str(frame[-1]), subscriptions.get(str(frame[1]) if len(frame) > 1 else "")
            if not closed or not any(m in detail.lower() for m in ("restricted", "not a channel member",
                                                                    "auth-required")):
                raise ConnectionError(detail)
            log.warning("Buzz: relay permanently rejected channel %s (%s) — removing it from the watch list",
                        closed, detail)
            self.restricted.add(closed)
            subscriptions.pop(str(frame[1]), None)
            self.channels.pop(closed, None)
        elif kind == "NOTICE":
            log.warning("Buzz: relay notice: %s", frame[-1])

    # --- out -------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    def _reply(self, target: ReplyTarget) -> list[str]:
        anchor = target.chat.thread_id or target.reply_to
        return ["--reply-to", anchor] if anchor and not self.config.flat else []

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat.chat_id
        if out.file is not None:
            path = Path(out.file.path)
            if not path.is_file():
                return SendResult.refused("Media file not found")
            args = ["messages", "send", "--channel", chat, "--file", str(path), "--content", "-"]
            content, shown = out.file.caption or "", path
        else:
            if not out.text:
                return SendResult.refused("Empty message")
            args, content, shown = ["messages", "send", "--channel", chat, "--content", "-"], out.text, None
        ran = await self._publish([*args, *self._reply(out.target)], content, await self._mentions(chat, content))
        return self._receipt(chat, ran, content, shown)

    async def _publish(self, args: list[str], content: str, mentions: list[str]) -> Ran:
        """`messages send`, and when the CLI refuses before publishing because of a mention: once
        without the tags, once with the unresolvable `@name` made plain text, once tagging only us
        (which turns unknown names into text)."""
        tags = [part for pubkey in mentions for part in ("--mention", pubkey)]
        ran = await self.cli.run(*args, *tags, stdin=content)
        if ran.ok:
            return ran
        if tags and "not channel members" in ran.err:
            ran = await self.cli.run(*args, stdin=content)
            if ran.ok:
                return ran
        escaped = _escape_mention(content, ran.err)
        if escaped is not None:
            ran = await self.cli.run(*args, stdin=escaped)
            if ran.ok:
                return ran
        if "does not match a current channel member" in ran.err and self.me.pubkey:
            ran = await self.cli.run(*args, "--mention", self.me.pubkey, stdin=content)
        return ran

    def _receipt(self, chat: str, ran: Ran, content: str, shown: Path | None) -> SendResult:
        if not ran.ok:
            error = ran.error.replace(str(shown), shown.name) if shown is not None else ran.error
            return SendResult.refused(error)
        data = ran.json({})
        event_id = str(data.get("event_id") or "").strip() if isinstance(data, dict) else ""
        if not isinstance(data, dict) or data.get("accepted") is not True or not event_id:
            detail = data.get("message") if isinstance(data, dict) and data.get("accepted") is False else None
            return SendResult.refused(str(detail or "invalid CLI response")[:900])
        channel = self.channels.get(chat)
        if channel is not None:
            channel.see(event_id)
            channel.remember(event_id, self.me.pubkey, content)
        return SendResult.ok(event_id)

    async def _mentions(self, chat: str, content: str) -> list[str]:
        """Members named `@Name` in the text, tagged so they are notified; a name two members share
        tags nobody; longer names first."""
        if "@" not in content:
            return []
        names: dict[str, tuple[str, list[str]]] = {}
        for pubkey in await self._channel_members(chat):
            if pubkey == self.me.pubkey:
                continue
            name = (await self._sender(Sender(ids.user_id(pubkey)))).name or ""
            if name and not name.startswith("npub1"):
                names.setdefault(name.lower(), (name, []))[1].append(pubkey)
        found: list[str] = []
        text = content
        for key in sorted(names, key=len, reverse=True):
            shown, pubkeys = names[key]
            pattern = re.compile(r"(?<![\w@])@" + re.escape(shown) + r"(?!\w)", re.IGNORECASE)
            if pattern.search(text):
                found += [pubkeys[0]] if len(pubkeys) == 1 and pubkeys[0] not in found else []
                text = pattern.sub("\x00", text)
        return found

    async def _channel_members(self, chat: str) -> list[str]:
        cached = self._members.get(chat)
        if cached is not None and time.monotonic() - cached[0] < 60.0:
            return cached[1]
        pubkeys: list[str] = []
        for row in (await self.cli.run("channels", "members", "--channel", chat)).rows():
            pubkey = str(row.get("pubkey") or "").lower()
            pubkeys += [pubkey] if pubkey and pubkey not in pubkeys else []
        self._members[chat] = (time.monotonic(), pubkeys)
        return pubkeys

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Buzz shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        if not out.text:
            return SendResult.refused("Empty message")
        # `messages edit` takes the text literally (no stdin); `=` keeps a leading `-` from being a flag.
        ran = await self.cli.run("messages", "edit", "--event", message_id, f"--content={out.text}")
        if not ran.ok:
            return SendResult.refused(ran.error)
        data = ran.json({})
        channel = self.channels.get(out.target.chat.chat_id)
        if isinstance(data, dict) and data.get("event_id") and channel is not None:
            channel.see(str(data["event_id"]))
        accepted = not isinstance(data, dict) or data.get("accepted", True)
        return SendResult.ok(message_id) if accepted else SendResult.refused("edit not accepted")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        ran = await self.cli.run("messages", "delete", "--event", message_id)
        data = ran.json({})
        if ran.ok and isinstance(data, dict) and data.get("event_id") and chat.chat_id in self.channels:
            self.channels[chat.chat_id].see(str(data["event_id"]))
        return ran.ok and (not isinstance(data, dict) or bool(data.get("accepted", True)))

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        if emoji:
            await self._react(message_id, emoji)

    async def _react(self, message_id: str, emoji: str) -> None:
        ran = await self.cli.run("reactions", "add", "--event", message_id, "--emoji", emoji)
        if not ran.ok:
            log.debug("Buzz: reaction on %s failed — %s", message_id[:12], ran.error)

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        ref = json.loads(media.ref)
        if "relay_media" in ref:
            return await self._relay_file(str(ref["relay_media"]), limit)
        return await fetch_attachment(ref, self.config.origins, limit)

    async def _relay_file(self, url: str, limit: int) -> bytes:
        with tempfile.TemporaryDirectory(prefix="hermes-buzz-media-") as folder:
            target = Path(folder) / "media.bin"
            ran = await self.cli.run("media", "get", "-o", str(target), url)
            if not ran.ok or not target.is_file():
                raise LookupError(f"buzz media get failed: {ran.error}")
            if target.stat().st_size > limit:
                raise ValueError(f"the file is larger than {limit} bytes")
            return await asyncio.to_thread(target.read_bytes)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closing = True
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()


async def fetch_attachment(ref: dict[str, Any], origins: frozenset[tuple[str, int]], limit: int) -> bytes:
    """A NIP-94 file from an origin we trust, no redirects, exactly its declared size and SHA-256."""
    parts = urlsplit(str(ref["url"]))
    origin = ((parts.hostname or "").lower().rstrip("."), parts.port or 443)
    if parts.scheme != "https" or origin not in origins:
        raise PermissionError(f"Buzz: refusing an attachment from the untrusted origin {origin[0]}:{origin[1]}")
    size = int(ref["size"])
    if size > limit:
        raise ValueError(f"the file is larger than {limit} bytes")
    try:
        reply = await Web(timeout=30.0).request("GET", str(ref["url"]), headers={"Accept-Encoding": "identity"},
                                                limit=size)
    except (NotSent, Lost) as error:
        raise LookupError(f"Buzz attachment download failed: {error}") from None
    declared = reply.headers.get("content-length")
    if reply.status != 200 or (declared is not None and declared != str(size)):
        raise LookupError(f"Buzz attachment download answered HTTP {reply.status}")
    if len(reply.body) != size or hashlib.sha256(reply.body).hexdigest() != ref["sha256"]:
        raise ValueError("Buzz attachment does not match its declared size and SHA-256")
    return reply.body


def socket_url(relay: str) -> str:
    parts = urlsplit(relay.strip())
    scheme = {"http": "ws", "https": "wss"}.get(parts.scheme, parts.scheme)
    if scheme not in ("ws", "wss") or not parts.netloc:
        raise ValueError("Buzz relay URL must use http(s) or ws(s)")
    return urlunsplit((scheme, parts.netloc, parts.path or "", parts.query, ""))


async def _req(ws: Any, subscription: str, wanted: dict[str, Any]) -> None:
    await ws.send(json.dumps(["REQ", subscription, wanted], separators=(",", ":")))


def _escape_mention(content: str, error: str) -> str | None:
    """An `@name` the CLI could not resolve, made plain text by a zero-width space after the `@`."""
    match = _UNRESOLVED.search(error or "")
    if not match:
        return None
    token = re.compile(rf"(?<!\S)@{re.escape(match.group('name'))}(?=$|[^A-Za-z0-9._-])", re.IGNORECASE)
    escaped, count = token.subn(lambda m: "@​" + m.group(0)[1:], content)
    return escaped if count else None


def create(settings: PlatformSettings, home: Home) -> BuzzAdapter:
    config = read(settings)
    cli = Cli(config.cli_path, config.relay, config.key, config.auth_tag, settings.secrets)
    return BuzzAdapter(cli, config, _cursors.path_in(home.path))

