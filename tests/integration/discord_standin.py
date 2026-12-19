"""A local stand-in for Discord: the REST API and the Gateway WebSocket, enough to run a real gateway against.

Shapes follow Discord's public API reference (v10) and what `main`'s adapter (discord.py 2.7.1)
sends and reads. One guild "Team" (500) with a text channel `#general` (700) holding a thread
(800), a channel `#chat` (701) and a forum `#ideas` (702); a DM channel (610) with Alice (111);
the bot is 900.

The WebSocket speaks HELLO, IDENTIFY (READY, then GUILD_CREATE), heartbeats and RESUME: a resumed
session gets every event after the client's sequence number (or, with `replay_from`, from an
earlier one, as Discord's at-least-once delivery may), then RESUMED. A bad token closes with
4004, privileged intents not granted with 4014. `drop()` cuts the connection. Frames are
compressed as the client asks (`zlib-stream`, `zstd-stream`), so discord.py can connect too.

REST records every call (`calls`), keeps messages per channel (`messages`), honours `nonce` with
`enforce_nonce`, opens threads from messages (a second time answers 160004), and can be told to
answer a route's next calls with an error (`refuse`, e.g. a 429 with `retry_after`).
"""

import base64
import email.parser
import email.policy
import itertools
import json
import mimetypes
import re
import threading
import time
import zlib
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from websockets.sync.server import ServerConnection, serve

_USER = {"discriminator": "0", "avatar": None}
BOT: dict[str, Any] = {"id": "900", "username": "hermes", "global_name": "Hermes", "bot": True, **_USER}
ALICE: dict[str, Any] = {"id": "111", "username": "alice", "global_name": "Alice", **_USER}
BOB: dict[str, Any] = {"id": "222", "username": "bob", "global_name": "Bob", **_USER}
OTHER_BOT: dict[str, Any] = {"id": "333", "username": "otherbot", "global_name": None, "bot": True, **_USER}
GUILD, GENERAL, CHAT, FORUM, DM, OLD_THREAD, LOUNGE = "500", "700", "701", "702", "610", "800", "703"
USERS = {u["id"]: u for u in (ALICE, BOB)}


def _text_channel(channel_id: str, name: str, topic: str | None, position: int) -> dict[str, Any]:
    return {"id": channel_id, "type": 0, "name": name, "guild_id": GUILD, "topic": topic, "position": position,
            "permission_overwrites": [], "nsfw": False, "parent_id": None, "rate_limit_per_user": 0,
            "last_message_id": None}


def _thread(thread_id: str, name: str | None, parent: str, owner: str) -> dict[str, Any]:
    return {"id": thread_id, "type": 11, "name": name, "parent_id": parent, "guild_id": GUILD, "owner_id": owner,
            "message_count": 0, "member_count": 1, "rate_limit_per_user": 0, "last_message_id": None,
            "thread_metadata": {"archived": False, "auto_archive_duration": 1440, "locked": False,
                                "archive_timestamp": "2026-12-10T00:00:00+00:00"}}


def _snowflakes() -> itertools.count[int]:
    return itertools.count(((int(time.time() * 1000) - 1420070400000) << 22) + 1)


class StandIn:
    def __init__(self, token: str, *, privileged: bool = True, heartbeat_ms: int = 45000) -> None:
        self.token = token
        self.privileged = privileged
        self.heartbeat_ms = heartbeat_ms
        self.lock = threading.Condition()
        self.ids = _snowflakes()
        self.guild = {"id": GUILD, "name": "Team", "premium_tier": 0}
        self.channels: dict[str, dict[str, Any]] = {
            GENERAL: _text_channel(GENERAL, "general", "talk here", 0),
            CHAT: _text_channel(CHAT, "chat", None, 1),
            FORUM: {**_text_channel(FORUM, "ideas", "post ideas", 2), "type": 15, "available_tags": []},
            DM: {"id": DM, "type": 1, "recipients": [ALICE], "last_message_id": None},
            OLD_THREAD: _thread(OLD_THREAD, "older talk", GENERAL, ALICE["id"]),
            LOUNGE: {**_text_channel(LOUNGE, "Lounge", None, 3), "type": 2, "bitrate": 64000, "user_limit": 0,
                     "rtc_region": None},
        }
        self.voice: Any = None   # a `discord_voice_standin.VoiceServer` where a test needs voice
        self.closers: list[Any] = []   # what a test set up around this stand-in, undone at `close`
        self.voice_states: dict[str, str | None] = {}   # user id -> the voice channel they are in
        self.bot_voice: list[dict[str, Any]] = []        # the bot's voice state updates (gateway op 4)
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.refusals: dict[tuple[str, str], deque[tuple[int, dict[str, Any], dict[str, str]]]] = {}
        self.files: dict[str, bytes] = {}
        self.commands: list[dict[str, Any]] = []
        self.identifies = 0
        self.resumes = 0
        self.session: str | None = None
        self.log: list[dict[str, Any]] = []
        self.replay_seq: int | None = None
        self._conn: ServerConnection | None = None
        self._compress: Any = None
        self._send_lock = threading.Lock()
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.ws = serve(self._socket, "127.0.0.1", 0)
        threading.Thread(target=self.ws.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.http.server_address[1]}"

    @property
    def api(self) -> str:
        return f"{self.url}/api/v10"

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.ws.socket.getsockname()[1]}"

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()
        self.ws.shutdown()
        if self.voice is not None:
            self.voice.close()
        for undo in reversed(self.closers):
            undo()

    # --- what a test does ---------------------------------------------------------------------

    def user_says(self, text: str, *, channel: str = DM, author: dict[str, Any] | None = None,
                  mentions: list[dict[str, Any]] | None = None, kind: int = 0, reply_to: str | None = None,
                  attachments: list[dict[str, Any]] | None = None, nick: str | None = None, flags: int = 0) -> str:
        """A user posts; Discord dispatches MESSAGE_CREATE. Returns the message id."""
        author = author or ALICE
        message_id = str(next(self.ids))
        data: dict[str, Any] = {
            "id": message_id, "channel_id": channel, "author": author, "content": text, "type": kind,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000000+00:00", time.gmtime()), "edited_timestamp": None,
            "tts": False, "mention_everyone": False, "mentions": mentions or [], "mention_roles": [],
            "attachments": attachments or [], "embeds": [], "pinned": False, "flags": flags, "components": []}
        if self.channels.get(channel, {}).get("guild_id"):
            data["guild_id"] = GUILD
            data["member"] = {"nick": nick, "roles": [], "joined_at": "2024-01-01T00:00:00+00:00", "deaf": False,
                              "mute": False, "flags": 0}
        if reply_to is not None:
            data["message_reference"] = {"message_id": reply_to, "channel_id": channel, "type": 0}
            data["referenced_message"] = self.find(reply_to)
        with self.lock:
            self.messages.setdefault(channel, []).append(data)
        self.dispatch("MESSAGE_CREATE", data)
        return message_id

    def attachment(self, name: str, data: bytes, content_type: str) -> dict[str, Any]:
        key = f"{next(self.ids)}/{name}"
        self.files[key] = data
        return {"id": key.split("/")[0], "filename": name, "size": len(data), "content_type": content_type,
                "url": f"{self.url}/attachments/{key}", "proxy_url": f"{self.url}/attachments/{key}"}

    def say(self, spec: dict[str, Any]) -> str:
        """`user_says` from a JSON spec (`text`, `channel`, `flags`, `attachment`: `name`, `content_type`,
        `data_b64` and any other attachment fields), as `POST /__say` takes it: a test whose bot runs in
        another process makes Alice write without reaching into this one."""
        attachments = []
        if spec.get("attachment"):
            given = dict(spec["attachment"])
            data = base64.b64decode(given.pop("data_b64"))
            made = self.attachment(given.pop("name"), data, given.pop("content_type"))
            attachments.append(made | given)
        return self.user_says(str(spec.get("text") or ""), channel=str(spec.get("channel") or DM),
                              attachments=attachments, flags=int(spec.get("flags") or 0))

    def interaction(self, kind: int, data: dict[str, Any], *, channel: str = DM,
                    user: dict[str, Any] | None = None, message: dict[str, Any] | None = None) -> str:
        """A slash command (2) or a button press (3)."""
        user = user or ALICE
        interaction_id = str(next(self.ids))
        payload: dict[str, Any] = {"id": interaction_id, "application_id": BOT["id"], "type": kind, "data": data,
                                   "channel_id": channel, "channel": dict(self.channels[channel]),
                                   "token": f"tok-{interaction_id}", "version": 1,
                                   "attachment_size_limit": 10 * 1024 * 1024}
        if self.channels[channel].get("guild_id"):
            payload["guild_id"] = GUILD
            payload["member"] = {"user": user, "nick": None, "roles": []}
        else:
            payload["user"] = user
        if message is not None:
            payload["message"] = message
        self.dispatch("INTERACTION_CREATE", payload)
        return interaction_id

    def refuse(self, method: str, path: str, status: int, body: dict[str, Any],
               headers: dict[str, str] | None = None) -> None:
        """Answer the next `method` on a path matching the regex `path` with this error."""
        with self.lock:
            self.refusals.setdefault((method, path), deque()).append((status, body, headers or {}))

    def sent(self, channel: str | None = None) -> list[dict[str, Any]]:
        """Messages the bot posted, in order (in *channel* when given)."""
        with self.lock:
            return [m for cid, items in self.messages.items() if channel in (None, cid)
                    for m in items if m["author"]["id"] == BOT["id"]]

    def called(self, method: str, pattern: str) -> list[Any]:
        with self.lock:
            return [body for m, path, body in self.calls if m == method and re.fullmatch(pattern, path)]

    def find(self, message_id: str) -> dict[str, Any] | None:
        with self.lock:
            return next((m for items in self.messages.values() for m in items if m["id"] == message_id), None)

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; calls: {[c[:2] for c in self.calls][-30:]}")
                self.lock.wait(min(remaining, 0.1))

    def connected(self, timeout: float = 30) -> None:
        self.wait(lambda: self.identifies + self.resumes > 0 and self._conn is not None, timeout)

    def drop(self, code: int = 4000) -> None:
        """Cut the WebSocket, as a network hiccup would; the client resumes."""
        conn = self._conn
        if conn is not None:
            conn.close(code, "dropped")

    # --- the Gateway WebSocket ----------------------------------------------------------------

    def dispatch(self, kind: str, data: dict[str, Any]) -> None:
        """Number the event and send it, so the client sees sequence numbers in order."""
        with self._send_lock:
            with self.lock:
                frame = {"op": 0, "t": kind, "s": len(self.log) + 1, "d": data}
                self.log.append(frame)
                conn = self._conn
                self.lock.notify_all()
            if conn is not None:
                self._write(conn, frame)

    def _send(self, conn: ServerConnection, frame: dict[str, Any]) -> None:
        with self._send_lock:
            self._write(conn, frame)

    def _write(self, conn: ServerConnection, frame: dict[str, Any]) -> None:
        text = json.dumps(frame)
        try:
            conn.send(text if self._compress is None else self._compress(text.encode()))
        except Exception:
            return

    def _socket(self, conn: ServerConnection) -> None:
        query = conn.request.path if conn.request is not None else ""
        self._compress = _compressor(query)
        self._send(conn, {"op": 10, "s": None, "t": None, "d": {"heartbeat_interval": self.heartbeat_ms}})
        try:
            for raw in conn:
                frame = json.loads(raw)
                op = frame.get("op")
                if op == 1:
                    self._send(conn, {"op": 11, "s": None, "t": None, "d": None})
                elif op == 2:
                    self._identify(conn, frame.get("d") or {})
                elif op == 6:
                    self._resume(conn, frame.get("d") or {})
                elif op == 4:
                    self._bot_voice(frame.get("d") or {})
        except Exception:
            pass
        finally:
            with self.lock:
                if self._conn is conn:
                    self._conn = None
                self.lock.notify_all()

    def _identify(self, conn: ServerConnection, data: dict[str, Any]) -> None:
        if data.get("token") != self.token:
            conn.close(4004, "Authentication failed.")
            return
        if int(data.get("intents") or 0) & (1 << 15 | 1 << 1) and not self.privileged:
            conn.close(4014, "Disallowed intent(s).")
            return
        with self.lock:
            self.identifies += 1
            self.session = f"session-{self.identifies}"
            self.log = []
            self._conn = conn
        self.dispatch("READY", {"v": 10, "user": BOT, "guilds": [{"id": GUILD, "unavailable": True}],
                                "session_id": self.session, "resume_gateway_url": self.ws_url,
                                "application": {"id": BOT["id"], "flags": 0}, "private_channels": [],
                                "shard": [0, 1]})
        everyone = {"id": GUILD, "name": "@everyone", "permissions": "2248473465835073", "position": 0, "color": 0,
                    "hoist": False, "managed": False, "mentionable": False, "flags": 0}
        me = {"user": BOT, "roles": [], "joined_at": "2024-01-01T00:00:00+00:00", "deaf": False, "mute": False,
              "flags": 0}
        with self.lock:   # who is in a voice channel already (`voice_states`), with their member
            voice = [self._voice_state(USERS[user], channel, f"session-{user}")
                     for user, channel in self.voice_states.items() if channel is not None and user in USERS]
        members = [me] + [{k: v for k, v in state["member"].items()} for state in voice]
        self.dispatch("GUILD_CREATE", {**self.guild, "unavailable": False, "member_count": 3, "members": members,
                                       "roles": [everyone], "emojis": [], "stickers": [],
                                       "voice_states": [{k: v for k, v in state.items() if k != "member"}
                                                        for state in voice],
                                       "presences": [], "large": False, "joined_at": "2024-01-01T00:00:00+00:00",
                                       "channels": [c for c in self.channels.values() if c.get("guild_id")
                                                    and c["type"] not in (11, 12)],
                                       "threads": [c for c in self.channels.values() if c["type"] in (11, 12)]})

    def _resume(self, conn: ServerConnection, data: dict[str, Any]) -> None:
        if data.get("token") != self.token or data.get("session_id") != self.session:
            self._send(conn, {"op": 9, "s": None, "t": None, "d": False})
            return
        with self.lock:
            self.resumes += 1
            start = self.replay_seq if self.replay_seq is not None else int(data.get("seq") or 0)
            self.replay_seq = None
            missed = [f for f in self.log if f["s"] > start]
            self._conn = conn
            self.lock.notify_all()
        with self._send_lock:
            for frame in missed:
                self._write(conn, frame)
        self.dispatch("RESUMED", {})

    def user_joins_voice(self, user: dict[str, Any], channel: str | None = LOUNGE) -> None:
        """*user* joins (or with None leaves) a voice channel; Discord dispatches VOICE_STATE_UPDATE."""
        with self.lock:
            self.voice_states[user["id"]] = channel
        self.dispatch("VOICE_STATE_UPDATE", self._voice_state(user, channel, f"session-{user['id']}"))

    def _voice_state(self, user: dict[str, Any], channel: str | None, session: str) -> dict[str, Any]:
        return {"guild_id": GUILD, "channel_id": channel, "user_id": user["id"], "session_id": session,
                "deaf": False, "mute": False, "self_deaf": False, "self_mute": False, "self_video": False,
                "suppress": False, "request_to_speak_timestamp": None,
                "member": {"user": user, "roles": [], "joined_at": "2024-01-01T00:00:00+00:00", "deaf": False,
                           "mute": False, "flags": 0}}

    def _bot_voice(self, data: dict[str, Any]) -> None:
        """The bot asks to join or leave a voice channel: its voice state, then (joining) the voice server."""
        channel = str(data["channel_id"]) if data.get("channel_id") is not None else None   # discord.py: an int
        with self.lock:
            self.bot_voice.append({**data, "channel_id": channel})
            self.voice_states[BOT["id"]] = channel
            self.lock.notify_all()
        self.dispatch("VOICE_STATE_UPDATE", self._voice_state(BOT, channel, "bot-voice-session"))
        if channel is not None and self.voice is not None:
            self.dispatch("VOICE_SERVER_UPDATE", {"token": "voice-token", "guild_id": GUILD,
                                                  "endpoint": self.voice.endpoint})

    def replay_from(self, seq: int) -> None:
        """At the next resume, send every event after *seq* again, even those the client saw."""
        with self.lock:
            self.replay_seq = seq

    def seq_of(self, message_id: str) -> int:
        with self.lock:
            return next(f["s"] for f in self.log if f["t"] == "MESSAGE_CREATE" and f["d"]["id"] == message_id)

    # --- REST ---------------------------------------------------------------------------------

    def _rest(self, method: str, path: str, body: Any, files: dict[str, tuple[str, bytes, str]],
              auth: str | None) -> tuple[int, Any, dict[str, str]]:
        with self.lock:
            self.calls.append((method, path, body))
            self.lock.notify_all()
            for (m, pattern), queue in self.refusals.items():
                if m == method and re.fullmatch(pattern, path) and queue:
                    return queue.popleft()
        if not path.startswith(("/interactions/", "/webhooks/")) and auth != f"Bot {self.token}":
            return 401, {"message": "401: Unauthorized", "code": 0}, {}
        return self._route(method, path, body, files)

    def _route(self, method: str, path: str, body: Any, files: dict[str, tuple[str, bytes, str]]
               ) -> tuple[int, Any, dict[str, str]]:
        parts = path.strip("/").split("/")
        match method, parts:
            case "GET", ["gateway", "bot"]:
                return 200, {"url": self.ws_url, "shards": 1, "session_start_limit": {
                    "total": 1000, "remaining": 999, "reset_after": 0, "max_concurrency": 1}}, {}
            case "GET", ["gateway"]:
                return 200, {"url": self.ws_url}, {}
            case "GET", ["users", "@me"]:
                return 200, BOT, {}
            case "GET", ["oauth2", "applications", "@me"]:
                return 200, {"id": BOT["id"], "name": "Hermes", "description": "", "icon": None, "bot": BOT,
                             "bot_public": True, "bot_require_code_grant": False, "owner": ALICE,
                             "verify_key": "0" * 64, "flags": 0, "team": None}, {}
            case "GET", ["guilds", guild]:
                unknown = (404, {"code": 10004, "message": "Unknown Guild"}, {})
                return (200, self.guild, {}) if guild == GUILD else unknown
            case "GET", ["channels", channel]:
                found = self.channels.get(channel)
                return (200, found, {}) if found else (404, {"code": 10003, "message": "Unknown Channel"}, {})
            case "POST", ["channels", channel, "messages"]:
                return self._post(channel, body or {}, files)
            case "PATCH", ["channels", channel, "messages", message_id]:
                return self._edit(channel, message_id, body or {})
            case "DELETE", ["channels", channel, "messages", message_id]:
                with self.lock:
                    self.messages[channel] = [m for m in self.messages.get(channel, []) if m["id"] != message_id]
                return 204, None, {}
            case "POST", ["channels", channel, "messages", message_id, "threads"]:
                return self._thread(channel, message_id, body or {})
            case "POST", ["channels", channel, "threads"]:
                return self._forum_post(channel, body or {}, files)
            case ("POST", ["channels", _, "typing"]) | ("PUT" | "DELETE", ["channels", _, "messages", _, "reactions",
                                                                           _, "@me"]):
                return 204, None, {}
            case "POST", ["interactions", _, _, "callback"]:
                return 204, None, {}
            case ("PATCH" | "DELETE"), ["webhooks", _, _, "messages", "@original"]:
                return (200, {"id": "1"}, {}) if method == "PATCH" else (204, None, {})
            case "GET", ["applications", _, "commands"]:
                return 200, self.commands, {}
            case "PUT", ["applications", app, "commands"]:
                with self.lock:
                    self.commands = [{**c, "id": str(next(self.ids)), "application_id": app, "version": "1"}
                                     for c in body or []]
                return 200, self.commands, {}
        return 404, {"code": 0, "message": f"404: Not Found ({method} {path})"}, {}

    def _post(self, channel: str, body: dict[str, Any], files: dict[str, tuple[str, bytes, str]]
              ) -> tuple[int, Any, dict[str, str]]:
        if channel not in self.channels:
            return 404, {"code": 10003, "message": "Unknown Channel"}, {}
        content = str(body.get("content") or "")
        if len(content) > 2000:
            return 400, {"code": 50035, "message": "Invalid Form Body", "errors": {"content": {"_errors": [
                {"code": "BASE_TYPE_MAX_LENGTH", "message": "Must be 2000 or fewer in length."}]}}}, {}
        if not content and not files and not body.get("components"):
            return 400, {"code": 50006, "message": "Cannot send an empty message"}, {}
        with self.lock:
            if body.get("nonce") and body.get("enforce_nonce"):
                for message in self.messages.get(channel, []):
                    if message.get("nonce") == body["nonce"] and message["author"]["id"] == BOT["id"]:
                        return 200, message, {}
        message = self._message(channel, content, body, files)
        with self.lock:
            self.messages.setdefault(channel, []).append(message)
        event = message
        if "message_reference" in message:   # what was sent is kept; Discord's event names the channel too
            event = {**message, "message_reference": {"type": 0, **message["message_reference"], "channel_id": channel,
                                                      **({"guild_id": GUILD} if "guild_id" in message else {})}}
        self.dispatch("MESSAGE_CREATE", event)
        return 200, message, {}

    def _message(self, channel: str, content: str, body: dict[str, Any],
                 files: dict[str, tuple[str, bytes, str]]) -> dict[str, Any]:
        attachments = []
        for meta, (name, data, kind) in zip(body.get("attachments") or [{}] * len(files), files.values(),
                                            strict=False):
            key = f"{next(self.ids)}/{name}"
            self.files[key] = data
            # Discord types a file by its name, not by the part's Content-Type (which discord.py leaves generic).
            kind = mimetypes.guess_type(name)[0] or kind
            attachments.append({**meta, "id": key.split("/")[0], "filename": name, "size": len(data),
                                "content_type": kind, "url": f"{self.url}/attachments/{key}",
                                "proxy_url": f"{self.url}/attachments/{key}"})
        message = {"id": str(next(self.ids)), "channel_id": channel, "author": BOT, "content": content, "type": 0,
                   "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000000+00:00", time.gmtime()),
                   "edited_timestamp": None, "tts": False, "mention_everyone": False, "mention_roles": [],
                   "pinned": False, "mentions": [], "attachments": attachments, "embeds": [],
                   "flags": int(body.get("flags") or 0),
                   "components": body.get("components") or [], "nonce": body.get("nonce"),
                   "allowed_mentions": body.get("allowed_mentions")}
        if self.channels[channel].get("guild_id"):
            message["guild_id"] = GUILD
        if body.get("message_reference"):
            message["message_reference"] = body["message_reference"]
            message["type"] = 19
        return message

    def _edit(self, channel: str, message_id: str, body: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
        with self.lock:
            for message in self.messages.get(channel, []):
                if message["id"] == message_id:
                    message.update({k: v for k, v in body.items() if k in ("content", "components")})
                    return 200, message, {}
        return 404, {"code": 10008, "message": "Unknown Message"}, {}

    def _thread(self, channel: str, message_id: str, body: dict[str, Any]) -> tuple[int, Any, dict[str, str]]:
        with self.lock:
            if message_id in self.channels:
                return 400, {"code": 160004, "message": "A thread has already been created for this message"}, {}
            thread = _thread(message_id, body.get("name"), channel, BOT["id"])
            self.channels[message_id] = thread
        self.dispatch("THREAD_CREATE", {**thread, "newly_created": True})
        return 201, thread, {}

    def _forum_post(self, channel: str, body: dict[str, Any], files: dict[str, tuple[str, bytes, str]]
                    ) -> tuple[int, Any, dict[str, str]]:
        thread_id = str(next(self.ids))
        with self.lock:
            thread = _thread(thread_id, body.get("name"), channel, BOT["id"])
            self.channels[thread_id] = thread
        inner = body.get("message") or {}
        message = self._message(thread_id, str(inner.get("content") or ""), inner, files)
        message["id"] = thread_id
        with self.lock:
            self.messages.setdefault(thread_id, []).append(message)
        return 201, {**thread, "message": message}, {}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if self.path.startswith("/attachments/"):
                    data = standin.files.get(self.path[len("/attachments/"):])
                    self._answer(200 if data is not None else 404, data or b"", "application/octet-stream")
                    return
                if self.path == "/__say" and self.command == "POST":
                    said = standin.say(json.loads(raw))
                    self._answer(200, json.dumps({"id": said}).encode(), "application/json")
                    return
                if not self.path.startswith("/api/v10/"):
                    self._answer(404, b"{}", "application/json")
                    return
                body, files = _parse(self.headers.get("Content-Type") or "", raw)
                status, answer, headers = standin._rest(self.command, self.path[len("/api/v10"):].split("?")[0],
                                                        body, files, self.headers.get("Authorization"))
                data = b"" if answer is None else json.dumps(answer).encode()
                # Discord's empty answers (204) carry no JSON content type; discord.py parses by that header.
                self._answer(status, data, "application/json" if data else "text/plain", headers)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _any

            def _answer(self, status: int, data: bytes, kind: str, headers: dict[str, str] | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def _parse(kind: str, raw: bytes) -> tuple[Any, dict[str, tuple[str, bytes, str]]]:
    """A request body: JSON, or multipart with `payload_json` and `files[n]` parts."""
    if not raw:
        return None, {}
    if not kind.startswith("multipart/"):
        return json.loads(raw), {}
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        f"Content-Type: {kind}\r\n\r\n".encode() + raw)
    body: Any = None
    files: dict[str, tuple[str, bytes, str]] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        if name == "payload_json":
            body = json.loads(data)
        elif part.get_filename():
            files[str(name)] = (str(part.get_filename()), data, part.get_content_type())
    return body, files


def _compressor(path: str) -> Any:
    """The frame compressor the client asked for in its URL (`compress=`), or None."""
    if "compress=zlib-stream" in path:
        context = zlib.compressobj()
        return lambda data: context.compress(data) + context.flush(zlib.Z_SYNC_FLUSH)
    if "compress=zstd-stream" in path:
        from compression import zstd

        compressor = zstd.ZstdCompressor()
        return lambda data: compressor.compress(data, mode=zstd.ZstdCompressor.FLUSH_BLOCK)
    return None
