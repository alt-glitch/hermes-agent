"""The REPAIR step against a local stand-in: the endpoint refuses the first request with the
provider's own wording, `repair` reshapes it, and the resend is accepted.

Each case asserts that the second request on the wire is the one `repair` describes and that it
differs from the first exactly as `main` changes its resend (agent/turn_recovery.py and friends,
pointers per case). Two cases are differential: `contracts/intended/fixtures/provider_wire_repair.json`
holds what changed between `main`'s refused request and its resend, captured by driving `main`'s turn
loop at the same stand-in (`_refs/tmp/model-wire/scripts/capture_repair.py`).
"""
from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from hermes.model import (
    ChatRequest,
    ModelError,
    Reasoning,
    Route,
    RouteRequest,
    build_request,
    complete,
    repair,
    resolve,
)

MAIN = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "intended" / "fixtures"
                   / "provider_wire_repair.json").read_text(encoding="utf-8"))
PNG = "data:image/png;base64,iVBORw0KGgo="
CHAT_OK = b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in (
    {"choices": [{"index": 0, "delta": {"content": "fine"}}]},
    {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})) + b"data: [DONE]\n\n"
MESSAGES_OK = b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in (
    {"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "fine"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 1}},
    {"type": "message_stop"}))
RESPONSES_OK = b"".join(f"data: {json.dumps(e)}\n\n".encode() for e in (
    {"type": "response.output_text.delta", "output_index": 0, "item_id": "m", "delta": "fine"},
    {"type": "response.completed", "response": {"status": "completed"}}))


class Refusing:
    """Refuses the first POST with (status, body), answers the rest with *ok*; keeps every request."""

    def __init__(self, status: int, body: str, ok: bytes) -> None:
        self.requests: list[dict[str, Any]] = []
        refusing = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                refusing.requests.append({"path": self.path, "headers": dict(self.headers), "body": sent})
                first = len(refusing.requests) == 1
                payload = body.encode() if first else ok
                self.send_response(status if first else 200)
                self.send_header("Content-Type", "application/json" if first else "text/event-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> Refusing:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def refusing(request: pytest.FixtureRequest) -> Iterator[Refusing]:
    status, body, ok = request.param
    with Refusing(status, body, ok) as server:
        yield server


def _route(url: str, *, provider: str = "custom", model: str = "my-local-model", path: str = "/v1",
           reasoning: Reasoning | None = None, purpose: str = "main") -> Route:
    return resolve(RouteRequest(provider=provider, model=model, base_url=url + path, api_key="sk-local",
                                reasoning=reasoning, purpose=purpose), {})


def _refuse_then_repair(server: Refusing, route: Route, request: ChatRequest) -> tuple[Any, dict[str, Any]]:
    """Send, take the refusal, repair, resend; the repaired pair and the second request seen."""
    with pytest.raises(ModelError) as refused:
        complete(route, request, {})
    repaired = repair(route, request, refused.value.classified)
    assert repaired is not None, f"no repair for {refused.value.classified}"
    turn = complete(repaired.route, repaired.request, {})
    assert turn.text == "fine" and len(server.requests) == 2
    expected = build_request(repaired.route, repaired.request)
    assert server.requests[1]["body"] == json.loads(json.dumps(expected.body))
    return repaired, server.requests[1]["body"]


def _changed(first: dict[str, Any], second: dict[str, Any]) -> dict[str, list[Any]]:
    return {k: [first.get(k), second.get(k)] for k in sorted(set(first) | set(second)) if first.get(k) != second.get(k)}


def _main_case(name: str) -> tuple[int, str, bytes]:
    return MAIN[name]["status"], MAIN[name]["body"], CHAT_OK


@pytest.mark.parametrize("refusing", [_main_case("stream_options")], indirect=True)
def test_a_refused_stream_options_is_resent_without_it_as_main_does(refusing: Refusing) -> None:
    route = _route(refusing.url)
    request = ChatRequest(({"role": "user", "content": "hi"},), ())
    repaired, second = _refuse_then_repair(refusing, route, request)
    assert not repaired.route.stream_usage
    assert _changed(refusing.requests[0]["body"], second) == MAIN["stream_options"]["changed"]


@pytest.mark.parametrize("refusing", [_main_case("reasoning_cannot_be_off")], indirect=True)
def test_reasoning_that_cannot_be_off_is_resent_at_low_effort_as_main_does(refusing: Refusing) -> None:
    route = _route(refusing.url, reasoning=Reasoning(False, None))
    _, second = _refuse_then_repair(refusing, route, ChatRequest(({"role": "user", "content": "hi"},), ()))
    assert _changed(refusing.requests[0]["body"], second) == MAIN["reasoning_cannot_be_off"]["changed"]


IMAGES = (
    {"role": "user", "content": [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": PNG}}]},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
        "name": "shot", "arguments": "{}"}}]},
    {"role": "tool", "tool_call_id": "c1", "content": [{"type": "image_url", "image_url": {"url": PNG}}]},
    {"role": "user", "content": [{"type": "image_url", "image_url": {"url": PNG}}]},
    {"role": "user", "content": "and?"},
)


@pytest.mark.parametrize("refusing", [(400, json.dumps({"error": {"message": "Invalid PNG image."}}), CHAT_OK)],
                         indirect=True)
def test_a_refused_image_leaves_every_image_out(refusing: Refusing) -> None:
    """agent/message_sanitization.py:364-394: image parts go; an emptied tool turn says so, any other
    emptied message goes."""
    _, second = _refuse_then_repair(refusing, _route(refusing.url), ChatRequest(IMAGES, ()))
    assert [m.get("content") for m in second["messages"]] == [
        [{"type": "text", "text": "look"}], "",
        "[image content removed — server does not support images]", "and?"]


@pytest.mark.parametrize("refusing", [(400, json.dumps({"error": {
    "message": "tool message content must be a string"}}), CHAT_OK)], indirect=True)
def test_image_tool_results_go_as_text_where_tool_content_must_be_a_string(refusing: Refusing) -> None:
    """agent/vision_message_prep.py:259-292."""
    messages = (*IMAGES[1:2], {"role": "tool", "tool_call_id": "c1", "content": [
        {"type": "text", "text": "screenshot taken"}, {"type": "image_url", "image_url": {"url": PNG}}]},
        {"role": "user", "content": "and?"})
    _, second = _refuse_then_repair(refusing, _route(refusing.url), ChatRequest(messages, ()))
    assert second["messages"][1]["content"] == "screenshot taken"


SCHEMA_TOOLS = ({"type": "function", "function": {"name": "mail", "description": "Send.", "parameters": {
    "type": "object", "properties": {"to": {"type": "string", "format": "email", "pattern": "^.+@.+$"},
                                     "format": {"type": "string"}}}}},)


@pytest.mark.parametrize("refusing", [(400, json.dumps({"error": {"message": (
    "Unable to generate parser for this template. Automatic parser generation failed: error parsing grammar")}}),
    CHAT_OK)], indirect=True)
def test_llama_cpp_gets_tool_schemas_without_pattern_and_format(refusing: Refusing) -> None:
    """tools/schema_sanitizer.py:381-427: the keywords go from schema nodes; a property named `format` stays."""
    _, second = _refuse_then_repair(refusing, _route(refusing.url), ChatRequest(
        ({"role": "user", "content": "mail bob"},), SCHEMA_TOOLS))
    assert second["tools"][0]["function"]["parameters"]["properties"] == {
        "to": {"type": "string"}, "format": {"type": "string"}}


THINKING = (
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "hello", "reasoning_content": "thought", "reasoning_details": [
        {"type": "thinking", "thinking": "thought", "signature": "sig-from-another-key"}]},
    {"role": "user", "content": "again"},
)


def test_signed_thinking_the_endpoint_will_not_verify_is_left_out() -> None:
    """agent/anthropic_thinking_replay.py:127-204: signed blocks and their readable mirror go. Built,
    not sent: only Anthropic's own host replays signed thinking, and a stand-in cannot be that host."""
    from hermes.model import classify

    route = resolve(RouteRequest(provider="anthropic", model="claude-sonnet-4-5", api_key="sk-ant-api03-x"), {})
    request = ChatRequest(THINKING, ())
    refused = classify(400, "messages.1.content.0: Invalid `signature` in `thinking` block")
    repaired = repair(route, request, refused)
    assert repaired is not None
    first = build_request(route, request).body["messages"][1]["content"]
    second = build_request(repaired.route, repaired.request).body["messages"][1]["content"]
    assert [b["type"] for b in first] == ["thinking", "text"] and [b["type"] for b in second] == ["text"]
    assert "reasoning_content" not in repaired.request.messages[1]


ENCRYPTED = (
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "hello", "reasoning_details": [
        {"type": "reasoning", "encrypted_content": "gAAA-sealed", "summary": []}]},
    {"role": "user", "content": "again"},
)


@pytest.mark.parametrize("refusing", [(400, json.dumps({"error": {
    "code": "invalid_encrypted_content", "message": "The encrypted content could not be decrypted or parsed."}}),
    RESPONSES_OK)], indirect=True)
def test_encrypted_reasoning_the_endpoint_cannot_open_is_left_out(refusing: Refusing) -> None:
    """agent/turn_recovery_codex.py:42-88 (Responses only)."""
    route = resolve(RouteRequest(provider="openai-api", model="gpt-5.5", base_url=refusing.url + "/v1",
                                 api_key="sk-local"), {})
    _, second = _refuse_then_repair(refusing, route, ChatRequest(ENCRYPTED, ()))
    kinds = lambda body: [i.get("type") for i in body["input"]]  # noqa: E731
    assert "reasoning" in kinds(refusing.requests[0]["body"]) and "reasoning" not in kinds(second)


@pytest.mark.parametrize("refusing", [(400, json.dumps({"error": {
    "message": "This response_format type is unavailable now"}}), CHAT_OK)], indirect=True)
def test_a_side_task_resends_without_a_refused_response_format(refusing: Refusing) -> None:
    """agent/auxiliary_structured_output.py:114-127."""
    route = _route(refusing.url, purpose="auxiliary")
    request = ChatRequest(({"role": "user", "content": "title"},), (), response_format={"type": "json_object"})
    _, second = _refuse_then_repair(refusing, route, request)
    assert refusing.requests[0]["body"]["response_format"] == {"type": "json_object"}
    assert "response_format" not in second


def test_what_main_does_not_repair_gets_no_repair() -> None:
    """A plain 400 on the conversation, roles that must alternate: `main` falls back instead
    (agent/turn_api_error.py:344-406, agent/error_classifier.py:645-647)."""
    from hermes.model import classify

    route = _route("http://127.0.0.1:9")
    request = ChatRequest(({"role": "user", "content": "hi"},), ())
    for status, wording in ((400, "Unsupported parameter: 'temperature' is not supported with this model."),
                            (400, "Conversation roles must alternate user/assistant/user/assistant/...")):
        assert repair(route, request, classify(status, wording)) is None
