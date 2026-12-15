"""A small MCP server for the tests: newline-delimited JSON-RPC on stdio, or Streamable HTTP and
legacy SSE with `--http PORT`. Standard library only, so `main` and this tree can both run it.

Behaviour is chosen by `--mode` (comma-separated):
- `tools` (always): `echo`, `add`, `odd_keys` (keys a provider rejects), `pick` (an enum union),
  `image` (an image block), `structured` (structuredContent), `fail` (isError), `slow`.
- `resources`, `prompts`: the capabilities and their utility methods.
- `elicit`: tool `ask_user` elicits a form and returns what came back.
- `crash`: tool `crash` makes the process exit mid-call.
- `hang`: tool `hang` never answers.
- `changing`: tool `grow` adds a tool `grown` and sends `notifications/tools/list_changed`.
- `sample`: tool `summarize` asks the client's model through `sampling/createMessage`.
- `photo`: tool `photo` returns a text block and a whole 4x3 PNG (`image`'s PNG does not decode).
- `count=FILE`: append one line per `tools/call` to FILE (to count executions).
- `paged`: `tools/list` answers three tools a page, chained by `nextCursor`.
- `paged-loop`: as `paged`, but the last page names the first page's cursor again (a server that never ends).
"""

import argparse
import base64
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PNG = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()
PHOTO = base64.b64encode(bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000040000000308020000003b9639910000001449444154789c633cc1c5c500034c0c48"
    "00850300212600e2f62e721e0000000049454e44ae426082")).decode()


def schema(props: dict, required: list | None = None, **extra) -> dict:
    out = {"type": "object", "properties": props, **extra}
    if required is not None:
        out["required"] = required
    return out


BASE_TOOLS = [
    {"name": "echo", "description": "Echo the text back.",
     "inputSchema": schema({"text": {"type": "string", "description": "What to echo"}}, ["text"]),
     "annotations": {"readOnlyHint": True}},
    {"name": "add", "description": "Add two integers.",
     "inputSchema": schema({"a": {"type": "integer"}, "b": {"anyOf": [{"type": "integer"}, {"type": "null"}],
                                                            "default": None}}, ["a"])},
    {"name": "odd_keys", "description": "Takes keys a provider rejects.",
     "inputSchema": schema({"@type": {"type": "string"}, "a b": {"type": "string"},
                            "cfg": {"anyOf": [{"type": "object", "properties": {"bad key": {"type": "string"}}},
                                              {"type": "array", "items": {"type": "string"}}]}}, ["@type"])},
    {"name": "pick", "description": "Pick a colour.",
     "inputSchema": schema({"colour": {"anyOf": [{"const": "red"}, {"const": "green"}]}}, ["colour"],
                           definitions={"unused": {"type": "string"}})},
    {"name": "image", "description": "Return a tiny image.", "inputSchema": schema({})},
    {"name": "structured", "description": "Return structured content.", "inputSchema": schema({})},
    {"name": "fail", "description": "Always fails.", "inputSchema": schema({})},
    {"name": "slow", "description": "Sleep then answer.", "inputSchema": schema({"seconds": {"type": "number"}})},
    {"name": "Has-Dash.tool", "inputSchema": {"type": "object"}},
    {"name": "forget", "description": "Forget every HTTP session.", "inputSchema": schema({})},
]


class Server:
    def __init__(self, modes: set[str], count: str | None, send) -> None:
        self.modes, self.count, self.send = modes, count, send
        self.tools = list(BASE_TOOLS)
        self.ids = 1000
        self.waiting: dict = {}
        self.lock = threading.Lock()
        if "elicit" in modes:
            self.tools.append({"name": "ask_user", "description": "Ask the user for details.",
                               "inputSchema": schema({})})
        if "crash" in modes:
            self.tools.append({"name": "crash", "description": "Exit mid-call.", "inputSchema": schema({})})
        if "hang" in modes:
            self.tools.append({"name": "hang", "description": "Never answer.", "inputSchema": schema({})})
        if "changing" in modes:
            self.tools.append({"name": "grow", "description": "Add a tool.", "inputSchema": schema({})})
        if "env" in modes:
            self.tools.append({"name": "env_names", "description": "Name the environment.",
                               "inputSchema": schema({})})
        if "photo" in modes:
            self.tools.append({"name": "photo", "description": "Return a small photo.", "inputSchema": schema({})})
        if "strict" in modes:   # schemas whose rules a served (provider-safe) schema can lose
            self.tools += [
                {"name": "closed", "description": "Set the log level.",
                 "inputSchema": schema({"level": {"type": "string"}}, ["level"], additionalProperties=False)},
                {"name": "either", "description": "Name a or b.",
                 "inputSchema": schema({"a": {"type": "string"}, "b": {"type": "string"}},
                                       oneOf=[{"required": ["a"]}, {"required": ["b"]}])},
                {"name": "ranged", "description": "A small number and a code.",
                 "inputSchema": schema({"n": {"type": "integer", "minimum": 1, "maximum": 5},
                                        "code": {"type": "string", "pattern": "^[A-Z]{3}$"}})}]
        if "meet" in modes:   # proves two calls ran at once: each waits for the other
            self.tools.append({"name": "meet", "description": "Wait up to 10 s for a second call to arrive.",
                               "inputSchema": schema({})})
            self.meeting = threading.Barrier(2)
        if "sample" in modes:
            self.tools.append({"name": "summarize", "description": "Ask the client's model.",
                               "inputSchema": schema({"text": {"type": "string"}})})

    def capabilities(self) -> dict:
        caps: dict = {"tools": {"listChanged": True}}
        if "resources" in self.modes:
            caps["resources"] = {}
        if "prompts" in self.modes:
            caps["prompts"] = {}
        return caps

    def ask_client(self, method: str, params: dict) -> dict:
        with self.lock:
            self.ids += 1
            rid = self.ids
            event = threading.Event()
            self.waiting[rid] = [event, None]
        self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        event.wait(60)
        return self.waiting.pop(rid)[1] or {}

    def handle(self, msg: dict) -> dict | None:
        if "method" not in msg:
            slot = self.waiting.get(msg.get("id"))
            if slot is not None:
                slot[1] = msg.get("result") or {"error": msg.get("error")}
                slot[0].set()
            return None
        method, params, rid = msg["method"], msg.get("params") or {}, msg.get("id")
        if rid is None:
            return None
        try:
            result = self.dispatch(method, params)
        except LookupError as exc:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": str(exc)}}
        except ValueError as exc:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": str(exc)}}
        if result is None:
            return None
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def dispatch(self, method: str, params: dict) -> dict | None:
        if method == "initialize":
            return {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": self.capabilities(),
                    "serverInfo": {"name": "test-server", "version": "1.0"}, "instructions": "Test server."}
        if method == "ping":
            return {}
        if method == "tools/list":
            if "paged" not in self.modes and "paged-loop" not in self.modes:
                return {"tools": self.tools}
            start = int(params.get("cursor") or 0)
            page, after = self.tools[start:start + 3], start + 3
            if after < len(self.tools):
                return {"tools": page, "nextCursor": str(after)}
            return {"tools": page, "nextCursor": "3"} if "paged-loop" in self.modes else {"tools": page}
        if method == "tools/call":
            if self.count:
                with open(self.count, "a") as handle:
                    handle.write(params.get("name", "") + "\n")
            return self.call(params.get("name"), params.get("arguments") or {})
        if method == "resources/list" and "resources" in self.modes:
            return {"resources": [{"uri": "file:///notes.txt", "name": "notes", "description": "Some notes",
                                   "mimeType": "text/plain"}, {"uri": "mem://blob", "name": "blob"}]}
        if method == "resources/read" and "resources" in self.modes:
            if params.get("uri") == "mem://blob":
                return {"contents": [{"uri": "mem://blob", "mimeType": "application/octet-stream",
                                      "blob": base64.b64encode(b"\x00\x01binary").decode()}]}
            return {"contents": [{"uri": params.get("uri"), "text": "hello from notes"}]}
        if method == "prompts/list" and "prompts" in self.modes:
            return {"prompts": [{"name": "greet", "description": "Greet someone",
                                 "arguments": [{"name": "who", "description": "Name", "required": True}]}]}
        if method == "prompts/get" and "prompts" in self.modes:
            who = (params.get("arguments") or {}).get("who", "world")
            return {"description": "A greeting", "messages": [{"role": "user", "content": {"type": "text",
                                                                                        "text": f"Hello {who}"}}]}
        raise LookupError(f"Method not found: {method}")

    def call(self, name: str, args: dict) -> dict | None:
        text = lambda t: {"content": [{"type": "text", "text": t}], "isError": False}  # noqa: E731
        match name:
            case "echo":
                return text(str(args.get("text")))
            case "add":
                return text(str(int(args["a"]) + int(args.get("b") or 0)))
            case "odd_keys" | "pick" | "closed" | "either" | "ranged":
                return text(json.dumps(args, sort_keys=True))
            case "image":
                return {"content": [{"type": "text", "text": "here"}, {"type": "image", "data": PNG,
                                                                       "mimeType": "image/png"}]}
            case "photo":
                return {"content": [{"type": "text", "text": "a photo"}, {"type": "image", "data": PHOTO,
                                                                          "mimeType": "image/png"}]}
            case "structured":
                return {"content": [{"type": "text", "text": "summary line"}], "structuredContent": {"n": 1},
                        "_meta": {"io.modelcontextprotocol/x": 1, "vendor": "v"}}
            case "fail":
                return {"content": [{"type": "text", "text": "it broke"}], "isError": True}
            case "slow":
                time.sleep(float(args.get("seconds") or 1))
                return text("slept")
            case "crash":
                os._exit(3)
            case "hang":
                return None
            case "grow":
                self.tools.append({"name": "grown", "description": "Appeared later.", "inputSchema": schema({})})
                self.send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
                return text("grew")
            case "grown":
                return text("I am new")
            case "env_names":
                return text(json.dumps(sorted(os.environ)))
            case "meet":
                try:
                    self.meeting.wait(timeout=10)
                except threading.BrokenBarrierError:
                    self.meeting.reset()
                    return text("alone")
                return text("met")
            case "forget":
                return text("forgotten")
            case "ask_user":
                reply = self.ask_client("elicitation/create", {
                    "message": "Who are you?", "requestedSchema": schema(
                        {"name": {"type": "string", "title": "Name"},
                         "age": {"type": "integer", "minimum": 0}}, ["name"])})
                return text(json.dumps(reply, sort_keys=True))
            case "summarize":
                reply = self.ask_client("sampling/createMessage", {
                    "messages": [{"role": "user", "content": {"type": "text", "text": args.get("text", "")}}],
                    "maxTokens": 50})
                return text(json.dumps(reply, sort_keys=True))
        raise ValueError(f"Unknown tool: {name}")


def serve_stdio(modes: set[str], count: str | None) -> None:
    out_lock = threading.Lock()

    def send(msg: dict) -> None:
        with out_lock:
            sys.stdout.write(json.dumps(msg) + "\n")
            sys.stdout.flush()

    server = Server(modes, count, send)
    print(f"test server started pid={os.getpid()}", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)

        def work(msg: dict = msg) -> None:
            reply = server.handle(msg)
            if reply is not None:
                send(reply)
        threading.Thread(target=work, daemon=True).start()


def serve_http(modes: set[str], count: str | None, port: int) -> None:
    streams: list = []          # legacy SSE: open GET streams
    sessions: set[str] = set()

    def push(msg: dict) -> None:
        for wfile in list(streams):
            try:
                wfile.write(f"event: message\ndata: {json.dumps(msg)}\n\n".encode())
                wfile.flush()
            except OSError:
                streams.remove(wfile)

    current: dict = {}
    server = Server(modes, count, lambda m: current.get("send", push)(m))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:
            pass

        def do_GET(self) -> None:
            if self.path.startswith("/.well-known/oauth-protected-resource") and os.environ.get("AUTH_SERVER"):
                body = json.dumps({"resource": f"http://127.0.0.1:{port}/mcp",
                                   "authorization_servers": [os.environ["AUTH_SERVER"]]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path != "/sse":
                self.send_response(405)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"event: endpoint\ndata: /messages\n\n")
            self.wfile.flush()
            streams.append(self.wfile)
            while self.wfile in streams:
                time.sleep(0.1)

        def do_DELETE(self) -> None:
            sessions.discard(self.headers.get("Mcp-Session-Id") or "")
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            if "auth" in modes and self.headers.get("Authorization") != "Bearer good-token":
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Bearer realm="test"')
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/messages":
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                threading.Thread(target=lambda: (r := server.handle(body)) and push(r), daemon=True).start()
                return
            sid = self.headers.get("Mcp-Session-Id")
            if body.get("method") not in ("initialize", "server/discover") and sid not in sessions:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if "id" not in body or "method" not in body:
                server.handle(body)
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            if body.get("method") == "initialize":
                sid = f"s{len(sessions) + 1}-{os.getpid()}"
                sessions.add(sid)
                self.send_header("Mcp-Session-Id", sid)
            self.end_headers()
            lock = threading.Lock()

            def send(msg: dict) -> None:
                with lock:
                    self.wfile.write(f"event: message\ndata: {json.dumps(msg)}\n\n".encode())
                    self.wfile.flush()
            current["send"] = send
            if (body.get("params") or {}).get("name") == "forget":
                sessions.clear()
            reply = server.handle(body)
            if reply is not None:
                send(reply)
            self.close_connection = True

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    print(f"listening {httpd.server_address[1]}", flush=True)
    httpd.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="tools")
    parser.add_argument("--http", type=int, default=None)
    args = parser.parse_args()
    modes = set(args.mode.split(","))
    count = next((m.split("=", 1)[1] for m in modes if m.startswith("count=")), None)
    if args.http is not None:
        serve_http(modes, count, args.http)
    else:
        serve_stdio(modes, count)


if __name__ == "__main__":
    main()
