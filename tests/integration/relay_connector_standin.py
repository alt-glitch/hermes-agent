"""A Team Gateway connector at its WebSocket, for driving `main`'s relay adapter and the rewrite's against the same
peer (main's `tests/gateway/relay/fake_connector.py`, run on its own thread so a subprocess can dial it too).

It speaks main's connector contract (apps/docs/.../relay-connector-contract.md, newline-delimited JSON frames):
checks the upgrade's HMAC bearer (closes 4401 when wrong), answers each `hello` with the descriptor set for that
platform (`descriptors`), records every `outbound` frame and answers it with `outbound_result` (`success`, a
`message_id` of its own). `legacy(platform)` takes `supported_ops` away: a connector predating it.
"""

import asyncio
import base64
import contextlib
import hashlib
import hmac
import json
import tempfile
import threading
from pathlib import Path
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve

GATEWAY_ID = "fixture"
SECRET = "private-token"
OPS = ["send", "edit", "typing", "follow_up", "delete", "react", "get_chat_info"]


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
        self.refused = 0
        self.lock = threading.Condition()
        self._scratch = tempfile.TemporaryDirectory(prefix="relay-gateway-")
        self.home = Path(self._scratch.name)   # a gateway's profile home for the side dialing this connector
        self._loop = asyncio.new_event_loop()
        self._server: Server | None = None
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait(10)
        assert self._server is not None
        self.port = next(iter(self._server.sockets)).getsockname()[1]

    @property
    def url(self) -> str:
        """What both gateways are configured with (they dial `<url>/relay`)."""
        return f"http://127.0.0.1:{self.port}"

    def legacy(self, platform: str) -> None:
        self.descriptors[platform] = {k: v for k, v in descriptor(platform).items() if k != "supported_ops"}

    def actions(self) -> list[dict[str, Any]]:
        with self.lock:
            return [frame["action"] for frame in self.outbound]

    def close(self) -> None:
        async def stop() -> None:
            if self._server is not None:
                self._server.close()
                await self._server.wait_closed()

        with contextlib.suppress(RuntimeError):
            asyncio.run_coroutine_threadsafe(stop(), self._loop).result(10)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(10)
        self._scratch.cleanup()

    # --- the connector ---------------------------------------------------------------------------

    def _run(self, ready: threading.Event) -> None:
        asyncio.set_event_loop(self._loop)

        async def start() -> None:
            self._server = await serve(self._handle, "127.0.0.1", 0)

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

    async def _handle(self, socket: ServerConnection) -> None:
        if socket.request is None or not self._bearer_valid(socket.request.headers.get("Authorization")):
            with self.lock:
                self.refused += 1
            await socket.close(code=4401, reason="unauthorized")
            return
        async for raw in socket:
            for line in str(raw).split("\n"):
                if line.strip():
                    await self._frame(socket, json.loads(line))

    async def _frame(self, socket: ServerConnection, frame: dict[str, Any]) -> None:
        kind = frame.get("type")
        if kind == "hello":
            platform = str(frame.get("platform"))
            with self.lock:
                self.hellos.append(frame)
            found = self.descriptors.get(platform) or descriptor(platform)
            await socket.send(json.dumps({"type": "descriptor", "descriptor": found}) + "\n")
        elif kind == "outbound":
            with self.lock:
                self.outbound.append(frame)
                count = len(self.outbound)
                self.lock.notify_all()
            result = {"success": True, "message_id": f"m-{count}"}
            if frame.get("action", {}).get("op") == "get_chat_info":
                result = {"success": True, "name": "Common", "type": "group"}
            await socket.send(json.dumps({"type": "outbound_result", "requestId": frame["requestId"],
                                          "result": result}) + "\n")
