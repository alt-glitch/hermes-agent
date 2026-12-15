"""A local stand-in for Slack: the Web API, file hosting, `response_url`s, and Socket Mode.

Shapes follow Slack's public docs and what `main`'s adapter (slack-bolt 1.30 / slack-sdk 3.45)
sends and reads. The Web API answers `POST /api/<method>` (form or JSON body, Bearer token) with
`{"ok": ...}`; `refuse` queues an error for a method's next call (`ratelimited` as HTTP 429 with
`Retry-After`). `apps.connections.open` hands out a `ws://` URL of a WebSocket server that says
`hello`, sends the envelopes a test pushes (`user_says`, `slash`, `press`, `redeliver`) and records
the acknowledgements. Uploads land on `/upload/<file>`, files are served from `/files-pri/...` to
the bot token only, and a slash command's `response_url` is `/response/<n>`.
"""

import asyncio
import itertools
import json
import threading
import time
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

TEAM, BOT_USER, BOT_ID = "T1", "UBOT", "BBOT"
USERS = {"U1": "Alice", "U2": "Bob", "UPEER": "Peer"}
TEAMS = {"UEXT": "T9"}   # members of another organization (a Slack Connect DM); everyone else is in TEAM


class StandIn:
    def __init__(self, bot_token: str, app_token: str) -> None:
        self.bot_token, self.app_token = bot_token, app_token
        self.lock = threading.Condition()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.messages: dict[tuple[str, str], dict[str, Any]] = {}
        self.uploads: dict[str, bytes] = {}
        self.files: dict[str, bytes] = {}
        self.downloads: list[tuple[str, str]] = []
        self.responses: list[tuple[str, dict[str, Any]]] = []
        self.acks: list[dict[str, Any]] = []
        self.envelopes: dict[str, dict[str, Any]] = {}
        self.refusals: dict[str, deque[tuple[int, dict[str, Any], dict[str, str]]]] = {}
        self._ts = itertools.count(1)
        self._ids = itertools.count(1)
        self._pending: list[str] = []
        self._socket: Any = None
        self.ws_port = 0
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        threading.Thread(target=self._run_socket, args=(ready,), daemon=True).start()
        ready.wait(10)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.loop.call_soon_threadsafe(self.loop.stop)

    # --- what a test does ---------------------------------------------------------------------

    def ts(self) -> str:
        return f"1700000000.{next(self._ts):06d}"

    def user_says(self, text: str, *, channel: str = "D1", channel_type: str = "im", user: str = "U1",
                  thread_ts: str | None = None, files: list[dict[str, Any]] | None = None,
                  event_type: str = "message", ts: str | None = None) -> str:
        ts = ts or self.ts()
        event: dict[str, Any] = {"type": event_type, "user": user, "text": text, "ts": ts, "channel": channel,
                                 "event_ts": ts, "team": TEAM, "client_msg_id": f"c{ts}"}
        if event_type == "message":
            event["channel_type"] = channel_type
        if thread_ts:
            event["thread_ts"] = thread_ts
        if files:
            event["files"], event["subtype"] = files, "file_share"
        with self.lock:
            self.messages[(channel, ts)] = event
        self.push("events_api", {"token": "x", "team_id": TEAM, "api_app_id": "A1", "type": "event_callback",
                                 "event": event, "event_id": f"Ev{ts}", "event_time": int(time.time()),
                                 "authorizations": [{"team_id": TEAM, "user_id": BOT_USER, "is_bot": True}]})
        return ts

    def react(self, message: dict[str, Any], name: str, *, user: str = "U1", removed: bool = False) -> str:
        """A member adds (or takes back) an emoji reaction on *message* (`reaction_added`/`reaction_removed`)."""
        event_ts = self.ts()
        event = {"type": "reaction_removed" if removed else "reaction_added", "user": user, "reaction": name,
                 "item": {"type": "message", "channel": message["channel"], "ts": message["ts"]},
                 "item_user": message.get("user"), "event_ts": event_ts}
        self.push("events_api", {"token": "x", "team_id": TEAM, "api_app_id": "A1", "type": "event_callback",
                                 "event": event, "event_id": f"Ev{event_ts}", "event_time": int(time.time()),
                                 "authorizations": [{"team_id": TEAM, "user_id": BOT_USER, "is_bot": True}]})
        return event_ts

    def slash(self, command: str, text: str = "", *, channel: str = "C1", user: str = "U1") -> str:
        trigger = f"{next(self._ids)}.1.abc"
        self.push("slash_commands", {"token": "x", "team_id": TEAM, "channel_id": channel, "user_id": user,
                                     "command": command, "text": text, "trigger_id": trigger, "api_app_id": "A1",
                                     "response_url": f"{self.url}/response/{trigger}"})
        return trigger

    def press(self, message: dict[str, Any], value: str, *, user: str = "U1") -> None:
        self.push("interactive", {
            "type": "block_actions", "team": {"id": TEAM}, "user": {"id": user, "name": USERS.get(user, user)},
            "channel": {"id": message["channel"], "name": "general"}, "trigger_id": f"{next(self._ids)}.2.t",
            "container": {"type": "message", "message_ts": message["ts"], "channel_id": message["channel"]},
            "message": {"ts": message["ts"], "thread_ts": message.get("thread_ts"), "blocks": message.get("blocks")},
            "actions": [{"action_id": "hermes_btn_0_0", "value": value, "type": "button",
                         "action_ts": f"{time.time():.6f}"}]})

    def push(self, kind: str, payload: dict[str, Any], *, retry: int = 0, envelope_id: str | None = None) -> str:
        envelope_id = envelope_id or f"env{next(self._ids)}"
        frame = {"envelope_id": envelope_id, "type": kind, "payload": payload, "accepts_response_payload": True,
                 "retry_attempt": retry, "retry_reason": "timeout" if retry else ""}
        with self.lock:
            self.envelopes[envelope_id] = frame
        self.loop.call_soon_threadsafe(self._send, json.dumps(frame))
        return envelope_id

    def redeliver(self, ts: str) -> None:
        """Slack sends an event again (an ack it did not get in time), as a new envelope."""
        with self.lock:
            frame = next(f for f in self.envelopes.values() if (f["payload"].get("event") or {}).get("ts") == ts)
        self.push(frame["type"], frame["payload"], retry=1)

    def refuse(self, method: str, error: str, *, status: int = 200, retry_after: int | None = None) -> None:
        headers = {"Retry-After": str(retry_after)} if retry_after is not None else {}
        with self.lock:
            self.refusals.setdefault(method, deque()).append((status, {"ok": False, "error": error}, headers))

    def sent(self, method: str = "chat.postMessage") -> list[dict[str, Any]]:
        with self.lock:
            return [args for name, args in self.calls if name == method]

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; calls: {self.calls}")
                self.lock.wait(min(remaining, 0.2))

    # --- the Web API ----------------------------------------------------------------------------

    def _api(self, method: str, token: str, args: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, str]]:
        with self.lock:
            self.calls.append((method, args))
            self.lock.notify_all()
            queued = self.refusals.get(method)
            if queued:
                return queued.popleft()
        wanted = self.app_token if method == "apps.connections.open" else self.bot_token
        if token != wanted:
            return 200, {"ok": False, "error": "invalid_auth"}, {}
        return 200, self._answer(method, args), {}

    def _answer(self, method: str, args: dict[str, Any]) -> dict[str, Any]:
        if method == "auth.test":
            return {"ok": True, "team_id": TEAM, "team": "Test Team", "user_id": BOT_USER, "user": "hermes",
                    "bot_id": BOT_ID}
        if method == "apps.connections.open":
            return {"ok": True, "url": f"ws://127.0.0.1:{self.ws_port}/link"}
        if method in ("chat.postMessage", "chat.postEphemeral"):
            ts = self.ts()
            with self.lock:
                self.messages[(args["channel"], ts)] = {**args, "ts": ts, "user": BOT_USER, "bot_id": BOT_ID}
                self.lock.notify_all()
            return {"ok": True, "channel": args["channel"], "ts": ts, "message_ts": ts}
        if method == "chat.update":
            with self.lock:
                if (args["channel"], args["ts"]) not in self.messages:
                    return {"ok": False, "error": "message_not_found"}
                self.messages[(args["channel"], args["ts"])].update(args)
            return {"ok": True, "channel": args["channel"], "ts": args["ts"]}
        if method == "users.info":
            name = USERS.get(args["user"], args["user"])
            return {"ok": True, "user": {"id": args["user"], "name": name.lower(), "is_bot": args["user"] == "UPEER",
                                         "team_id": TEAMS.get(args["user"], TEAM),
                                         "profile": {"display_name": name, "real_name": f"{name} Example"}}}
        if method == "conversations.info":
            channel = args["channel"]
            im = channel.startswith("D")
            return {"ok": True, "channel": {"id": channel, "is_im": im, **({"user": "U1"} if im else
                                                                           {"name": "general"})}}
        if method == "conversations.replies":
            with self.lock:
                root = self.messages.get((args["channel"], args["ts"]))
            return {"ok": True, "messages": [root] if root else []}
        if method == "files.getUploadURLExternal":
            file_id = f"F{next(self._ids)}"
            return {"ok": True, "upload_url": f"{self.url}/upload/{file_id}", "file_id": file_id}
        if method == "files.completeUploadExternal":
            return {"ok": True, "files": [{"id": f["id"], "title": f.get("title")} for f in args["files"]]}
        return {"ok": True}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                parts = urllib.parse.urlsplit(self.path)
                path = parts.path
                if path.startswith("/api/"):
                    token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                    # Slack reads a method's arguments from the query string as well as the body; the SDK sends
                    # some there (files.completeUploadExternal).
                    args = {**_args(parts.query.encode(), {}), **_args(body, self.headers)}
                    status, answer, headers = standin._api(path[5:], token, args)
                    self._send(status, json.dumps(answer).encode(), "application/json", headers)
                elif path.startswith("/upload/"):
                    with standin.lock:
                        standin.uploads[path[8:]] = body
                        standin.lock.notify_all()
                    self._send(200, b"OK - 1", "text/plain")
                elif path.startswith("/response/"):
                    with standin.lock:
                        standin.responses.append((path[10:], json.loads(body or b"{}")))
                        standin.lock.notify_all()
                    self._send(200, b"ok", "text/plain")
                else:
                    self._send(404, b"", "text/plain")

            def do_GET(self) -> None:
                parts = urllib.parse.urlsplit(self.path)
                path = parts.path
                token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                if path.startswith("/api/"):   # Slack takes a read method by GET too (slack_sdk's `users.info`)
                    status, answer, headers = standin._api(path[5:], token, _args(parts.query.encode(), {}))
                    self._send(status, json.dumps(answer).encode(), "application/json", headers)
                    return
                with standin.lock:
                    standin.downloads.append((path, token))
                    data = standin.files.get(path)
                if data is None or token != standin.bot_token:
                    self._send(302, b"", "text/html", {"Location": "/?redir=signin"})
                    return
                self._send(200, data, "application/octet-stream")

            def _send(self, status: int, data: bytes, kind: str, headers: dict[str, str] | None = None) -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(data)

        return Handler

    # --- Socket Mode ----------------------------------------------------------------------------

    def _run_socket(self, ready: threading.Event) -> None:
        from websockets.asyncio.server import serve

        asyncio.set_event_loop(self.loop)

        async def start() -> None:
            server = await serve(self._connection, "127.0.0.1", 0)
            self.ws_port = next(iter(server.sockets)).getsockname()[1]
            ready.set()

        self.loop.run_until_complete(start())
        self.loop.run_forever()

    async def _connection(self, socket: Any) -> None:
        self._socket = socket
        await socket.send(json.dumps({"type": "hello", "num_connections": 1, "debug_info": {"host": "standin"}}))
        pending, self._pending = self._pending, []
        for frame in pending:
            await socket.send(frame)
        try:
            async for raw in socket:
                with self.lock:
                    self.acks.append(json.loads(raw))
                    self.lock.notify_all()
        finally:
            # A closed connection takes no frames: what a test pushes next waits for the client's new one.
            if self._socket is socket:
                self._socket = None

    def _send(self, frame: str) -> None:
        if self._socket is None:
            self._pending.append(frame)
        else:
            self.loop.create_task(self._socket.send(frame))


def _args(body: bytes, headers: Any) -> dict[str, Any]:
    if "json" in (headers.get("Content-Type") or ""):
        return json.loads(body or b"{}")
    args: dict[str, Any] = dict(urllib.parse.parse_qsl(body.decode()))
    for key in ("blocks", "files"):
        if key in args:
            args[key] = json.loads(args[key])
    return args
