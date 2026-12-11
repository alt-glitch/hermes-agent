"""A local stand-in for a Mattermost server: REST API v4 and the WebSocket, enough to run a real gateway against.

Shapes follow Mattermost's API reference and what `main`'s adapter sends and reads: `GET /users/me`
(Bearer token, 401 otherwise), `POST /posts`, `GET /posts/{id}`, `PUT /posts/{id}/patch`,
`POST /users/{id}/typing`, `POST /files` (multipart `channel_id` + `files`), `GET /files/{id}` and
`/files/{id}/info`. The WebSocket answers the `authentication_challenge` and carries `posted` events
(the post as a JSON string, `channel_type`, `sender_name`), as the server does. A route can be told
to answer its next calls with an error (`refuse`, e.g. a 429 with `Retry-After`).
"""
from __future__ import annotations

import email.parser
import email.policy
import itertools
import json
import re
import threading
import time
from collections import deque
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from websockets.sync.server import ServerConnection, serve

BOT_ID, ALICE_ID, BOB_ID = "botuserid0000000000000000a", "aliceid00000000000000000aa", "bobid0000000000000000000aa"
DM, TOWN, OFF = "dmchannel0000000000000000a", "townsquare00000000000000aa", "offtopic0000000000000000aa"


class StandIn:
    def __init__(self, token: str) -> None:
        self.token = token
        self.lock = threading.Condition()
        self.ids = itertools.count(1)
        self.posts: dict[str, dict[str, Any]] = {}
        self.files: dict[str, tuple[str, bytes, str]] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.refusals: dict[tuple[str, str], deque[tuple[int, dict[str, Any], dict[str, str]]]] = {}
        self._conns: list[ServerConnection] = []
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.ws = serve(self._socket, "127.0.0.1", 0)
        threading.Thread(target=self.ws.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.http.server_address[1]}"

    @property
    def ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.ws.socket.getsockname()[1]}/api/v4/websocket"

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()
        self.ws.shutdown()

    def _id(self) -> str:
        return f"{next(self.ids):026d}"

    # --- what a test does ---------------------------------------------------------------------

    def user_posts(self, text: str, *, channel: str = DM, user: str = ALICE_ID, root: str = "",
                   files: Sequence[tuple[str, bytes, str]] = ()) -> str:
        post_id = self._id()
        file_ids = []
        for name, data, kind in files:
            file_id = self._id()
            self.files[file_id] = (name, data, kind)
            file_ids.append(file_id)
        post = {"id": post_id, "create_at": int(time.time() * 1000), "user_id": user, "channel_id": channel,
                "root_id": root, "message": text, "type": "", "props": {}, "file_ids": file_ids}
        with self.lock:
            self.posts[post_id] = post
        kind = "D" if channel == DM else "O"
        name = {ALICE_ID: "@alice", BOB_ID: "@bob"}.get(user, "@someone")
        self.broadcast({"event": "posted", "data": {"channel_type": kind, "sender_name": name,
                                                     "channel_display_name": "Town Square" if kind == "O" else "",
                                                     "post": json.dumps(post)}, "seq": next(self.ids)})
        return post_id

    def broadcast(self, event: dict[str, Any]) -> None:
        with self.lock:
            conns = list(self._conns)
        for conn in conns:
            try:
                conn.send(json.dumps(event))
            except Exception:
                continue

    def refuse(self, method: str, path: str, status: int, body: dict[str, Any],
               headers: dict[str, str] | None = None) -> None:
        with self.lock:
            self.refusals.setdefault((method, path), deque()).append((status, body, headers or {}))

    def sent(self) -> list[dict[str, Any]]:
        with self.lock:
            return [p for p in self.posts.values() if p["user_id"] == BOT_ID]

    def called(self, method: str, pattern: str) -> list[Any]:
        with self.lock:
            return [body for m, path, body in self.calls if m == method and re.fullmatch(pattern, path)]

    def connected(self) -> bool:
        with self.lock:
            return bool(self._conns)

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; calls: {[c[:2] for c in self.calls][-30:]}")
                self.lock.wait(min(remaining, 0.1))

    # --- the server ---------------------------------------------------------------------------

    def _socket(self, conn: ServerConnection) -> None:
        try:
            for raw in conn:
                frame = json.loads(raw)
                if frame.get("action") == "authentication_challenge":
                    if (frame.get("data") or {}).get("token") != self.token:
                        conn.close(1008, "invalid token")
                        return
                    conn.send(json.dumps({"status": "OK", "seq_reply": frame.get("seq")}))
                    conn.send(json.dumps({"event": "hello", "data": {"server_version": "10.0.0"}, "seq": 0}))
                    with self.lock:
                        self._conns.append(conn)
                        self.lock.notify_all()
        except Exception:
            pass
        finally:
            with self.lock:
                if conn in self._conns:
                    self._conns.remove(conn)

    def _rest(self, method: str, path: str, body: Any, files: dict[str, tuple[str, bytes, str]],
              auth: str | None) -> tuple[int, Any, dict[str, str]]:
        with self.lock:
            self.calls.append((method, path, body))
            self.lock.notify_all()
            for (m, pattern), queue in self.refusals.items():
                if m == method and re.fullmatch(pattern, path) and queue:
                    return queue.popleft()
        if auth != f"Bearer {self.token}":
            return 401, {"id": "api.context.session_expired.app_error", "message": "Invalid or expired session"}, {}
        parts = path.strip("/").split("/")
        match method, parts:
            case "GET", ["users", "me"]:
                return 200, {"id": BOT_ID, "username": "hermes", "is_bot": True}, {}
            case "GET", ["posts", post_id]:
                found = self.posts.get(post_id)
                return (200, found, {}) if found else (404, {"id": "app.post.get.app_error", "message": "no"}, {})
            case "POST", ["posts"]:
                post = {"id": self._id(), "create_at": int(time.time() * 1000), "user_id": BOT_ID, **(body or {})}
                with self.lock:
                    self.posts[post["id"]] = post
                return 201, post, {}
            case "PUT", ["posts", post_id, "patch"]:
                with self.lock:
                    if post_id not in self.posts:
                        return 404, {"message": "no such post"}, {}
                    self.posts[post_id].update(body or {})
                    return 200, self.posts[post_id], {}
            case "POST", ["users", _, "typing"]:
                return 200, {"status": "OK"}, {}
            case "POST", ["files"]:
                infos = []
                for name, data, kind in files.values():
                    file_id = self._id()
                    self.files[file_id] = (name, data, kind)
                    infos.append({"id": file_id, "name": name, "mime_type": kind, "size": len(data)})
                return 201, {"file_infos": infos}, {}
            case "GET", ["files", file_id, "info"]:
                name, data, kind = self.files[file_id]
                return 200, {"id": file_id, "name": name, "mime_type": kind, "size": len(data)}, {}
            case "GET", ["files", file_id]:
                return 200, self.files[file_id][1], {}
        return 404, {"message": f"not found: {method} {path}"}, {}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body, files = _parse(self.headers.get("Content-Type") or "", raw)
                status, answer, headers = standin._rest(self.command, self.path[len("/api/v4"):].split("?")[0],
                                                        body, files, self.headers.get("Authorization"))
                data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = do_DELETE = _any

        return Handler


def _parse(kind: str, raw: bytes) -> tuple[Any, dict[str, tuple[str, bytes, str]]]:
    if not raw:
        return None, {}
    if not kind.startswith("multipart/"):
        return json.loads(raw), {}
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        f"Content-Type: {kind}\r\n\r\n".encode() + raw)
    fields: dict[str, Any] = {}
    files: dict[str, tuple[str, bytes, str]] = {}
    for part in message.iter_parts():
        name = str(part.get_param("name", header="content-disposition"))
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        if part.get_filename():
            files[name] = (str(part.get_filename()), data, part.get_content_type())
        else:
            fields[name] = data.decode()
    return fields, files
