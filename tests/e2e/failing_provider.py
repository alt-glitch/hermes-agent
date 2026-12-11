"""A chat-completions stand-in that fails on cue: each chat request takes the next step of a script.

It records, for every request, what a recovery decision changes: the path, the credential it
carried (`Authorization`, `x-api-key`, `api-key`), the model, and whether it was the agent's own
turn (it carries `tools`). Side requests without tools (titles) get a plain answer and consume no
step; any other method gets a 404 and is recorded too.

    {"text": "hello"}                                        a streamed answer
    {"status": 429, "body": {...}, "headers": {"Retry-After": "1"}}
                                                             an HTTP error, body JSON (or text)
    {"drop": "reset"}                                        the connection reset before any answer
    {"drop": "empty"}                                        a 200 stream closed before any event
    {"drop": "text", "text": "Half an ans"}                  that text streamed, then a clean close
    {"drop": "text-reset", "text": "Half an ans"}            that text streamed, then a reset
    {"drop": "tool", "text": "Let me"}                       text, a tool call's first argument bytes, a close
    {"drop": "tool-reset", "text": "Let me"}                 the same, then a reset

When the script runs out every chat request is answered with the last step again.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

CREDENTIAL_HEADERS = ("authorization", "x-api-key", "api-key")


class Script:
    def __init__(self, steps: list[dict[str, Any]], log: Path) -> None:
        self.steps, self.log = steps, log
        self.lock = threading.Lock()
        self.cursor = 0

    def record(self, entry: dict[str, Any]) -> None:
        with self.lock, self.log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def take(self) -> dict[str, Any]:
        with self.lock:
            step = self.steps[min(self.cursor, len(self.steps) - 1)]
            self.cursor += 1
            return step


def _credential(headers: Any) -> str:
    for name in CREDENTIAL_HEADERS:
        value = headers.get(name)
        if value:
            return value.removeprefix("Bearer ").strip()
    return ""


class Handler(BaseHTTPRequestHandler):
    script: Script

    def log_message(self, format: str, *_args: Any) -> None:
        pass

    def do_GET(self) -> None:
        self.script.record({"method": "GET", "path": self.path, "key": _credential(self.headers)})
        self._send(404, b'{"error": {"message": "not found"}}')

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        turn = bool(body.get("tools")) or bool(body.get("input"))
        step = self.script.take() if turn else {"text": "Fake title"}
        self.script.record({"method": "POST", "path": self.path, "key": _credential(self.headers),
                            "model": body.get("model"), "turn": turn, "stream": bool(body.get("stream")),
                            "stream_options": "stream_options" in body,
                            "status": step.get("status", 200), "drop": step.get("drop", ""),
                            "tail": (body.get("messages") or [None])[-2:],
                            "at": time.time()})
        if "status" in step:
            raw = step.get("body", {"error": {"message": "error"}})
            data = raw.encode() if isinstance(raw, str) else json.dumps(raw).encode()
            self._send(int(step["status"]), data, step.get("headers") or {})
            return
        text, model = str(step.get("text", "done")), str(body.get("model") or "m")
        if step.get("drop"):
            self._drop(str(step["drop"]), text, model)
            return
        if self.path.rstrip("/").endswith("/responses"):
            self._responses(text, model)
            return
        if body.get("stream"):
            self._stream(text, model)
            return
        reply = {"id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": model,
                 "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
        self._send(200, json.dumps(reply).encode())

    def _send(self, status: int, data: bytes, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, text: str, model: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        base = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1, "model": model}
        chunks = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}}]},
                  {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}]
        for chunk in chunks:
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


    def _drop(self, how: str, text: str, model: str) -> None:
        """Fail the stream as a network does: before any byte, before any event, or part-way."""
        import socket
        import struct

        if how != "reset":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            base = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1, "model": model}
            chunks: list[dict[str, Any]] = [] if how == "empty" else [
                {**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}}]}]
            if how.startswith("tool"):
                call = {"index": 0, "id": "call_1", "type": "function",
                        "function": {"name": "terminal", "arguments": "{\"comm"}}
                chunks.append({**base, "choices": [{"index": 0, "delta": {"tool_calls": [call]}}]})
            for chunk in chunks:
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
        if how == "reset" or how.endswith("-reset"):
            # SO_LINGER 0: close sends RST, the reader sees a reset rather than a clean end
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            self.rfile.close()
            self.wfile.close()
            self.connection.close()
        self.close_connection = True

    def _responses(self, text: str, model: str) -> None:
        """The OpenAI Responses stream of one text answer."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        item = {"id": "msg_1", "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": text}]}
        events = [{"type": "response.output_item.added", "output_index": 0, "item": {**item, "content": []}},
                  {"type": "response.output_text.delta", "output_index": 0, "item_id": "msg_1", "delta": text},
                  {"type": "response.output_item.done", "output_index": 0, "item": item},
                  {"type": "response.completed", "response": {"id": "resp_1", "model": model, "status": "completed",
                   "output": [item], "usage": {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}}}]
        for event in events:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        self.wfile.flush()


def serve(steps: list[dict[str, Any]], log: Path) -> ThreadingHTTPServer:
    """Start on a free loopback port in a daemon thread; the caller shuts it down."""
    handler = type("ScriptedHandler", (Handler,), {"script": Script(steps, log)})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def requests(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in log.read_text().splitlines() if line] if log.exists() else []
