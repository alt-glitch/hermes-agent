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

    {"status": 429, "clock": {"retry-after": ["http_date", 4]}}
                                                             headers naming an instant N seconds after the
                                                             answer is sent: `http_date`, `epoch`, `epoch_ms`,
                                                             `iso`; a `body.` prefix (`body.resets_at`) puts
                                                             the epoch into the body's `error` object

When the script runs out every chat request is answered with the last step again.

OAuth token requests (`.../oauth/token`, Nous's `.../api/oauth/agent-key`; a test's `sitecustomize`
shim sends the providers' fixed token URLs here, naming the real host in `X-Original-Host`) take the
next step of a second script, `tokens`: `{"status": 200, "body": {...}}`. They are recorded with
`"token": true`, the grant they carried and the refresh token they spent.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

# The headers that pin a conversation to one backend (Codex, xAI, a quirk's session header), logged per request.
AFFINITY = ("session_id", "x-client-request-id", "x-grok-conv-id", "x-session-id")
# The headers xAI's Grok Build proxy requires of its clients, logged per request.
CLIENT = ("x-xai-token-auth", "x-authenticateresponse", "x-grok-client-mode", "x-grok-client-version",
          "x-grok-client-identifier")

CREDENTIAL_HEADERS = ("authorization", "x-api-key", "api-key")


TOKEN_PATHS = ("/oauth/token", "/api/oauth/agent-key")


class Script:
    def __init__(self, steps: list[dict[str, Any]], log: Path, tokens: list[dict[str, Any]] | None = None) -> None:
        self.steps, self.log = steps, log
        self.tokens = tokens or [{"status": 400, "body": {"error": "invalid_grant"}}]
        self.lock = threading.Lock()
        self.cursor = self.token_cursor = 0

    def record(self, entry: dict[str, Any]) -> None:
        with self.lock, self.log.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def take(self) -> dict[str, Any]:
        with self.lock:
            step = self.steps[min(self.cursor, len(self.steps) - 1)]
            self.cursor += 1
            return step

    def take_token(self) -> dict[str, Any]:
        with self.lock:
            step = self.tokens[min(self.token_cursor, len(self.tokens) - 1)]
            self.token_cursor += 1
            return step


def _instant(form: str, at: float) -> str:
    from email.utils import formatdate

    match form:
        case "http_date":
            return formatdate(at, usegmt=True)
        case "epoch":
            return str(int(at))
        case "epoch_ms":
            return str(int(at * 1000))
        case "iso":
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
    raise ValueError(form)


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
        raw = self.rfile.read(length)
        if self.path.split("?", 1)[0].endswith(TOKEN_PATHS):
            self._token(raw)
            return
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = {}
        turn = bool(body.get("tools"))
        step = self.script.take() if turn else {"text": "Fake title"}
        # Generate every relative reset in the reply from the exact request instant we log.
        received = time.time()
        self.script.record({"method": "POST", "path": self.path, "key": _credential(self.headers),
                            "model": body.get("model"), "turn": turn, "stream": bool(body.get("stream")),
                            "stream_options": "stream_options" in body,
                            "status": step.get("status", 200), "drop": step.get("drop", ""),
                            "tail": (body.get("messages") or [None])[-2:],
                            "affinity": {name: self.headers.get(name) for name in AFFINITY if self.headers.get(name)}
                            | ({"prompt_cache_key": body["prompt_cache_key"]} if "prompt_cache_key" in body else {}),
                            "client": {name: self.headers.get(name) for name in CLIENT if self.headers.get(name)},
                            # `mono` for intervals: this host's wall clock steps back ~0.9 s every 30 s (WSL time
                            # sync), so a gap between two wall readings can come out shorter than the wait it spans.
                            "at": received, "mono": time.monotonic()})
        if "status" in step:
            raw = step.get("body", {"error": {"message": "error"}})
            headers = dict(step.get("headers") or {})
            for name, (form, seconds) in (step.get("clock") or {}).items():
                if name.startswith("body."):
                    raw = {**raw, "error": {**raw.get("error", {}), name[5:]: int(received + seconds)}}
                else:
                    headers[name] = _instant(form, received + seconds)
            data = raw.encode() if isinstance(raw, str) else json.dumps(raw).encode()
            self._send(int(step["status"]), data, headers)
            return
        text, model = str(step.get("text", "done")), str(body.get("model") or "m")
        if step.get("drop"):
            self._drop(str(step["drop"]), text, model)
            return
        if self.path.rstrip("/").endswith("/responses"):
            self._responses(text, model)
            return
        if self.path.split("?", 1)[0].rstrip("/").endswith("/messages"):
            self._messages(text, model)
            return
        if body.get("stream"):
            self._stream(text, model)
            return
        reply = {"id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": model,
                 "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}
        self._send(200, json.dumps(reply).encode())

    def _token(self, raw: bytes) -> None:
        try:
            fields = json.loads(raw or b"{}")
        except ValueError:
            fields = {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
        step = self.script.take_token()
        self.script.record({"method": "POST", "path": self.path, "host": self.headers.get("X-Original-Host", ""),
                            "token": True, "turn": False, "grant": fields.get("grant_type", ""),
                            # Nous sends the refresh token in a header, not the form
                            "refresh_token": fields.get("refresh_token") or self.headers.get("x-nous-refresh-token",
                                                                                             ""),
                            "status": step.get("status", 200),
                            "at": time.time(), "mono": time.monotonic()})
        body = step.get("body", {})
        data = body if isinstance(body, str) else json.dumps(body)
        # `$ORIGIN` in a reply: this stand-in (a token reply naming the inference host to use next).
        address = self.server.server_address
        assert isinstance(address, tuple)
        data = data.replace("$ORIGIN", f"http://127.0.0.1:{address[1]}")
        self._send(int(step.get("status", 200)), data.encode())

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

    def _messages(self, text: str, model: str) -> None:
        """The Anthropic Messages stream of one text answer."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        usage = {"input_tokens": 10, "output_tokens": 2}
        events = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant",
                                                        "model": model, "content": [], "stop_reason": None,
                                                        "usage": {**usage, "output_tokens": 0}}},
                  {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                  {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
                  {"type": "content_block_stop", "index": 0},
                  {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                   "usage": {"output_tokens": 2}},
                  {"type": "message_stop"}]
        for event in events:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
        self.wfile.flush()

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


def serve(steps: list[dict[str, Any]], log: Path, tokens: list[dict[str, Any]] | None = None) -> ThreadingHTTPServer:
    """Start on a free loopback port in a daemon thread; the caller shuts it down."""
    handler = type("ScriptedHandler", (Handler,), {"script": Script(steps, log, tokens)})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def requests(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in log.read_text().splitlines() if line] if log.exists() else []
