"""Each wire against a local stand-in server that speaks it: `complete` sends the request `build_request`
describes (path, headers, body) and folds the server's stream into the turn."""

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

            def log_message(self, format: str, *args: Any) -> None:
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
        {"type": "message_start", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 4,
                                                        "cache_creation_input_tokens": 3}}},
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
    # The provider's argument text is kept as written; requests send it back in canonical form.
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("call_1", "terminal", '{"command": "ls"}')]
    assert turn.usage is not None and turn.usage.total_tokens == 17


@pytest.mark.parametrize("chunk", [
    {"error": "upstream timeout"},
    {"choices": None, "error_type": "invalid_request_error",
     "error_message": "Requested token count exceeds the model's maximum context length of 8192 tokens."},
    {"choices": [{"index": 0, "delta": {}, "finish_reason": "error_finish"}]},
], ids=["text error", "choiceless error_type", "error_finish"])
def test_an_error_chunk_after_text_fails_the_call_never_an_answer(chunk: dict[str, Any]) -> None:
    """Harness 21: a provider that reports a failure inside a 200 stream, after some text, fails the call with its
    own words where it gave some; the text before it is never taken for the answer (`main`: its SDK raises on a
    text `error`, 48cca664c6 reads DeepInfra's choiceless chunk, `error_finish` ends the stream as an error)."""
    from hermes.model import ModelError

    events = [{"choices": [{"index": 0, "delta": {"content": "Hel"}}]}, chunk]
    with StandIn(events, done=True) as server:
        route = resolve(RouteRequest(provider="custom", model="m", base_url=f"{server.url}/v1", api_key="sk-1"), {})
        with pytest.raises(ModelError) as raised:
            complete(route, ChatRequest(MESSAGES, TOOLS, session_id="s1"), {})
    said = str(chunk.get("error") or chunk.get("error_message") or "")
    assert said in raised.value.classified.message


def test_chat_reasoning_is_displayed_once_and_replayed_separately() -> None:
    opaque = {"type": "reasoning.encrypted", "data": "opaque"}
    fragments = [
        {"reasoning_content": "plan", "reasoning_details": [{"type": "reasoning.text", "text": "plan"}]},
        {"reasoning_details": [{"type": "reasoning.text", "text": " ahead", "signature": "sig"}]},
        {"reasoning_details": [opaque, {"type": "reasoning.summary", "summary": " now"}]},
    ]
    events = [{"choices": [{"delta": fragment}]} for fragment in fragments]
    events.append({"choices": [{"delta": {"content": "done"}, "finish_reason": "stop"}]})
    with StandIn(events, done=True) as server:
        route = resolve(RouteRequest(provider="custom", model="m", base_url=f"{server.url}/v1", api_key="sk-1"), {})
        shown = []
        turn = complete(route, ChatRequest(MESSAGES, TOOLS, session_id="s1"), {}, on_delta=shown.append)
    assert [delta.text for delta in shown] == ["plan", " ahead", " now", "done"]
    assert turn.reasoning == "plan"
    assert turn.reasoning_details == ({"type": "reasoning.text", "text": "plan ahead", "signature": "sig"},
                                      opaque, {"type": "reasoning.summary", "summary": " now"})


def test_short_reasoning_summary_cannot_mask_a_loop_in_the_plain_field() -> None:
    event = {"choices": [{"delta": {
        "reasoning_content": "stuck " * 3000,
        "reasoning_details": [{"type": "reasoning.summary", "summary": "one paragraph"}],
        "tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "terminal", "arguments": "{}"}}],
    }, "finish_reason": "tool_calls"}]}
    with StandIn([event], done=True) as server:
        route = resolve(RouteRequest(provider="custom", model="m", base_url=f"{server.url}/v1", api_key="sk-1"), {})
        turn = complete(route, ChatRequest(MESSAGES, TOOLS, session_id="s1"), {})
    assert turn.finish is Finish.REPETITION
    assert not turn.tool_calls and not turn.reasoning_details and not turn.reasoning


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
    # Stored as main stores it, json.dumps(block.input); requests send the canonical form.
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("toolu_1", "terminal", '{"command": "ls"}')]
    # Anthropic reports the uncached input apart from the cache's reads and writes (main's normalize_usage).
    assert turn.usage is not None and turn.usage.prompt_tokens == 17 and turn.usage.cache_read_tokens == 4
    assert turn.usage.cache_write_tokens == 3 and turn.usage.input_tokens == 10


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


# Bedrock and Gemini ------------------------------------------------------------------------------
#
# Both wires only speak to their vendors' hosts, so the stand-in is reached as a plain-HTTP proxy: the
# client sends the request it would send to AWS or Google (absolute URL, the vendor's Host header) to
# the loopback server, which answers in the vendor's framing.

AWS_KEYS = {"AWS_ACCESS_KEY_ID": "AKIDEXAMPLE", "AWS_SECRET_ACCESS_KEY": "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY",
            "AWS_SESSION_TOKEN": "session-token", "AWS_CONFIG_FILE": "/nonexistent", "HOME": "/nonexistent"}
BEDROCK = "http://bedrock-runtime.us-east-1.amazonaws.com"


class RawStandIn(StandIn):
    """Answers every POST with fixed bytes of the given content type, 7 bytes at a time."""

    def __init__(self, payload: bytes, content_type: str) -> None:
        super().__init__([], done=False)
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                stand_in.requests.append({"path": self.path, "headers": dict(self.headers), "raw": raw,
                                          "body": json.loads(raw)})
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.end_headers()
                for start in range(0, len(payload), 7):
                    self.wfile.write(payload[start:start + 7])
                    self.wfile.flush()

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server.RequestHandlerClass = Handler


def frames(*events: tuple[str, dict[str, Any]], kind: str = "event") -> bytes:
    from hermes.model.wire.eventstream import encode

    header = ":event-type" if kind == "event" else ":exception-type"
    return b"".join(encode({header: name, ":content-type": "application/json", ":message-type": kind},
                           json.dumps(payload).encode()) for name, payload in events)


def assert_signed_as_sent(sent: dict[str, Any]) -> None:
    """The signature covers the bytes and Host this request carried (recomputed at its own X-Amz-Date)."""
    import datetime

    from hermes.model.aws_auth import Credentials, sign

    headers = {k: v for k, v in sent["headers"].items() if k.lower() not in ("authorization", "content-length",
                                                                           "accept-encoding", "accept")}
    when = datetime.datetime.strptime(sent["headers"]["X-Amz-Date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.UTC)
    key = Credentials(AWS_KEYS["AWS_ACCESS_KEY_ID"], AWS_KEYS["AWS_SECRET_ACCESS_KEY"], "session-token")
    again = sign("POST", sent["path"], headers, sent["raw"], key, "us-east-1", "bedrock", when)
    assert sent["headers"]["Authorization"] == again["Authorization"]
    assert "x-amz-security-token" in sent["headers"]["Authorization"]


def test_bedrock_converse_round_trip() -> None:
    """ConverseStream: signed request to `/model/{id}/converse-stream`, framed events folded into a turn."""
    payload = frames(
        ("messageStart", {"role": "assistant"}),
        ("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"reasoningContent": {"text": "plan é"}}}),
        ("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"reasoningContent": {"signature": "sig"}}}),
        ("contentBlockStop", {"contentBlockIndex": 0}),
        ("contentBlockDelta", {"contentBlockIndex": 1, "delta": {"text": "Looking"}}),
        ("contentBlockStop", {"contentBlockIndex": 1}),
        ("contentBlockStart", {"contentBlockIndex": 2, "start": {"toolUse": {"toolUseId": "t1", "name": "terminal"}}}),
        ("contentBlockDelta", {"contentBlockIndex": 2, "delta": {"toolUse": {"input": "{\"comm"}}}),
        ("contentBlockDelta", {"contentBlockIndex": 2, "delta": {"toolUse": {"input": "and\": \"ls\"}"}}}),
        ("contentBlockStop", {"contentBlockIndex": 2}),
        ("messageStop", {"stopReason": "tool_use"}),
        ("metadata", {"usage": {"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 4,
                                 "cacheWriteInputTokens": 2}}))
    with RawStandIn(payload, "application/vnd.amazon.eventstream") as server:
        route = resolve(RouteRequest(provider="bedrock", model="us.amazon.nova-2-lite-v1:0", base_url=BEDROCK,
                                     reasoning=Reasoning(True, "low")), {})
        turn = complete(route, ChatRequest(MESSAGES, TOOLS), {**AWS_KEYS, "http_proxy": server.url})
    sent = server.requests[0]
    assert sent["path"] == f"{BEDROCK}/model/us.amazon.nova-2-lite-v1%3A0/converse-stream"
    assert_signed_as_sent(sent)
    body = sent["body"]
    assert body["system"] == [{"text": "You are a test agent."}, {"cachePoint": {"type": "default"}}]
    assert body["messages"] == [{"role": "user", "content": [{"text": "list files"}]}]
    assert body["toolConfig"]["tools"][0]["toolSpec"]["name"] == "terminal"  # Nova: no cachePoint on tools
    assert body["additionalModelRequestFields"] == {"reasoningConfig": {"type": "enabled", "maxReasoningEffort": "low"}}
    assert turn.finish is Finish.TOOL_CALLS and turn.text == "Looking" and turn.reasoning == "plan é"
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("t1", "terminal", '{"command": "ls"}')]
    assert turn.usage is not None and turn.usage.prompt_tokens == 16 and turn.usage.cache_read_tokens == 4
    assert turn.usage.cache_write_tokens == 2 and turn.usage.input_tokens == 10
    assert turn.reasoning_details == ({"type": "thinking", "thinking": "plan é", "signature": "sig"},
                                      {"type": "bedrock.native_assistant", "model": "us.amazon.nova-2-lite-v1:0"})


def test_a_non_streamed_converse_reply_folds_like_its_stream() -> None:
    """`/converse` (what `main`'s side tasks send on Bedrock): one JSON reply, the same turn the
    stream of the same blocks gives."""
    reply = {"output": {"message": {"role": "assistant", "content": [
        {"reasoningContent": {"reasoningText": {"text": "plan é", "signature": "sig"}}},
        {"text": "Looking"},
        {"toolUse": {"toolUseId": "t1", "name": "terminal", "input": {"command": "ls"}}}]}},
        "stopReason": "tool_use", "usage": {"inputTokens": 10, "outputTokens": 5, "cacheReadInputTokens": 4}}
    with RawStandIn(json.dumps(reply).encode(), "application/json") as server:
        route = resolve(RouteRequest(provider="bedrock", model="us.amazon.nova-2-lite-v1:0", base_url=BEDROCK), {})
        turn = complete(route, ChatRequest(MESSAGES, TOOLS), {**AWS_KEYS, "http_proxy": server.url}, stream=False)
    sent = server.requests[0]
    assert sent["path"] == f"{BEDROCK}/model/us.amazon.nova-2-lite-v1%3A0/converse"
    assert_signed_as_sent(sent)
    assert turn.finish is Finish.TOOL_CALLS and turn.text == "Looking" and turn.reasoning == "plan é"
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("t1", "terminal", '{"command": "ls"}')]
    assert turn.usage is not None and turn.usage.prompt_tokens == 14 and turn.usage.completion_tokens == 5
    assert turn.reasoning_details[0] == {"type": "thinking", "thinking": "plan é", "signature": "sig"}


def test_bedrock_claude_streams_messages_events_inside_aws_frames() -> None:
    """InvokeModelWithResponseStream: each `chunk` carries one Anthropic event, base64; a Bedrock API
    key goes as a Bearer token instead of a signature."""
    import base64

    anthropic_events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi é"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
    ]
    payload = frames(*(("chunk", {"bytes": base64.b64encode(json.dumps(e).encode()).decode()})
                       for e in anthropic_events))
    with RawStandIn(payload, "application/vnd.amazon.eventstream") as server:
        route = resolve(RouteRequest(provider="bedrock", model="us.anthropic.claude-opus-5-5-v1:0",
                                     base_url=BEDROCK), {})
        turn = complete(route, ChatRequest(MESSAGES, TOOLS), {"AWS_BEARER_TOKEN_BEDROCK": "abk-1",
                                                               "http_proxy": server.url})
    sent = server.requests[0]
    assert sent["path"].startswith(f"{BEDROCK}/model/us.anthropic.claude-opus-5-5-v1")
    assert sent["path"].endswith("/invoke-with-response-stream")
    assert sent["headers"]["Authorization"] == "Bearer abk-1" and "X-Amz-Date" not in sent["headers"]
    assert turn.text == "hi é" and turn.finish is Finish.STOP


def test_a_bedrock_exception_frame_is_a_classified_error() -> None:
    from hermes.model import ModelError

    payload = frames(("messageStart", {"role": "assistant"})) + frames(
        ("throttlingException", {"message": "Too many requests, please wait before trying again."}), kind="exception")
    with RawStandIn(payload, "application/vnd.amazon.eventstream") as server:
        route = resolve(RouteRequest(provider="bedrock", model="amazon.nova-pro-v1:0", base_url=BEDROCK), {})
        with pytest.raises(ModelError) as raised:
            complete(route, ChatRequest(MESSAGES, TOOLS), {**AWS_KEYS, "http_proxy": server.url})
    assert raised.value.classified.reason.value == "rate_limit"


def test_gemini_native_round_trip_and_signature_replay() -> None:
    """streamGenerateContent over SSE; the call's thought signature comes back on the next request."""
    from hermes.model import build_request

    events = [
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "weigh é", "thought": True}]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [{"text": "Looking"}]}}]},
        {"candidates": [{"content": {"role": "model", "parts": [
            {"functionCall": {"id": "fc1", "name": "terminal", "args": {"command": "ls"}},
             "thoughtSignature": "c2ln"}]},
            "finishReason": "STOP"}],
         "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 4, "thoughtsTokenCount": 3,
                           "totalTokenCount": 16, "cachedContentTokenCount": 2}},
    ]
    payload = "".join(f"data: {json.dumps(e)}\r\n\r\n" for e in events).encode()
    with RawStandIn(payload, "text/event-stream") as server:
        route = resolve(RouteRequest(provider="gemini", model="gemini-3-pro", api_key="AIza-test",
                                     base_url="http://generativelanguage.googleapis.com/v1beta",
                                     reasoning=Reasoning(True, "high")), {})
        turn = complete(route, ChatRequest(MESSAGES, TOOLS), {"http_proxy": server.url})
    sent = server.requests[0]
    assert sent["path"] == "http://generativelanguage.googleapis.com/v1beta/models/gemini-3-pro:streamGenerateContent?alt=sse"
    assert sent["headers"]["x-goog-api-key"] == "AIza-test" and sent["headers"]["Accept"] == "text/event-stream"
    assert sent["body"]["systemInstruction"] == {"role": "system", "parts": [{"text": "You are a test agent."}]}
    assert sent["body"]["generationConfig"] == {"maxOutputTokens": 65535, "thinkingConfig": {
        "includeThoughts": True, "thinkingLevel": "high"}}
    assert "parametersJsonSchema" in sent["body"]["tools"][0]["functionDeclarations"][0]
    assert turn.finish is Finish.TOOL_CALLS and turn.text == "Looking" and turn.reasoning == "weigh é"
    assert [(c.id, c.name, c.arguments) for c in turn.tool_calls] == [("fc1", "terminal", '{"command":"ls"}')]
    assert turn.usage is not None and turn.usage.completion_tokens == 7 and turn.usage.cache_read_tokens == 2
    call = turn.tool_calls[0]
    history = (*MESSAGES, {"role": "assistant", "content": turn.text, "reasoning_details": list(turn.reasoning_details),
                           "tool_calls": [{"id": call.id, "type": "function",
                                           "function": {"name": call.name, "arguments": call.arguments}}]},
               {"role": "tool", "tool_call_id": call.id, "content": "a.txt"})
    replay = build_request(route, ChatRequest(history, TOOLS)).body["contents"]
    assert replay[1] == {"role": "model", "parts": [{"text": "Looking"}, {
        "functionCall": {"name": "terminal", "args": {"command": "ls"}, "id": "fc1"}, "thoughtSignature": "c2ln"}]}
    assert replay[2]["parts"][0]["functionResponse"] == {"name": "terminal", "response": {"output": "a.txt"},
                                                         "id": "fc1"}


def test_a_cancel_cuts_a_stream_the_server_will_close() -> None:
    """Ctrl+C mid-stream: an HTTP/1.0 server (the response closes the connection, so http.client lets go
    of `connection.sock` while the body is read) keeps streaming; the cancel still cuts the read at once."""
    import time

    from hermes.model import Cancel, Cancelled

    class Slow(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunk = {"choices": [{"index": 0, "delta": {"content": "x"}}]}
            for _ in range(200):  # 20 s of output unless cut
                try:
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.1)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        route = resolve(RouteRequest(provider="custom", model="m", base_url=url, api_key="sk-1"), {})
        cancel, seen = Cancel(), []

        def on_delta(delta: Any) -> None:
            seen.append(delta)
            if len(seen) == 3:
                threading.Timer(0.2, cancel.set).start()

        started = time.monotonic()
        with pytest.raises(Cancelled):
            complete(route, ChatRequest(MESSAGES, ()), {}, on_delta=on_delta, cancel=cancel)
        assert time.monotonic() - started < 3.0
    finally:
        server.shutdown()
        server.server_close()


def test_tls_trusts_a_root_the_machine_trusts(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A root in the machine's store (here `SSL_CERT_FILE`, which OpenSSL's store honours; a corporate
    proxy's root in `/etc/ssl` is the same path) verifies, as through `main`'s platform verifier."""
    import datetime
    import ssl

    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    def name(text: str) -> x509.Name:
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    now = datetime.datetime.now(datetime.UTC)
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca = (x509.CertificateBuilder().subject_name(name("corp root")).issuer_name(name("corp root"))
          .public_key(ca_key.public_key()).serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
          .not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    leaf = (x509.CertificateBuilder().subject_name(name("localhost")).issuer_name(ca.subject)
            .public_key(key.public_key()).serial_number(2).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    (tmp_path / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "leaf.pem").write_bytes(leaf.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "ca.pem"))
    events = [{"choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]}]
    with StandIn(events, done=True) as server:
        served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        served.load_cert_chain(tmp_path / "leaf.pem")
        server.server.socket = served.wrap_socket(server.server.socket, server_side=True)
        port = server.server.server_address[1]
        route = resolve(RouteRequest(provider="custom", model="m", base_url=f"https://localhost:{port}/v1",
                                     api_key="sk-1"), {})
        turn = complete(route, ChatRequest(MESSAGES, ()), {})
    assert turn.text == "ok"
