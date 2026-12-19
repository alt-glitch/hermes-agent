"""A local stand-in for a Matrix homeserver's client-server API, scripted from the spec's shapes.

It knows one bot account (`@hermes:local`, access token `syt_good`, or password login), rooms with
members, names and an event stream. `/sync` long-polls: a call with `since` waits up to its timeout
for events after that position and answers `{"next_batch", "rooms": {"join", "invite", "leave"},
"account_data"}`; a call without it is a full sync (each room's state and its last events).
Everything the bot writes (`PUT /rooms/{id}/send/{type}/{txn}`, idempotent per transaction id as
homeservers are) lands in the room's timeline, so the bot sees its own echoes. `refuse` makes the
next sends fail (`M_LIMIT_EXCEEDED` with `retry_after_ms`, `M_FORBIDDEN`); `repeat_next_batch`
makes the next sync deliver its events twice, as a homeserver does when it did not see the
cursor advance. Media uploads are kept and served at `/_matrix/client/v1/media/download`.
"""

import itertools
import json
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

BOT = "@hermes:local"
TOKEN = "syt_good"
PASSWORD = "hunter2"


class StandIn:
    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.stream: list[tuple[str, dict[str, Any]]] = []      # (room, event), position = index + 1
        self.rooms: dict[str, dict[str, Any]] = {}
        self.invites: dict[str, dict[str, Any]] = {}
        self.direct: dict[str, list[str]] = {}
        self.txns: dict[str, str] = {}
        self.sent: list[tuple[str, str, dict[str, Any]]] = []    # (room, type, content) the bot wrote
        self.sent_ids: list[str] = []                             # their event ids, in the same order
        self.redacted: list[str] = []                             # event ids the bot redacted
        self.calls: list[tuple[str, str, Any]] = []
        self.refusals: deque[tuple[int, dict[str, Any]]] = deque()
        self.media: dict[str, tuple[bytes, str]] = {}
        self.repeat = False
        self.later: list[tuple[str, dict[str, Any]]] = []
        self.changes = 0
        self.syncs_with_since = 0
        self.ids = itertools.count(1)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # --- scripting ----------------------------------------------------------------------------------

    def room(self, room_id: str, members: dict[str, str], *, name: str | None = None) -> None:
        """A room the bot has joined, with its other members (user -> display name)."""
        with self.lock:
            self.rooms[room_id] = {"members": {BOT: "Hermes", **members}, "name": name}
            for user, display in self.rooms[room_id]["members"].items():
                self._append(room_id, {"type": "m.room.member", "state_key": user, "sender": user,
                                       "content": {"membership": "join", "displayname": display}})
            if name:
                self._append(room_id, {"type": "m.room.name", "state_key": "", "sender": BOT,
                                       "content": {"name": name}})

    def invite(self, room_id: str, inviter: str, *, direct: bool = False) -> None:
        with self.lock:
            self.invites[room_id] = {"inviter": inviter, "direct": direct}
            self.changes += 1
            self.rooms.setdefault(room_id, {"members": {inviter: inviter[1:].split(":")[0]}, "name": None})
            self.lock.notify_all()

    def say(self, room_id: str, sender: str, body: str, **content: Any) -> str:
        """A message from *sender*; its event id."""
        return self.event(room_id, sender, "m.room.message", {"msgtype": "m.text", "body": body, **content})

    def say_later(self, room_id: str, sender: str, body: str, **content: Any) -> None:
        """A message that arrives once the bot is long-polling (its first `/sync` with `since`): a
        client drops what its first, full sync shows as older than its start."""
        with self.lock:
            self.later.append((room_id, {"type": "m.room.message", "sender": sender,
                                         "content": {"msgtype": "m.text", "body": body, **content}}))

    def event(self, room_id: str, sender: str, kind: str, content: dict[str, Any]) -> str:
        with self.lock:
            return self._append(room_id, {"type": kind, "sender": sender, "content": content})

    def refuse(self, status: int, errcode: str, message: str, **more: Any) -> None:
        with self.lock:
            self.refusals.append((status, {"errcode": errcode, "error": message, **more}))

    def repeat_next_batch(self) -> None:
        with self.lock:
            self.repeat = True

    def messages(self, room_id: str | None = None) -> list[dict[str, Any]]:
        """The message events the bot sent (content), oldest first."""
        with self.lock:
            return [c for r, t, c in self.sent if t == "m.room.message" and room_id in (None, r)]

    def event_ids(self, kind: str) -> list[str]:
        """The ids of the events of *kind* the bot sent, oldest first."""
        with self.lock:
            return [ident for ident, (_r, t, _c) in zip(self.sent_ids, self.sent, strict=True) if t == kind]

    def reactions(self) -> list[dict[str, Any]]:
        with self.lock:
            return [c for _, t, c in self.sent if t == "m.reaction"]

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

    def listening(self, timeout: float = 30) -> None:
        """Wait until the bot is long-polling (its first sync is done)."""
        self.wait(lambda: self.syncs_with_since > 0, timeout)

    # --- the homeserver --------------------------------------------------------------------------------

    def _append(self, room_id: str, event: dict[str, Any]) -> str:
        event_id = f"$e{next(self.ids)}:local"
        event = {**event, "event_id": event_id, "room_id": room_id, "origin_server_ts": int(time.time() * 1000)}
        self.stream.append((room_id, event))
        if event["type"] == "m.room.member" and event["content"].get("membership") == "join":
            self.rooms.setdefault(room_id, {"members": {}, "name": None})["members"][event["state_key"]] = \
                event["content"].get("displayname")
        self.lock.notify_all()
        return event_id

    def _sync(self, query: dict[str, str]) -> dict[str, Any]:
        since = query.get("since")
        timeout = int(query.get("timeout", "0")) / 1000
        with self.lock:
            if since is None:
                return self._full()
            self.syncs_with_since += 1
            start, changes = int(since), self.changes
            later, self.later = self.later, []
            for room_id, event in later:
                self._append(room_id, event)
            self.lock.wait_for(lambda: len(self.stream) > start or self.changes != changes, timeout=min(timeout, 5.0))
            batch = self.stream[start:]
            position = len(self.stream)
            if self.repeat and batch:
                self.repeat = False
                position = start
            join: dict[str, Any] = {}
            for room_id, event in batch:
                join.setdefault(room_id, {"timeline": {"events": []}})["timeline"]["events"].append(event)
            return {"next_batch": str(position), "rooms": {"join": join, "invite": self._invited()},
                    "account_data": {"events": [{"type": "m.direct", "content": self.direct}]}}

    def _full(self) -> dict[str, Any]:
        join: dict[str, Any] = {}
        for room_id, event in self.stream:
            room = join.setdefault(room_id, {"state": {"events": []}, "timeline": {"events": []}})
            room["state" if "state_key" in event else "timeline"]["events"].append(event)
        for room in join.values():
            room["timeline"]["events"] = room["timeline"]["events"][-10:]
        return {"next_batch": str(len(self.stream)), "rooms": {"join": join, "invite": self._invited()},
                "account_data": {"events": [{"type": "m.direct", "content": self.direct}]}}

    def _invited(self) -> dict[str, Any]:
        return {room_id: {"invite_state": {"events": [
            {"type": "m.room.member", "state_key": BOT, "sender": invite["inviter"],
             "content": {"membership": "invite", "is_direct": invite["direct"]}}]}}
            for room_id, invite in self.invites.items()}

    def _route(self, method: str, path: str, query: dict[str, str], body: Any, raw: bytes,
               auth: str) -> tuple[int, Any]:
        if path == "/_matrix/client/versions":
            return 200, {"versions": ["v1.10", "v1.11"]}
        if path == "/_matrix/client/v3/login" and method == "POST":
            ok = body.get("password") == PASSWORD and (body.get("identifier") or {}).get("user") == BOT
            return (200, {"access_token": TOKEN, "user_id": BOT, "device_id": "HERMESDEV"}) if ok else \
                (403, {"errcode": "M_FORBIDDEN", "error": "Invalid username or password"})
        if auth != f"Bearer {TOKEN}":
            return 401, {"errcode": "M_UNKNOWN_TOKEN", "error": "Invalid access token passed."}
        if path == "/_matrix/client/v3/account/whoami":
            return 200, {"user_id": BOT, "device_id": "HERMESDEV"}
        if path == "/_matrix/client/v3/sync":
            return 200, self._sync(query)
        if path == "/_matrix/media/v3/upload":
            uri = f"mxc://local/m{next(self.ids)}"
            self.media[uri] = (raw, query.get("filename", ""))
            return 200, {"content_uri": uri}
        if path.startswith("/_matrix/client/v1/media/download/"):
            server, media = path.split("/")[-2:]
            found = self.media.get(f"mxc://{server}/{media}")
            return (200, found[0]) if found else (404, {"errcode": "M_NOT_FOUND", "error": "no media"})
        parts = [urllib.parse.unquote(p) for p in path.split("/")[4:]]
        return self._room_call(method, parts, body)

    def _room_call(self, method: str, parts: list[str], body: Any) -> tuple[int, Any]:
        if parts[:1] == ["join"]:
            room_id = parts[1]
            self.invites.pop(room_id, None)
            self._append(room_id, {"type": "m.room.member", "state_key": BOT, "sender": BOT,
                                   "content": {"membership": "join", "displayname": "Hermes"}})
            return 200, {"room_id": room_id}
        if parts[:1] == ["user"] and parts[2:] == ["account_data", "m.direct"]:
            if method == "PUT":
                self.direct = body
                return 200, {}
            return (200, self.direct) if self.direct else (404, {"errcode": "M_NOT_FOUND", "error": "no data"})
        if parts[:1] != ["rooms"] or len(parts) < 3:
            return 404, {"errcode": "M_UNRECOGNIZED", "error": "unknown endpoint"}
        room_id, action = parts[1], parts[2]
        if action == "joined_members":
            return 200, {"joined": {u: {"display_name": n} for u, n in self.rooms[room_id]["members"].items()}}
        if action == "redact":
            with self.lock:
                self.redacted.append(parts[3])
        if action in ("typing", "read_markers", "redact", "leave"):
            return 200, {} if action != "redact" else {"event_id": f"$r{next(self.ids)}:local"}
        if action == "send" and method == "PUT":
            kind, ident = parts[3], parts[4]
            if ident in self.txns:
                return 200, {"event_id": self.txns[ident]}
            if self.refusals:
                return self.refusals.popleft()
            self.sent.append((room_id, kind, body))
            self.txns[ident] = self._append(room_id, {"type": kind, "sender": BOT, "content": body})
            self.sent_ids.append(self.txns[ident])
            return 200, {"event_id": self.txns[ident]}
        return 404, {"errcode": "M_UNRECOGNIZED", "error": "unknown endpoint"}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def _serve(self, method: str) -> None:
                split = urllib.parse.urlsplit(self.path)
                query = {k: v[0] for k, v in urllib.parse.parse_qs(split.query).items()}
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                kind = self.headers.get("Content-Type") or ""
                body = json.loads(raw) if raw and kind.startswith("application/json") else {}
                with standin.lock:
                    standin.calls.append((method, split.path, body))
                    status, answer = standin._route(method, split.path, query, body, raw,
                                                    self.headers.get("Authorization") or "")
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/octet-stream" if isinstance(answer, bytes)
                                 else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._serve("GET")

            def do_POST(self) -> None:
                self._serve("POST")

            def do_PUT(self) -> None:
                self._serve("PUT")

        return Handler
