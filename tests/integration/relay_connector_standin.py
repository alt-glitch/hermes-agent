"""A Team Gateway connector at its network edge, for driving `main`'s relay adapter and the rewrite's against the
same peer (main's `tests/gateway/relay/fake_connector.py`, served by aiohttp on its own thread so a subprocess can
dial it too).

It speaks main's connector contract (apps/docs/.../relay-connector-contract.md): on `/relay` the WebSocket of
newline-delimited JSON frames (the upgrade's HMAC bearer checked, 4401 when wrong; each `hello` answered with the
descriptor set for that platform in `descriptors`; every `outbound` frame recorded and answered with
`outbound_result`, `success` and a `message_id` of its own); `POST /relay/media` (raw bytes, `Content-Type`,
`X-Media-Filename`; the same bearer) answered `{id, size}`, the upload kept in `uploads`; `GET /relay/media/<id>`
serves it back. `legacy(platform)` takes `supported_ops` away: a connector predating it.
"""

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

GATEWAY_ID = "fixture"
SECRET = "private-token"
OPS = ["send", "edit", "typing", "follow_up", "delete", "react", "get_chat_info", "send_media", "prompt"]


def descriptor(platform: str, **changes: Any) -> dict[str, Any]:
    found: dict[str, Any] = {
        "contract_version": 1, "platform": platform, "label": platform.title(), "max_message_length": 4096,
        "supports_draft_streaming": False, "supports_edit": True, "supports_threads": False,
        "markdown_dialect": "plain", "len_unit": "chars", "supported_ops": list(OPS)}
    return found | changes


class Connector:
    def __init__(self) -> None:
        self.descriptors: dict[str, dict[str, Any]] = {}
        self.hellos: list[dict[str, Any]] = []
        self.outbound: list[dict[str, Any]] = []
        self.uploads: dict[str, tuple[str, str, bytes]] = {}   # id -> (X-Media-Filename, Content-Type, bytes)
        self.acks: list[str] = []
        self.downloads: list[str] = []   # re-hosted files a gateway asked for (by id)
        self._sockets: list[web.WebSocketResponse] = []
        self.refused = 0
        self.lock = threading.Condition()
        self._scratch = tempfile.TemporaryDirectory(prefix="relay-gateway-")
        self.home = Path(self._scratch.name)   # a gateway's profile home for the side dialing this connector
        self._loop = asyncio.new_event_loop()
        self._runner: web.AppRunner | None = None
        self.port = 0
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait(10)
        assert self.port

    @property
    def url(self) -> str:
        """What both gateways are configured with (they dial `<url>/relay`, upload to `<url>/relay/media`)."""
        return f"http://127.0.0.1:{self.port}"

    def legacy(self, platform: str) -> None:
        self.descriptors[platform] = {k: v for k, v in descriptor(platform).items() if k != "supported_ops"}

    def actions(self) -> list[dict[str, Any]]:
        with self.lock:
            return [frame["action"] for frame in self.outbound]

    def user_says(self, text: str, *, platform: str = "telegram", chat: str = "common", user: str = "u1",
                  message: str = "m1", bot: str = "bot-1") -> None:
        """A user's message pushed down every connected gateway socket (an `inbound` frame, as the contract's §3)."""
        frame = {"type": "inbound", "bufferId": f"b-{message}", "botId": bot, "event": {
            "source": {"platform": platform, "chat_type": "dm", "chat_id": chat, "user_id": user,
                       "user_name": "Alice"}, "message_id": message, "text": text}}
        self._push(frame)

    def user_sends(self, name: str, data: bytes, mime: str, kind: str, *, text: str = "", platform: str = "telegram",
                   chat: str = "common", user: str = "u1", message: str = "m1", bot: str = "bot-1") -> str:
        """A user's attachment, as the connector delivers one it re-hosted (the contract's inbound media):
        kept under `/relay/media/<id>` (read with the gateway's bearer) and named in the event's `media_urls`, its
        `media` entry beside it. Returns the re-host URL."""
        ident = uuid.uuid4().hex
        with self.lock:
            self.uploads[ident] = (name, mime, data)
        url = f"{self.url}/relay/media/{ident}"
        self._push({"type": "inbound", "bufferId": f"b-{message}", "botId": bot, "event": {
            "source": {"platform": platform, "chat_type": "dm", "chat_id": chat, "user_id": user,
                       "user_name": "Alice"}, "message_id": message, "text": text, "message_type": kind,
            "media_urls": [url], "media": [{"kind": kind, "mime": mime, "size": len(data), "filename": name}]}})
        return url

    def user_links(self, url: str, mime: str, kind: str, *, message: str = "m1") -> None:
        """A file-only message whose file the connector passed through as the platform's own link."""
        self._push({"type": "inbound", "bufferId": f"b-{message}", "botId": "bot-1", "event": {
            "source": {"platform": "telegram", "chat_type": "dm", "chat_id": "common", "user_id": "u1",
                       "user_name": "Alice"}, "message_id": message, "text": "", "message_type": kind,
            "media_urls": [url], "media": [{"kind": kind, "mime": mime, "filename": url.rsplit("/", 1)[1]}]}})

    def user_presses(self, prompt: str, option: str, *, platform: str = "telegram", chat: str = "common",
                     user: str = "u1", press: str = "p1", bot: str = "bot-1") -> None:
        """A user's press of a prompt's button, as the contract's `prompt_response` (§ Phase 3 inbound): the event's
        text mirrors `/<option>` for a gateway predating the field."""
        self._push({"type": "inbound", "bufferId": f"b-{press}", "botId": bot, "event": {
            "source": {"platform": platform, "chat_type": "dm", "chat_id": chat, "user_id": user,
                       "user_name": "Alice"}, "message_id": press, "text": f"/{option}", "message_type": "command",
            "prompt_response": {"prompt_id": prompt, "option_id": option}}})

    def _push(self, frame: dict[str, Any]) -> None:
        async def push() -> None:
            for socket in list(self._sockets):
                await socket.send_str(json.dumps(frame) + "\n")

        asyncio.run_coroutine_threadsafe(push(), self._loop).result(10)

    def wait(self, check: Any, timeout: float = 30) -> None:
        """Until *check()* holds (called under the lock, woken by every frame)."""
        with self.lock:
            if not self.lock.wait_for(check, timeout):
                raise AssertionError(f"not reached; actions: {[f['action'] for f in self.outbound]}")

    def close(self) -> None:
        async def stop() -> None:
            if self._runner is not None:
                await self._runner.cleanup()

        with contextlib.suppress(RuntimeError):
            asyncio.run_coroutine_threadsafe(stop(), self._loop).result(10)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)
        self._scratch.cleanup()

    # --- the connector ---------------------------------------------------------------------------

    def _run(self, ready: threading.Event) -> None:
        asyncio.set_event_loop(self._loop)

        async def start() -> None:
            app = web.Application(client_max_size=32 * 1024 * 1024)
            app.add_routes([web.get("/relay", self._socket), web.post("/relay/media", self._upload),
                            web.get("/relay/media/{id}", self._download)])
            self._runner = web.AppRunner(app)
            await self._runner.setup()
            site = web.TCPSite(self._runner, "127.0.0.1", 0)
            await site.start()
            self.port = self._runner.addresses[0][1]

        self._loop.run_until_complete(start())
        ready.set()
        self._loop.run_forever()

    @staticmethod
    def _bearer_valid(header: str | None) -> bool:
        if not header or not header.startswith("Bearer "):
            return False
        token = header[len("Bearer "):]
        try:
            payload, expiry, signature = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode().rsplit(
                ":", 2)
        except (ValueError, UnicodeDecodeError):
            return False
        wanted = hmac.new(SECRET.encode(), f"{payload}:{expiry}".encode(), hashlib.sha256).hexdigest()
        return payload == GATEWAY_ID and hmac.compare_digest(wanted, signature)

    async def _socket(self, request: web.Request) -> web.StreamResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        if not self._bearer_valid(request.headers.get("Authorization")):
            with self.lock:
                self.refused += 1
            await socket.close(code=4401, message=b"unauthorized")
            return socket
        with self.lock:
            self._sockets.append(socket)
            self.lock.notify_all()
        async for message in socket:
            if message.type is not WSMsgType.TEXT:
                break
            for line in str(message.data).split("\n"):
                if line.strip():
                    await self._frame(socket, json.loads(line))
        return socket

    async def _frame(self, socket: web.WebSocketResponse, frame: dict[str, Any]) -> None:
        kind = frame.get("type")
        if kind == "hello":
            platform = str(frame.get("platform"))
            with self.lock:
                self.hellos.append(frame)
            found = self.descriptors.get(platform) or descriptor(platform)
            await socket.send_str(json.dumps({"type": "descriptor", "descriptor": found}) + "\n")
        elif kind == "inbound_ack":
            with self.lock:
                self.acks.append(str(frame.get("bufferId")))
                self.lock.notify_all()
        elif kind == "outbound":
            with self.lock:
                self.outbound.append(frame)
                count = len(self.outbound)
                self.lock.notify_all()
            result: dict[str, Any] = {"success": True, "message_id": f"m-{count}"}
            if frame.get("action", {}).get("op") == "get_chat_info":
                result = {"success": True, "name": "Common", "type": "group"}
            await socket.send_str(json.dumps({"type": "outbound_result", "requestId": frame["requestId"],
                                              "result": result}) + "\n")

    async def _upload(self, request: web.Request) -> web.Response:
        if not self._bearer_valid(request.headers.get("Authorization")):
            return web.json_response({"error": "unauthorized"}, status=401)
        data = await request.read()
        ident = uuid.uuid4().hex
        with self.lock:
            self.uploads[ident] = (request.headers.get("X-Media-Filename", ""), request.content_type, data)
        return web.json_response({"id": ident, "size": len(data)})

    async def _download(self, request: web.Request) -> web.Response:
        with self.lock:
            self.downloads.append(request.match_info["id"])
        if not self._bearer_valid(request.headers.get("Authorization")):
            return web.json_response({"error": "unauthorized"}, status=401)
        with self.lock:
            found = self.uploads.get(request.match_info["id"])
        if found is None:
            return web.json_response({"error": "not found"}, status=404)
        return web.Response(body=found[2], content_type=found[1] or "application/octet-stream")
