"""A local stand-in for the `simplex-chat` daemon's WebSocket API, enough to run a real gateway against.

Shapes follow simplex-chat's bot API (`docs/rfcs` and the `simplex-chat` TypeScript client types) and
what `main`'s adapter sends and reads: commands come as `{"corrId", "cmd"}` and are answered with
`{"corrId", "resp": {"type", ...}}`; events come as `{"resp": {"type", ...}}`. Chat items are
`{"chatInfo": {"type": "direct", "contact"} | {"type": "group", "groupInfo"}, "chatItem": {"chatDir",
"meta": {"itemId", "itemTs"}, "content": {"type": "rcvMsgContent", "msgContent"}, "file"?}}`. `/_send`
answers with the sent items (`directSnd`/`groupSnd`), `/freceive <id>` writes the file into the
files folder and then emits `rcvFileComplete` with its path relative to that folder, `/accept <id>`
is recorded.
"""
from __future__ import annotations

import itertools
import json
import threading
import time
from pathlib import Path
from typing import Any

from websockets.sync.server import ServerConnection, serve

ALICE, BOB = 5, 7


class StandIn:
    def __init__(self, files: Path, *, answer_text: bool = True) -> None:
        self.files = files
        self.answer_text = answer_text
        self.lock = threading.Condition()
        self.ids = itertools.count(100)
        self.commands: list[str] = []
        self.sent_items: list[tuple[str, dict[str, Any]]] = []
        self.blobs: dict[int, tuple[str, bytes]] = {}
        self._conns: list[ServerConnection] = []
        self.ws = serve(self._socket, "127.0.0.1", 0)
        threading.Thread(target=self.ws.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.ws.socket.getsockname()[1]}"

    def close(self) -> None:
        self.drop()
        self.ws.shutdown()

    # --- what a test does -------------------------------------------------------------------------

    @staticmethod
    def direct(contact: int = ALICE, name: str = "alice") -> dict[str, Any]:
        return {"type": "direct", "contact": {"contactId": contact, "localDisplayName": name,
                                              "profile": {"displayName": name}}}

    @staticmethod
    def group(group_id: int = 12, name: str = "Team") -> dict[str, Any]:
        return {"type": "group", "groupInfo": {"groupId": group_id, "localDisplayName": name}}

    def item(self, info: dict[str, Any], text: str, *, item_id: int, kind: str = "text",
             member: str = "", file: dict[str, Any] | None = None) -> dict[str, Any]:
        direction: dict[str, Any] = {"type": "directRcv"} if info["type"] == "direct" else {
            "type": "groupRcv", "groupMember": {"memberId": member, "localDisplayName": member or "m"}}
        data: dict[str, Any] = {
            "chatDir": direction, "meta": {"itemId": item_id, "itemTs": "2026-12-01T10:00:00.000Z"},
            "content": {"type": "rcvMsgContent", "msgContent": {"type": kind, "text": text}}}
        if file is not None:
            data["file"] = file
        return {"chatInfo": info, "chatItem": data}

    def push(self, *items: dict[str, Any]) -> None:
        self.broadcast({"resp": {"type": "newChatItems", "user": {"userId": 1}, "chatItems": list(items)}})

    def offer_file(self, file_id: int, name: str, data: bytes) -> dict[str, Any]:
        """A file block as the daemon reports a transfer it has not started."""
        with self.lock:
            self.blobs[file_id] = (name, data)
        return {"fileId": file_id, "fileName": name, "fileSize": len(data), "fileStatus": {"type": "rcvInvitation"}}

    def contact_request(self, request_id: int) -> None:
        self.broadcast({"resp": {"type": "contactRequest",
                                 "contactRequest": {"contactRequestId": request_id, "localDisplayName": "carol"}}})

    def broadcast(self, event: dict[str, Any]) -> None:
        with self.lock:
            conns = list(self._conns)
        for conn in conns:
            try:
                conn.send(json.dumps(event))
            except Exception:
                continue

    def drop(self) -> None:
        with self.lock:
            conns = list(self._conns)
        for conn in conns:
            conn.close()
        self.wait(lambda: not self._conns, timeout=10)

    def sent(self) -> list[tuple[str, dict[str, Any]]]:
        with self.lock:
            return list(self.sent_items)

    def connected(self) -> bool:
        with self.lock:
            return bool(self._conns)

    def wait(self, check: Any, timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not (found := check()):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; commands: {self.commands[-20:]}")
                self.lock.wait(min(remaining, 0.1))
            return found

    # --- the daemon -------------------------------------------------------------------------------

    def _socket(self, conn: ServerConnection) -> None:
        with self.lock:
            self._conns.append(conn)
            self.lock.notify_all()
        try:
            for raw in conn:
                frame = json.loads(raw)
                self._command(conn, str(frame.get("corrId") or ""), str(frame.get("cmd") or ""))
        except Exception:
            pass
        finally:
            with self.lock:
                self._conns.remove(conn)
                self.lock.notify_all()

    def _command(self, conn: ServerConnection, corr: str, cmd: str) -> None:
        with self.lock:
            self.commands.append(cmd)
            self.lock.notify_all()
        if cmd.startswith("/_send "):
            _, target, _, payload = cmd.split(" ", 3)
            items = json.loads(payload)
            with self.lock:
                self.sent_items.extend((target, item) for item in items)
                self.lock.notify_all()
            info = self.group(int(target[1:])) if target.startswith("#") else self.direct(int(target[1:]))
            mine = [{"chatInfo": info, "chatItem": {
                "chatDir": {"type": "groupSnd" if target.startswith("#") else "directSnd"},
                "meta": {"itemId": next(self.ids)},
                "content": {"type": "sndMsgContent", "msgContent": i["msgContent"]}}} for i in items]
            if self.answer_text or any(i.get("filePath") or i.get("fileSource") for i in items):
                conn.send(json.dumps({"corrId": corr, "resp": {"type": "newChatItems", "chatItems": mine}}))
        elif cmd.startswith("/freceive "):
            file_id = int(cmd.split()[1])
            conn.send(json.dumps({"corrId": corr, "resp": {"type": "rcvFileAccepted"}}))
            threading.Thread(target=self._deliver, args=(conn, file_id), daemon=True).start()
        elif cmd.startswith("/accept "):
            conn.send(json.dumps({"corrId": corr, "resp": {"type": "acceptingContactRequest"}}))
        else:
            conn.send(json.dumps({"corrId": corr, "resp": {"type": "chatCmdError", "chatError": {"type": "unknown"}}}))

    def _deliver(self, conn: ServerConnection, file_id: int) -> None:
        time.sleep(0.3)
        with self.lock:
            name, data = self.blobs[file_id]
        (self.files / name).write_bytes(data)
        conn.send(json.dumps({"resp": {"type": "rcvFileComplete", "chatItem": {
            "chatInfo": self.direct(), "chatItem": {"file": {
                "fileId": file_id, "fileName": name, "fileSource": {"filePath": name},
                "fileStatus": {"type": "rcvComplete"}}}}}}))
