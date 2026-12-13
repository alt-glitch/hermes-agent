"""Driving the stand-in WhatsApp bridge (`whatsapp_bridge_standin.mjs`) from a test.

The gateway under test starts the stand-in itself, as it starts the real bridge (`bridge_script`
points at it); this side only talks to its `/_standin/*` routes on the bridge port. Events are
shaped as `main`'s bridge emits them (`scripts/whatsapp-bridge/bridge_helpers.js`
`extractBridgeEvent`).
"""

import itertools
import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).with_name("whatsapp_bridge_standin.mjs")
BOT = "15550001111:7@s.whatsapp.net"
BOT_LID = "88880001111:7@lid"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def recorded(session: Path) -> list[dict[str, Any]]:
    """Every call the stand-in bridge for `session` received, also after it stopped."""
    path = session / "standin-calls.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


class StandIn:
    def __init__(self, port: int) -> None:
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        self._ids = itertools.count(1)

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as answer:
            return json.loads(answer.read() or b"null")

    def up(self) -> bool:
        try:
            self._call("GET", "/_standin/calls")
        except (urllib.error.URLError, OSError):
            return False
        return True

    def event(self, text: str, *, chat: str = "15551234567@s.whatsapp.net", sender: str | None = None,
              group: bool = False, message_id: str | None = None, **extra: Any) -> dict[str, Any]:
        ident = message_id or f"3EB0IN{next(self._ids):04d}"
        sender = sender or chat
        return {"messageId": ident, "chatId": chat, "senderId": sender, "senderName": "Alice",
                "chatName": chat.split("@")[0] if group else "Alice", "isGroup": group, "body": text,
                "hasMedia": False, "mediaType": "", "mime": "", "fileName": "", "nativeType": "conversation",
                "nativeMetadata": {}, "mediaUrls": [], "mentionedIds": [], "quotedMessageId": None,
                "quotedParticipant": None, "quotedRemoteJid": None, "quotedText": "", "quotedMediaUrls": [],
                "quotedMediaType": "", "hasQuotedMessage": False, "botIds": [BOT, BOT_LID],
                "readReceiptKey": {"remoteJid": chat, "id": ident, "participant": sender, "fromMe": False},
                "timestamp": 1760000000, **extra}

    def push(self, event: dict[str, Any]) -> str:
        self._call("POST", "/_standin/inbound", event)
        return str(event["messageId"])

    def says(self, text: str, **kwargs: Any) -> str:
        return self.push(self.event(text, **kwargs))

    def calls(self, path: str | None = None) -> list[dict[str, Any]]:
        found = self._call("GET", "/_standin/calls")
        return [call for call in found if path is None or call["path"] == path]

    def sent(self) -> list[dict[str, Any]]:
        return [call["body"] for call in self.calls() if call["path"] in ("/send", "/send-media")]

    def fail(self, path: str, status: int, body: Any, times: int = 1) -> None:
        self._call("POST", "/_standin/fail", {"path": path, "status": status, "body": body, "times": times})

    def env(self) -> dict[str, str]:
        return self._call("GET", "/_standin/env")

    @staticmethod
    def wait(check: Callable[[], Any], timeout: float = 30.0) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if found := check():
                    return found
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")
