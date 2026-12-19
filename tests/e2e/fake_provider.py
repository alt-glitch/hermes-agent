"""A scripted OpenAI-compatible chat endpoint for end-to-end tests.

It is a real HTTP server, so the agent under test runs unmodified: real config, real
client, real streaming parser. The server records every request body it receives, which
makes the bytes the agent sends to a provider observable: the system prompt, the tools
array, and (across the requests of one conversation) whether the cached prefix stayed
identical.

    python tests/e2e/fake_provider.py --script steps.json --log requests.jsonl
    # prints one line: {"port": N}

A script is a JSON list of steps. A request that carries `tools` (a main agent turn)
consumes the next step; when the script is exhausted the reply is the text "done".
Requests without tools (titles, summaries) get `aux_text` and consume nothing (or, with
`serve(..., aux_step=...)`, that one step every time: `{"status": 500, "error": "..."}` fails them all;
`aux_seen` is set when one arrives, `aux_ready` holds its reply until set).

Usage reports 10 prompt tokens by default; `serve(..., measured=True)` (`--measured`) reports a
deterministic size instead (UTF-8 bytes of the request's messages and tools over four), so an
agent's context accounting sees a conversation grow as it would against a real provider. With
`prefix_tokens=N` the system row and tools[] count as N tokens whatever their bytes, so two agents
whose prompts differ see the same counts for the same conversation. With `window=N` any request (an agent
turn, a title, a summary) whose count is over N is refused as a real provider refuses it, a 400 naming the
context length, and consumes no step.

    {"text": "hello"}                                   a final assistant message
    {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
    {"tool_calls": [{"id": "call_0", "name": "terminal", ...}]}   a call keeps the id given (chat wire)
    {"status": 429, "error": "rate limited"}            an API error

Agents that run at once (a parent and the children it delegated to) race for steps; a step with
`"when": "text"` is only served to a conversation whose first user message contains that text (a child's
is its brief), so each gets its own script. Steps are otherwise served in order.

A streamed step may also carry `"reasoning": "..."` (sent first, as `reasoning_content` deltas),
`"reasoning_details": [...]` (one delta, as OpenRouter streams signed reasoning),
`"chunks": [...]` (streamed as given, each a `data:` line, then `[DONE]`: a malformed stream from a broken
provider or proxy) and `"chunk_delay": seconds` (a pause before each chunk, so a client can be watched
mid-stream; a client that closes the stream meanwhile is noticed within 5 ms and the moment appended to
`<log>.closed`).
Any step may carry `output` (the completion tokens its usage reports, 5 by default), `delay` (seconds before the
reply starts), `until` (a `threading.Event` the reply waits
for, when the provider is served in-process: the test releases a turn it holds open), `finish` (the chat wire's
`finish_reason`, e.g. `"length"` for a reply the output cap cut), `cached` (prompt tokens the
provider's cache served, as `usage.prompt_tokens_details.cached_tokens`) and `cache_write` (prompt tokens it
stored, as `cache_write_tokens`; on the Messages wire both as Anthropic's `cache_*_input_tokens`, with
`input_tokens` the rest).

`POST .../v1/messages` is answered in Anthropic's Messages stream with the same steps; there
`"reasoning"` is a thinking block and `"signature"` its signature. Every request is logged with its
headers (lower-cased names).
"""

import argparse
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# The first-contact note rides after the words of a profile's very first DM (`hermes.gateway.inbound.first_contact`,
# proven against `main` in tests/differential/test_gateway_first_contact_vs_main.py); a test reading the words drops it.
_FIRST_CONTACT = re.compile(r'\n\n<hermes-notice kind="first-contact"[^>]*>\n.*?\n</hermes-notice>', re.DOTALL)


def words(text: str) -> str:
    """A user message as the model got it, without the first-contact note."""
    return _FIRST_CONTACT.sub("", text)


def requests(log: Path) -> list[dict]:
    """Read complete records while the HTTP server may still be appending one.

    Split before decoding so a partial UTF-8 character in the tail is harmless.
    Invalid *completed* records must still fail the test.
    """
    try:
        data = log.read_bytes()
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in data.split(b"\n")[:-1]]


class Script:
    def __init__(self, steps: list[dict], log: Path, aux_text: str, measured: bool = False,
                 prefix_tokens: int | None = None, aux_ready: threading.Event | None = None,
                 aux_step: dict | None = None, window: int | None = None,
                 aux_seen: threading.Event | None = None) -> None:
        self.steps = steps
        self.window = window
        self.aux_seen = aux_seen
        self.measured = measured
        self.prefix_tokens = prefix_tokens
        self.log = log
        self.aux_text = aux_text
        self.aux_ready = aux_ready
        self.aux_step = aux_step
        self.lock = threading.Lock()
        self.used: set[int] = set()
        self.seq = 0
        self.turns = 0

    def record(self, path: str, body: dict, headers: dict | None = None) -> int:
        with self.lock:
            self.seq += 1
            entry = {"seq": self.seq, "path": path, "body": body, "headers": headers or {}}
            with self.log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return self.seq

    def next_step(self, body: dict) -> tuple[dict, int]:
        """The step for this request and the turn number that names its tool-call ids.

        Ids count chat turns, not requests, so they do not depend on how many metadata
        probes an implementation makes first.
        """
        if self.window is not None and (size := prompt_tokens(body, True, self.prefix_tokens)) > self.window:
            return {"status": 400, "error": f"This model's maximum context length is {self.window} tokens. "
                                            f"However, your messages resulted in {size} tokens."}, 0
        if not body.get("tools"):
            if self.aux_seen is not None:
                self.aux_seen.set()
            if self.aux_ready is not None and not self.aux_ready.wait(90):
                raise TimeoutError("the test did not release the auxiliary reply")
            return self.aux_step or {"text": self.aux_text}, 0
        opening = _opening(body)
        with self.lock:
            self.turns += 1
            for at, step in enumerate(self.steps):
                if at not in self.used and step.get("when", "") in opening:
                    self.used.add(at)
                    return step, self.turns
            return {"text": "done"}, self.turns


def _opening(body: dict) -> str:
    """The conversation's first user message as text (a child agent's is its brief): what `when` matches."""
    for message in body.get("messages") or ():
        if message.get("role") == "user":
            content = message.get("content")
            return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return ""


def prompt_tokens(body: dict, measured: bool, prefix_tokens: int | None = None) -> int:
    if not measured:
        return 10
    if prefix_tokens is not None:
        rows = json.dumps({"messages": (body.get("messages") or [])[1:], "tools": None}, ensure_ascii=False)
        return len(rows.encode("utf-8")) // 4 + prefix_tokens
    size = json.dumps({"messages": body.get("messages"), "tools": body.get("tools")}, ensure_ascii=False)
    return len(size.encode("utf-8")) // 4


def completion(step: dict, model: str, seq: int, prompt: int = 10) -> dict:
    message: dict = {"role": "assistant", "content": step.get("text")}
    finish = "stop"
    if calls := step.get("tool_calls"):
        message["tool_calls"] = [
            {"id": call.get("id", f"call_{seq}_{i}"), "type": "function",
             "function": {"name": call["name"], "arguments": json.dumps(call.get("arguments", {}))}}
            for i, call in enumerate(calls)]
        finish = "tool_calls"
    finish = step.get("finish") or finish
    return {"id": f"chatcmpl-{seq}", "object": "chat.completion", "created": 0, "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": finish}],
            "usage": usage_of(step, prompt)}


def usage_of(step: dict, prompt: int) -> dict:
    output = int(step.get("output", 5))
    usage: dict = {"prompt_tokens": prompt, "completion_tokens": output, "total_tokens": prompt + output}
    read, write = _cache(step, prompt)
    if read or write:
        usage["prompt_tokens_details"] = {"cached_tokens": read, **({"cache_write_tokens": write} if write else {})}
    return usage


def _cache(step: dict, prompt: int) -> tuple[int, int]:
    """The prompt tokens the cache served (`cached`) and stored (`cache_write`), within the prompt."""
    read = min(int(step.get("cached") or 0), prompt)
    return read, min(int(step.get("cache_write") or 0), prompt - read)


def stream_chunks(step: dict, model: str, seq: int, prompt: int = 10) -> list[dict]:
    if (given := step.get("chunks")) is not None:
        return list(given)

    def chunk(delta: dict, finish: str | None = None) -> dict:
        return {"id": f"chatcmpl-{seq}", "object": "chat.completion.chunk", "created": 0, "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    chunks = [chunk({"role": "assistant", "content": ""})]
    reasoning = step.get("reasoning") or ""
    for start in range(0, len(reasoning), 7):
        chunks.append(chunk({"reasoning_content": reasoning[start:start + 7]}))
    if details := step.get("reasoning_details"):  # OpenRouter-style signed reasoning, one delta
        chunks.append(chunk({"reasoning_details": details}))
    text = step.get("text") or ""
    for start in range(0, len(text), 7):  # several small deltas, to exercise stream assembly
        chunks.append(chunk({"content": text[start:start + 7]}))
    for i, call in enumerate(step.get("tool_calls") or []):
        arguments = json.dumps(call.get("arguments", {}))
        chunks.append(chunk({"tool_calls": [{"index": i, "id": call.get("id", f"call_{seq}_{i}"), "type": "function",
                                             "function": {"name": call["name"], "arguments": ""}}]}))
        for start in range(0, len(arguments), 11):
            chunks.append(chunk({"tool_calls": [{"index": i, "function": {"arguments": arguments[start:start + 11]}}]}))
    chunks.append(chunk({}, step.get("finish") or ("tool_calls" if step.get("tool_calls") else "stop")))
    usage = chunk({})
    usage["choices"] = []
    usage["usage"] = usage_of(step, prompt)
    chunks.append(usage)
    return chunks


def message_events(step: dict, model: str, seq: int, prompt: int = 10) -> list[dict]:
    """One step as Anthropic Messages stream events."""
    read, write = _cache(step, prompt)
    usage = {"input_tokens": prompt - read - write, "output_tokens": 0,
             **({"cache_read_input_tokens": read, "cache_creation_input_tokens": write} if read or write else {})}
    events: list[dict] = [{"type": "message_start", "message": {
        "id": f"msg_{seq}", "type": "message", "role": "assistant", "model": model, "content": [],
        "usage": usage}}]
    blocks: list[tuple[dict, list[dict]]] = []
    if reasoning := step.get("reasoning"):
        deltas = [{"type": "thinking_delta", "thinking": reasoning[i:i + 7]} for i in range(0, len(reasoning), 7)]
        blocks.append(({"type": "thinking", "thinking": ""},
                       [*deltas, {"type": "signature_delta", "signature": step.get("signature", "sig")}]))
    if text := step.get("text"):
        blocks.append(({"type": "text", "text": ""},
                       [{"type": "text_delta", "text": text[i:i + 7]} for i in range(0, len(text), 7)]))
    for i, call in enumerate(step.get("tool_calls") or []):
        arguments = json.dumps(call.get("arguments", {}))
        blocks.append(({"type": "tool_use", "id": f"toolu_{seq}_{i}", "name": call["name"], "input": {}},
                       [{"type": "input_json_delta", "partial_json": arguments[j:j + 11]}
                        for j in range(0, len(arguments), 11)]))
    for index, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events.extend({"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas)
        events.append({"type": "content_block_stop", "index": index})
    stop = "tool_use" if step.get("tool_calls") else "end_turn"
    events.append({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                   "usage": {"output_tokens": 5}})
    events.append({"type": "message_stop"})
    return events


def handler_for(script: Script) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            pass

        def send_json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def hung_up(self, pause: float) -> bool:
            """Wait *pause* seconds, watching the socket: True (and the moment written to `<log>.closed`) when the
            client closed it meanwhile."""
            import select
            import socket

            until = time.monotonic() + pause
            while (left := until - time.monotonic()) > 0:
                readable, _, _ = select.select([self.connection], [], [], min(left, 0.005))
                if readable:
                    try:
                        gone = self.connection.recv(1, socket.MSG_PEEK) == b""
                    except OSError:
                        gone = True
                    if gone:
                        with script.log.with_name(script.log.name + ".closed").open("a") as fh:
                            fh.write(f"{time.time()}\n")
                        self.close_connection = True
                        return True
            return False

        def do_GET(self) -> None:
            script.record(self.path, {})
            if self.path.rstrip("/").endswith("/models"):
                self.send_json(200, {"object": "list", "data": [{"id": "fake-model", "object": "model"}]})
            else:
                self.send_json(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            seq = script.record(self.path, body, {k.lower(): v for k, v in self.headers.items()})
            if self.path.split("?")[0].rstrip("/").endswith("/messages"):
                self.messages(body)
                return
            if not self.path.rstrip("/").endswith("/chat/completions"):
                self.send_json(404, {"error": {"message": f"fake provider has no {self.path}"}})
                return
            step, seq = script.next_step(body)
            if "status" in step:
                self.send_json(step["status"], {"error": {"message": step.get("error", "error"), "type": "api_error"}})
                return
            if (until := step.get("until")) is not None and not until.wait(90):
                raise TimeoutError("the test did not release the step")
            if delay := step.get("delay"):
                time.sleep(delay)
            model = body.get("model", "fake-model")
            prompt = prompt_tokens(body, script.measured, script.prefix_tokens)
            if not body.get("stream"):
                self.send_json(200, completion(step, model, seq, prompt))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            pause = float(step.get("chunk_delay") or 0)
            for item in stream_chunks(step, model, seq, prompt):
                if pause and self.hung_up(pause):
                    return
                self.wfile.write(f"data: {json.dumps(item)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True

        def messages(self, body: dict) -> None:
            step, seq = script.next_step(body)
            if "status" in step:
                self.send_json(step["status"], {"type": "error", "error": {
                    "type": "invalid_request_error", "message": step.get("error", "error")}})
                return
            model = body.get("model", "fake-model")
            prompt = prompt_tokens(body, script.measured, script.prefix_tokens)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            for event in message_events(step, model, seq, prompt):
                self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            self.close_connection = True

    return Handler


def serve(steps: list[dict], log: Path, aux_text: str = "Fake title", port: int = 0,
          measured: bool = False, prefix_tokens: int | None = None,
          aux_ready: threading.Event | None = None, aux_step: dict | None = None,
          window: int | None = None, aux_seen: threading.Event | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port),
                                 handler_for(Script(steps, log, aux_text, measured, prefix_tokens, aux_ready,
                                                    aux_step, window, aux_seen)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", type=Path, required=True)
    ap.add_argument("--log", type=Path, required=True)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--aux-text", default="Fake title")
    ap.add_argument("--measured", action="store_true")
    ns = ap.parse_args()
    server = serve(json.loads(ns.script.read_text()), ns.log, ns.aux_text, port=ns.port, measured=ns.measured)
    print(json.dumps({"port": server.server_address[1]}), flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
