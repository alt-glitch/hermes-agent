"""Each wire against a local stand-in server that speaks it: `complete` sends the request `build_request`
describes (path, headers, body) and folds the server's stream into the turn."""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from hermes.model import ChatRequest, Finish, Reasoning, RouteRequest, complete, resolve

TOOLS = ({"type": "function", "function": {"name": "terminal", "description": "Run.", "parameters": {
    "type": "object", "properties": {"command": {"type": "string"}}}}},)
MESSAGES = ({"role": "system", "content": "You are a test agent."}, {"role": "user", "content": "list files"})


class StandIn:
    """Answers every POST with the configured SSE events, in small chunks, and records the request."""

    def __init__(self, events: list[dict[str, Any]], done: bool) -> None:
        self.events, self.done = events, done
        self.requests: list[dict[str, Any]] = []
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stand_in.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                payload = "".join(f"event: {e.get('type', 'message')}\ndata: {json.dumps(e)}\n\n"
                                  for e in stand_in.events)
                payload += "data: [DONE]\n\n" if stand_in.done else ""
                raw = payload.encode()
                for start in range(0, len(raw), 7):  # cut lines, JSON and UTF-8 anywhere
                    self.wfile.write(raw[start:start + 7])
                    self.wfile.flush()

            def log_message(self, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> StandIn:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def chat_server() -> Iterator[StandIn]:
    events = [
        {"choices": [{"index": 0, "delta": {"reasoning_content": "think é"}}]},
        {"choices": [{"index": 0, "delta": {"content": "Looking"}}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": 0, "id": "call_1", "type": "function",
             "function": {"name": "terminal", "arguments": "{\"comm"}}]}}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": "and\": \"ls\"}"}}]}}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}},
    ]
    with StandIn(events, done=True) as server:
        yield server


@pytest.fixture
def anthropic_server() -> Iterator[StandIn]:
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 4}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "plan é"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig=="}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1",
                                                                      "name": "terminal", "input": {}}},
        {"type": "content_block_delta", "index": 1,
         "delta": {"type": "input_json_delta", "partial_json": "{\"command\""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ": \"ls\"}"}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}},
        {"type": "message_stop"},
    ]
    with StandIn(events, done=False) as server:
        yield server


def test_chat_completions_round_trip(chat_server: StandIn) -> None:
    route = resolve(RouteRequest(provider="custom", model="m", base_url=f"{chat_server.url}/v1", api_key="sk-1"), {})
    turn = complete(route, ChatRequest(MESSAGES, TOOLS, session_id="s1"), {})
    sent = chat_server.requests[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer sk-1"
    assert sent["body"]["stream"] is True and sent["body"]["reasoning_effort"] == "medium"
    assert turn.finish is Finish.TOOL_CALLS and turn.text == "Looking" and turn.reasoning == "think é"
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("call_1", "terminal", '{"command":"ls"}')]
    assert turn.usage is not None and turn.usage.total_tokens == 17


def test_anthropic_messages_round_trip(anthropic_server: StandIn) -> None:
    route = resolve(RouteRequest(provider="anthropic", model="claude-opus-5.5", base_url=anthropic_server.url,
                                 api_key="sk-ant-api03-x", reasoning=Reasoning(True, "high")), {})
    turn = complete(route, ChatRequest(MESSAGES, TOOLS, session_id="s1"), {})
    sent = anthropic_server.requests[0]
    assert sent["path"] == "/v1/messages"
    assert sent["headers"]["x-api-key"] == "sk-ant-api03-x" and sent["headers"]["anthropic-version"] == "2023-06-01"
    assert sent["body"]["system"] == [{"type": "text", "text": "You are a test agent.",
                                       "cache_control": {"type": "ephemeral"}}]  # Claude through a gateway
    assert sent["body"]["stream"] is True
    assert sent["body"]["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert turn.finish is Finish.TOOL_CALLS and turn.reasoning == "plan é"
    assert turn.reasoning_details == ({"type": "thinking", "thinking": "plan é", "signature": "sig=="},)
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("toolu_1", "terminal", '{"command":"ls"}')]
    assert turn.usage is not None and turn.usage.prompt_tokens == 14 and turn.usage.cache_read_tokens == 4


def test_a_subscription_token_speaks_as_claude_code(anthropic_server: StandIn) -> None:
    """A Claude Pro/Max login rides Anthropic's subscription lane: Bearer, Claude Code's identity and
    `mcp__` tool names, read back to the offered names."""
    anthropic_server.events = [
        {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "toolu_2",
                                                                      "name": "mcp__terminal", "input": {}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 1}},
    ]
    route = resolve(RouteRequest(provider="anthropic", model="claude-opus-5.5", base_url=anthropic_server.url,
                                 api_key="sk-ant-oat01-abc"), {})
    turn = complete(route, ChatRequest(MESSAGES, TOOLS), {})
    sent = anthropic_server.requests[0]
    assert sent["headers"]["Authorization"] == "Bearer sk-ant-oat01-abc" and "x-api-key" not in sent["headers"]
    assert sent["body"]["system"][0]["text"].startswith("You are Claude Code")
    assert [t["name"] for t in sent["body"]["tools"]] == ["mcp__terminal"]
    assert [c.name for c in turn.tool_calls] == ["terminal"]
