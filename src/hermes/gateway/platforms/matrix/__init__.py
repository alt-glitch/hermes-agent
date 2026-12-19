"""Matrix: the client-server API's `/sync` long poll in, room events out, through mautrix (`api`), as `main`.

Users configure `MATRIX_HOMESERVER` and either `MATRIX_ACCESS_TOKEN` (its user and device come
from `whoami`) or `MATRIX_USER_ID` + `MATRIX_PASSWORD` (logged in once per process as device
"Hermes Agent", `MATRIX_DEVICE_ID` kept); `MATRIX_HOME_ROOM` is the home room, `MATRIX_PROXY` a
proxy. Gating, threading and media options are read in `options` (`main`'s names).

End-to-end encryption is not served. `main` kept it in an optional `mautrix[encryption]` extra
(off by default) whose `python-olm` builds the archived libolm from source on every Python Hermes
runs on, so `MATRIX_E2EE_MODE=required` (or the legacy `MATRIX_ENCRYPTION=true`) keeps the
platform down with a `Fatal` that says so, `optional` serves unencrypted rooms with a warning, and
each encrypted room is named in the log the first time its events arrive undecryptable.

In: the first sync of a process is a full one; its messages are older than the start and dropped,
unless `catch_up_window_seconds` resumes from the saved cursor (`rooms.SyncToken`) and replays the
newest of them. Then each `/sync` waits up to 30 s; its events go through `inbound` and each
message to the sink before the next batch is asked for, so a crash replays a batch, which the
gateway's ledger drops (an event id is a message id). Invites are joined when the inviter may use
the bot (the gateway's own access rule); a direct invite is recorded in `m.direct`. A room's chat
is a DM (at most two members) or a group; a thread is its root event, real or opened on the
message itself.

Out: `PUT /rooms/{room}/send` with a fresh transaction id (mautrix's); a write whose answer was lost is
settled by sending it again with the same id, which the homeserver answers with the event it
already made (`resolve`). Text is `message_html.content` (Markdown body, HTML `formatted_body`, mentions),
15,000 characters per message (`main` counted UTF-8 bytes; see the report). Edits are
`m.replace`, deletes redactions, typing `PUT typing` (cleared once a message lands), reactions
`m.annotation` events (the previous one redacted five seconds later, as `main` did), choices as
reactions the bot seeds (`outbound.controls`), files through the content repository.
"""

import asyncio
import contextlib
import dataclasses
import logging
import mimetypes
import time
from collections.abc import Awaitable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.platforms.matrix import message_html, outbound
from hermes.gateway.platforms.matrix.api import Api, Refusal, write
from hermes.gateway.platforms.matrix.inbound import Reader
from hermes.gateway.platforms.matrix.options import Options
from hermes.gateway.platforms.matrix.rooms import Cursor, Rooms, SyncToken, Threads, store_dir
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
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
    Sender,
    SendResult,
    Settle,
    ids,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.matrix")

POLL_MS = 30_000
TYPING_MS = 30_000
REDACT_AFTER = 5.0
APPROVAL_EXPIRED = ("This approval prompt has expired. Run the command again if you still want to approve "
                    "it.")   # platform.matrix.approval.expired
KEPT = 512
PICTURES = 100   # `main` numbered a reply's whole batch of pictures, one message each
E2EE_REQUIRED = ("Matrix end-to-end encryption (MATRIX_E2EE_MODE=required) is not available in this version of "
                 "Hermes: encrypted rooms can be neither read nor answered. Set MATRIX_E2EE_MODE=off (or optional) "
                 "to serve the unencrypted rooms.")
_RETRIES = (2.0, 4.0, 8.0)


class MatrixAdapter:
    def __init__(self, options: Options, api: Api, reader: Reader, *, store: Path,
                 invites: Callable[[str], bool]) -> None:
        self.options = options
        self.api = api
        self.reader = reader
        self.rooms = reader.rooms
        self.store = store
        self.may_invite = invites
        files = frozenset({MediaKind.IMAGE, MediaKind.VIDEO, MediaKind.AUDIO, MediaKind.VOICE, MediaKind.DOCUMENT})
        settle = Settle(fast=options.batch, fast_len=1 << 30, short=options.batch, short_len=1 << 30,
                        long=options.batch, split=options.batch_split, split_len=max(100, options.max_len - 100))
        self.caps = AdapterCaps(max_len=options.max_len, length=Length.UTF8, edit=True, delete=True, typing=True,
                                typing_every=10.0,
                                reactions=options.reactions, threads=True, buttons=True, files=files, resolves=True,
                                settle=settle if options.batch > 0 else None, command_prefix="!",
                                image_links=ImageLinks.FILE, pictures=PICTURES)
        self.me = ""
        self.since: str | None = None
        self.cursor: SyncToken | None = None
        self.authenticated_media = False
        self._closed = asyncio.Event()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._joining: set[str] = set()
        self._refused_invites: set[str] = set()
        self._warned_encrypted: set[str] = set()
        self._lost: dict[str, tuple[str, str, dict[str, Any]]] = {}     # write key -> (room, txn, content)
        self._reacted: dict[str, str] = {}                               # message -> the bot's reaction event
        self._choices: dict[str, tuple[ChatRef, dict[str, str]]] = {}   # message -> (chat, emoji -> data)
        self._seeded: dict[str, list[str]] = {}   # message -> the reactions the bot seeded on it (event ids)

    # --- connection ------------------------------------------------------------------------------

    async def connect(self) -> Identity:
        if self.options.e2ee == "required":
            raise Fatal(E2EE_REQUIRED)
        if self.options.e2ee == "optional":
            log.warning("Matrix: E2EE is optional but not available in this version; continuing without "
                        "encrypted-room support")
        self._closed.clear()
        if self.api.token is None:
            await self._login()
        try:
            me = await self.api.whoami() or self.options.user_id
        except Refusal as refusal:
            if refusal.dead_token:
                raise Fatal(f"Matrix rejected the credentials (check MATRIX_ACCESS_TOKEN and MATRIX_HOMESERVER): "
                            f"{refusal}") from None
            raise ConnectionError(f"Matrix whoami failed: {refusal}") from None
        except (NotSent, Lost) as error:
            raise ConnectionError(f"Matrix homeserver unreachable: {error}") from None
        if not me:
            raise Fatal("Matrix did not say which user the access token belongs to; set MATRIX_USER_ID")
        self.me = self.reader.me = me
        self.api.identify(me)
        self.authenticated_media = await self.api.authenticated_media()
        self.cursor = SyncToken(self.store / "sync_token.json", me)
        return Identity(me, me)

    async def _login(self) -> None:
        if self.options.token:
            self.api.auth(self.options.token)
            return
        if not (self.options.user_id and self.options.password):
            raise Fatal("Matrix needs MATRIX_ACCESS_TOKEN, or MATRIX_USER_ID and MATRIX_PASSWORD")
        try:
            token = await self.api.login(self.options.user_id, self.options.password, self.options.device_id or None)
        except Refusal as refusal:
            if refusal.status in (400, 401, 403):
                raise Fatal(f"Matrix login failed for {self.options.user_id}: {refusal}") from None
            raise ConnectionError(f"Matrix login failed: {refusal}") from None
        except (NotSent, Lost) as error:
            raise ConnectionError(f"Matrix homeserver unreachable: {error}") from None
        self.api.auth(token)
        log.info("Matrix: logged in as %s", self.options.user_id)

    async def close(self) -> None:
        self._closed.set()
        for task in list(self._tasks):
            task.cancel()
        await self.api.close()

    # --- in ----------------------------------------------------------------------------------------

    async def listen(self, sink: Sink) -> None:
        while not self._closed.is_set():
            if self.since is None:
                data = await self._first_sync()
                if data is None:
                    return
                await self._absorb(data, sink)
                self.since = str(data.get("next_batch") or "") or None
                self._report_skipped("initial sync")
                continue
            try:
                data = await self._poll(self.since)
            except _CursorRejected as error:
                log.warning("Matrix: the homeserver forgot the sync position (%s); starting a fresh sync", error)
                self.since = None
                continue
            if data is None:
                return
            await self._absorb(data, sink)
            self.since = str(data.get("next_batch") or self.since)
            if self.options.catch_up and self.cursor is not None:
                await self.cursor.save(self.since)

    async def _poll(self, since: str | None, *, full_state: bool = False, wait_ms: int = POLL_MS,
                    timeout: float = POLL_MS / 1000 + 15) -> dict[str, Any] | None:
        """One `/sync`; None once closed. A rate limit is waited out here; a lost connection or a
        server error raises (the supervisor reconnects); a dead token is `Fatal`."""
        while True:
            poll = asyncio.ensure_future(self.api.sync(since=since, full_state=full_state, wait_ms=wait_ms,
                                                       timeout=timeout))
            closed = asyncio.ensure_future(self._closed.wait())
            done, _ = await asyncio.wait({poll, closed}, return_when=asyncio.FIRST_COMPLETED)
            if closed in done:
                poll.cancel()
                return None
            closed.cancel()
            try:
                data = poll.result()
            except Refusal as refusal:
                if refusal.dead_token:
                    raise Fatal(f"Matrix stopped accepting the access token: {refusal}") from None
                if refusal.limited:
                    await asyncio.sleep(refusal.wait.seconds if refusal.wait else 5.0)
                    continue
                if refusal.errcode == "M_UNKNOWN_POS" or (400 <= refusal.status < 500 and since is not None):
                    raise _CursorRejected(str(refusal)) from None
                raise ConnectionError(f"Matrix sync failed: {refusal}") from None
            except (NotSent, Lost) as error:
                raise ConnectionError(f"Matrix homeserver unreachable: {error}") from None
            if isinstance(data, dict):
                return data
            raise ConnectionError("Matrix sync answered with something that is not a sync response")

    async def _first_sync(self) -> dict[str, Any] | None:
        """The start of a process: from the saved cursor when catch-up is on, else a full sync."""
        self.reader.started = time.time()
        cursor = self.cursor.load() if self.cursor is not None and self.options.catch_up else None
        if self.cursor is not None and not self.options.catch_up:
            await asyncio.to_thread(self.cursor.remove)
        if cursor is not None:
            data = await self._resume(cursor)
            if data is not None:
                self.reader.exempt = catch_up(data, self.reader.started, self.options.catch_up, cursor, self.me)
                return data
        return await self._poll(None, full_state=True, wait_ms=10_000, timeout=40.0)

    async def _resume(self, cursor: Cursor) -> dict[str, Any] | None:
        for attempt in range(len(_RETRIES) + 1):
            try:
                return await self._poll(cursor.token, full_state=True, wait_ms=10_000, timeout=40.0)
            except _CursorRejected:
                log.warning("Matrix: saved catch-up cursor rejected; falling back to initial sync")
                return None
            except ConnectionError as error:
                if attempt == len(_RETRIES):
                    log.warning("Matrix: catch-up sync failed %d times; falling back to initial sync, so messages "
                                "sent while the gateway was offline are not replayed: %s", attempt + 1, error)
                    return None
                await asyncio.sleep(_RETRIES[attempt])
        return None

    async def _absorb(self, data: dict[str, Any], sink: Sink) -> None:
        self.rooms.absorb(data)
        rooms = _mapping(data.get("rooms"))
        for room_id, room in _mapping(rooms.get("join")).items():
            events = ((room or {}).get("timeline") or {}).get("events") or []
            if any(isinstance(e, dict) and e.get("type") == "m.room.message" for e in events) \
                    and self.rooms.rooms.get(room_id) and self.rooms.rooms[room_id].count is None:
                await self._members(room_id)
            for event in events:
                if isinstance(event, dict):
                    await self._event(room_id, event, sink)
        self._invites(_mapping(rooms.get("invite")))

    async def _event(self, room_id: str, event: dict[str, Any], sink: Sink) -> None:
        kind = event.get("type")
        if kind == "m.room.encrypted":
            self._warn_encrypted(room_id)
        elif kind == "m.reaction":
            pressed = self._pressed(room_id, event)
            if pressed is not None:
                await sink(pressed)
        elif kind == "m.room.message":
            seen = self.reader.admit(room_id, event)
            found = self.reader.read(seen) if seen is not None else None
            if found is None:
                return
            inbound, read = found
            if inbound.chat.thread_id:
                await self.reader.threads.mark(inbound.chat.thread_id)
            await sink(inbound)
            self._background(self._quiet(self.api.read(room_id, read), "read markers"))

    async def _members(self, room_id: str) -> None:
        with contextlib.suppress(Refusal, NotSent, Lost):
            self.rooms.learn_members(room_id, await self.api.joined_members(room_id))

    def _pressed(self, room_id: str, event: dict[str, Any]) -> Inbound | None:
        """A reaction on one of the bot's choice messages, as the press of that choice."""
        relates = (event.get("content") or {}).get("m.relates_to") or {}
        target = self._choices.get(str(relates.get("event_id") or ""))
        sender = str(event.get("sender") or "")
        if target is None or not sender or sender.lower() == self.me.lower() or not event.get("event_id"):
            return None
        chat, choices = target
        data = choices.get(outbound.key(str(relates.get("key") or "")))
        if data is None and outbound.key(str(relates.get("key") or "")) == outbound.key("❎"):
            data = choices.get(outbound.key("❌"))
        if data is None or chat.chat_id != room_id:
            return None
        stamp = event.get("origin_server_ts")
        return Inbound(chat=chat, sender=Sender(ids.user_id(sender), self.rooms.display_name(room_id, sender)),
                       message_id=ids.platform_message_id(str(event["event_id"])), text=data,
                       at=stamp / 1000 if isinstance(stamp, int) else time.time())

    def _warn_encrypted(self, room_id: str) -> None:
        if room_id in self._warned_encrypted:
            return
        self._warned_encrypted.add(room_id)
        log.warning("Matrix: dropping encrypted messages in %s: this version of Hermes has no E2EE decryptor, so "
                    "messages in encrypted rooms never reach the agent", room_id)

    def _report_skipped(self, phase: str) -> None:
        if self.reader.skipped:
            remedy = (f"those outside catch_up_window_seconds ({self.options.catch_up}s), before the saved sync "
                      "checkpoint, or over the replay cap were not delivered" if self.options.catch_up else
                      "any sent while the gateway was offline were not delivered; set "
                      "platforms.matrix.extra.catch_up_window_seconds to answer them after a restart")
            log.warning("Matrix: %s skipped %d message(s) older than startup; %s", phase, self.reader.skipped,
                        remedy)
            self.reader.skipped = 0

    # --- invites ---------------------------------------------------------------------------------

    def _invites(self, invited: dict[str, Any]) -> None:
        for room_id, room in invited.items():
            if room_id in self._joining or room_id in self.rooms.rooms:
                continue
            direct, inviter = self._invite_signal(room)
            if not inviter or not self.may_invite(inviter):
                if room_id not in self._refused_invites:
                    log.warning("Matrix: rejecting invite to %s from unauthorized user %s", room_id, inviter)
                    self._refused_invites.add(room_id)
                continue
            log.info("Matrix: invited to %s by %s; joining (is_direct=%s)", room_id, inviter, direct)
            self._joining.add(room_id)
            self._background(self._join(room_id, inviter if direct else None))

    def _invite_signal(self, room: Any) -> tuple[bool, str]:
        events = ((room or {}).get("invite_state") or {}).get("events") if isinstance(room, dict) else None
        for event in events if isinstance(events, list) else ():
            content = event.get("content") if isinstance(event, dict) else None
            if (isinstance(content, dict) and event.get("type") == "m.room.member"
                    and event.get("state_key") == self.me and content.get("membership") == "invite"):
                return bool(content.get("is_direct")), str(event.get("sender") or "")
        return False, ""

    async def _join(self, room_id: str, direct_with: str | None) -> None:
        try:
            await self.api.join(room_id)
            log.info("Matrix: joined %s", room_id)
            if direct_with:
                await self._record_direct(room_id, direct_with)
        except Refusal as refusal:
            log.warning("Matrix: error joining %s: %s", room_id, refusal)
            if "no servers" in refusal.error.lower() or "room not found" in refusal.error.lower():
                await self._quiet(self.api.leave(room_id), "leave")
                log.info("Matrix: declined dead invite to %s", room_id)
        except (NotSent, Lost) as error:
            log.warning("Matrix: could not join %s: %s", room_id, error)
        finally:
            self._joining.discard(room_id)

    async def _record_direct(self, room_id: str, user: str) -> None:
        with contextlib.suppress(Refusal, NotSent, Lost):
            direct = await self.api.direct()
            listed = direct.get(user)
            rooms: list[Any] = listed if isinstance(listed, list) else []
            if room_id not in rooms:
                direct[user] = [*rooms, room_id]
                await self.api.set_direct(direct)
            self.rooms.direct = self.rooms.direct | {room_id}

    # --- out ---------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        """What the homeserver measures: the plain body (the HTML rides beside it)."""
        return message_html.body_of(text)

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat
        if out.file is not None:
            return await self._send_file(out)
        if isinstance(out.native, OutPictures):
            return await self._send_pictures(out, out.native)
        if isinstance(out.native, OutApproval):
            text, choices = outbound.approval(out.native)
        else:
            legend, choices = outbound.controls(out.buttons) if out.buttons else ("", {})
            text = out.text + legend
        content = message_html.content(text, room_mentions=self.options.room_mentions)
        outbound.relate(content, out.target.reply_to, chat.thread_id)
        result = await self._put(chat.chat_id, "m.room.message", content, out.key)
        if result.outcome.value == "ok" and result.message_id:
            await self._quiet(self.api.typing(chat.chat_id, 0), "typing")
            if choices:
                await self._seed(chat, result.message_id, choices)
        return result

    async def _seed(self, chat: ChatRef, message_id: str, choices: dict[str, str]) -> None:
        self._choices[message_id] = (chat, {outbound.key(emoji): data for emoji, data in choices.items()})
        while len(self._choices) > KEPT:
            del self._choices[next(iter(self._choices))]
        seeded = self._seeded.setdefault(message_id, [])
        while len(self._seeded) > KEPT:
            del self._seeded[next(iter(self._seeded))]
        for emoji in choices:
            if made := await self._reaction(chat.chat_id, message_id, emoji):
                seeded.append(made)

    async def _resolved(self, out: Outbound, message_id: str, resolution: Resolution) -> SendResult:
        """A pressed card as `main`'s Matrix settled it: its words left as they are, the bot's seeded reactions
        redacted a little later (the presser's own stays); a card no longer waiting also gets `main`'s expiry
        note in reply to it (`_expire_matrix_approval_prompt`)."""
        chat = out.target.chat
        self._choices.pop(message_id, None)
        for reaction in self._seeded.pop(message_id, []):
            self._background(self._redact_later(chat.chat_id, reaction))
        if resolution.decision is not None:
            return SendResult.ok(message_id)
        content = message_html.content(APPROVAL_EXPIRED, room_mentions=self.options.room_mentions)
        outbound.relate(content, ids.platform_message_id(message_id), chat.thread_id)
        result = await self._put(chat.chat_id, "m.room.message", content, "")
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def _put(self, room: str, kind: str, content: dict[str, Any], key: str,
                   ident: str | None = None) -> SendResult:
        ident = ident or self.api.txn()
        answer = await write(self.api.send(room, kind, content, ident))
        if isinstance(answer, SendResult):
            if answer.outcome.value == "unknown" and key:
                self._lost[key] = (room, ident, content)
                while len(self._lost) > KEPT:
                    del self._lost[next(iter(self._lost))]
            return answer
        return SendResult.ok(answer)

    async def _send_file(self, out: Outbound) -> SendResult:
        assert out.file is not None
        path = Path(out.file.path)
        try:
            size = path.stat().st_size
        except OSError as error:
            return SendResult.refused(f"cannot read {path.name}: {error}")
        if size > self.options.max_media:
            return SendResult.refused(f"Media file exceeds Matrix limit ({size} > {self.options.max_media} bytes)")
        voice = await asyncio.to_thread(outbound.voice_file, path) if out.file.kind is MediaKind.VOICE else None
        data, name, meta = voice if voice else (await asyncio.to_thread(path.read_bytes), path.name, None)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        uri = await write(self.api.upload(data, name, mime))
        if isinstance(uri, SendResult):
            return SendResult.refused(f"upload of {name} failed: {uri.error}")
        content: dict[str, Any] = {"msgtype": outbound.MSGTYPES[out.file.kind], "body": out.file.caption or name,
                                   "info": {"mimetype": mime, "size": len(data)}, "url": uri}
        if meta is not None:
            content[_VOICE] = {}
            if "duration" in meta:
                content["info"]["duration"] = meta["duration"]
            if meta:
                content["org.matrix.msc1767.audio"] = meta
        outbound.relate(content, out.target.reply_to, out.target.chat.thread_id)
        return await self._put(out.target.chat.chat_id, "m.room.message", content, out.key)

    async def _send_pictures(self, out: Outbound, pictures: OutPictures) -> SendResult:
        """A reply's pictures, one message each, a caption numbered by its place (`alt (2/3)`), as `main`'s
        `send_multiple_images`; shown when any of them is (a failed one is logged, as `main` logged it)."""
        files = [item for item in pictures.items if isinstance(item, OutFile)]
        results: list[SendResult] = []
        for at, file in enumerate(files, start=1):
            caption = f"{file.caption} ({at}/{len(files)})" if file.caption and len(files) > 1 else file.caption
            one = dataclasses.replace(out, native=None, key=f"{out.key}:{at}" if out.key else "",
                                      file=dataclasses.replace(file, caption=caption))
            results.append(result := await self._send_file(one))
            if result.outcome.value != "ok":
                log.warning("matrix: picture %d/%d was not sent: %s", at, len(files), result.error)
        return next((r for r in results if r.outcome.value == "ok"), None) \
            or next((r for r in results if r.outcome.value == "unknown"), None) \
            or (results[-1] if results else SendResult.refused("no pictures to send"))

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Matrix shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            return await self._resolved(out, message_id, out.native.resolved)
        fresh = message_html.content(out.text, room_mentions=self.options.room_mentions)
        content: dict[str, Any] = {"msgtype": "m.text", "body": f"* {fresh['body']}", "m.new_content": fresh}
        if "m.mentions" in fresh:
            content["m.mentions"] = fresh["m.mentions"]
        if "formatted_body" in fresh:
            content["format"] = "org.matrix.custom.html"
            content["formatted_body"] = f"* {fresh['formatted_body']}"
        content["m.relates_to"] = {"rel_type": "m.replace", "event_id": message_id}
        if message_html.size(content) > message_html.CONTENT_BUDGET:
            content.pop("format", None)
            content.pop("formatted_body", None)
            room = max(0, message_html.CONTENT_BUDGET - message_html.size({**content, "body": ""}))
            content["body"] = "* " + fresh["body"].encode()[: room // 6].decode("utf-8", "ignore") + "…"
        result = await self._put(out.target.chat.chat_id, "m.room.message", content, "")
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return await self._quiet(self.api.redact(chat.chat_id, message_id), "redact")

    async def typing(self, chat: ChatRef) -> None:
        await self._quiet(self.api.typing(chat.chat_id, TYPING_MS), "typing")

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        """The bot's one reaction on a message (`main`'s 👀, then ✅ or ❌): the new one is sent, the
        old one redacted five seconds later so the reply lands first."""
        if not self.options.reactions:
            return
        previous = self._reacted.pop(message_id, None)
        if emoji:
            made = await self._reaction(chat.chat_id, message_id, emoji)
            if made:
                self._reacted[message_id] = made
                while len(self._reacted) > KEPT:
                    del self._reacted[next(iter(self._reacted))]
        if previous:
            self._background(self._redact_later(chat.chat_id, previous))

    async def _reaction(self, room: str, message_id: str, emoji: str) -> str | None:
        content = {"m.relates_to": {"rel_type": "m.annotation", "event_id": message_id, "key": emoji}}
        result = await self._put(room, "m.reaction", content, "")
        return result.message_id if result.outcome.value == "ok" else None

    async def _redact_later(self, room: str, event_id: str) -> None:
        await asyncio.sleep(REDACT_AFTER)
        await self._quiet(self.api.redact(room, event_id), "redact")

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        cap = min(limit, self.options.max_media)
        if media.size is not None and media.size > cap:
            raise ValueError(f"the file is larger than {cap} bytes")
        return await self.api.download(media.ref, cap, authenticated=self.authenticated_media)

    async def resolve(self, out: Outbound) -> SendResult:
        """Send the lost write again under its transaction id: the homeserver answers with the
        event it made from it, or makes it now."""
        lost = self._lost.pop(out.key, None) if out.key else None
        if lost is None:
            return SendResult.refused("no lost write under this key")
        room, ident, content = lost
        return await self._put(room, "m.room.message", content, out.key, ident)

    async def register(self, commands: Sequence[Command]) -> None:
        """Matrix has no command menu; the names make `!name` a command (`main`'s known commands)."""
        self.reader.commands = frozenset(command.name.lower() for command in commands)

    async def _quiet(self, work: Awaitable[None], what: str) -> bool:
        """A call whose failure is only logged (typing, read markers, redactions)."""
        try:
            await work
        except Refusal as refusal:
            log.debug("Matrix %s refused: %s", what, refusal)
            return False
        except (NotSent, Lost) as error:
            log.debug("Matrix %s failed: %s", what, error)
            return False
        return True

    def _background(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


class _CursorRejected(Exception):
    """The homeserver no longer knows the sync position."""


_VOICE = "org.matrix.msc3245.voice"


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def catch_up(data: dict[str, Any], started: float, window: int, cursor: Cursor, me: str) -> set[str]:
    """The messages a restart replays: the newest 20 per room and 100 overall, within the window
    and after the saved checkpoint, not the bot's own, and none from a room the bot (re)joined
    since (its history is not the bot's to answer)."""
    oldest = max(started - window, cursor.saved_at - 5)
    own = me.strip().casefold()
    chosen: list[tuple[float, str]] = []
    joined = ((data.get("rooms") or {}).get("join") or {}) if isinstance(data.get("rooms"), dict) else {}
    for room in joined.values():
        timeline = (room or {}).get("timeline") or {}
        events = [e for e in timeline.get("events") or () if isinstance(e, dict)]
        state = [e for e in ((room or {}).get("state") or {}).get("events") or () if isinstance(e, dict)]
        if any(_rejoined(e, own, cursor.saved_at) for e in events + state):
            continue
        found = sorted(((e.get("origin_server_ts", 0) / 1000, str(e["event_id"])) for e in events
                        if e.get("type") in ("m.room.message", "m.room.encrypted") and e.get("event_id")
                        and str(e.get("sender", "")).strip().casefold() != own
                        and oldest <= e.get("origin_server_ts", 0) / 1000 < started - 5), reverse=True)
        chosen.extend(found[:20])
    return {event for _, event in sorted(chosen, reverse=True)[:100]}


def _rejoined(event: dict[str, Any], own: str, saved_at: float) -> bool:
    raw = event.get("content")
    content: dict[str, Any] = raw if isinstance(raw, dict) else {}
    previous = ((event.get("unsigned") or {}).get("prev_content") or {}).get("membership")
    return (event.get("type") == "m.room.member" and str(event.get("state_key", "")).strip().casefold() == own
            and content.get("membership") == "join" and previous != "join"
            and event.get("origin_server_ts", 0) / 1000 >= saved_at - 5)


def create(settings: PlatformSettings, home: Home) -> MatrixAdapter:
    from hermes.gateway.inbound.access import Access, Verdict
    from hermes.gateway.pairing import PairingStore

    options = Options.parse(settings)
    if not options.homeserver:
        raise Fatal("Matrix needs MATRIX_HOMESERVER")
    if not options.token and not (options.user_id and options.password):
        raise Fatal("Matrix needs MATRIX_ACCESS_TOKEN, or MATRIX_USER_ID and MATRIX_PASSWORD")
    store = PairingStore(home.path)
    access = Access.build(settings, "MATRIX", approved=lambda user: store.is_approved("matrix", user))

    def may_invite(user: str) -> bool:
        return access.decide(ChatRef("matrix", ids.chat_id(user), ChatType.DM), Sender(ids.user_id(user))) \
            is Verdict.ALLOW

    rooms = Rooms()
    reader = Reader(options, rooms, Threads(home.path / "matrix_threads.json"))
    api = Api(options.homeserver, proxy=options.proxy)
    return MatrixAdapter(options, api, reader, store=store_dir(home.path), invites=may_invite)


__all__ = ["MatrixAdapter", "create"]
