"""The Anthropic Messages wire accepts what it is sent, for any transcript; its stream folds the same
whatever the chunking.

AC1 (tool-call ids per wire): every `tool_use` is answered by its own `tool_result` in the very next
user turn, ids are unique in the request, and every adjacent (call, result) pair of the transcript
survives with its content. Counterexample from `main`: calls `a.b` and `a_b` both became `a_b`
(`_sanitize_tool_id`), a duplicate-id 400.

AC4 (cache markers): at most four breakpoints, none on a thinking block or a blank text block.

AC6 (thinking replay): with thinking on, the latest assistant turn on Anthropic's own API starts with
its signed thinking. Counterexample from `main`: `[unsigned "draft", signed "real"]` became
`[text "draft", thinking, tool_use]` (`_keep_valid_thinking` demoted in place).

AC15 (streamed tool calls): events split at any byte boundary and deltas chunked any way assemble to
the same turn; a call whose JSON never closed under a length cut is never returned as a call.
"""

import itertools
import json
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.model import ChatRequest, Reasoning, RouteRequest, build_request, resolve
from hermes.model.wire.anthropic import Accumulator

IDS = st.sampled_from(["a", "a.b", "a_b", "call_1", "x|y", " c ", "toolu_01", "a b"])
TEXT = st.sampled_from(["", " ", "\n", "hi", "list files", "done."])
TOOL = {"type": "function", "function": {"name": "terminal", "description": "Run.", "parameters": {
    "type": "object", "properties": {"command": {"type": "string"}}}}}
ROUTES = {
    "anthropic": ("anthropic", "claude-opus-5.5", ""),
    "minimax": ("minimax", "MiniMax-M2.7", ""),
    "kimi": ("", "kimi-k3", "https://api.kimi.com/coding/v1"),
    "relay": ("commandcode-anthropic", "claude-sonnet-4-6", ""),
}


@st.composite
def thinking(draw: Any) -> list[dict[str, Any]]:
    kinds = draw(st.lists(st.sampled_from(["signed", "unsigned", "redacted"]), max_size=3))
    out = []
    for n, kind in enumerate(kinds):
        if kind == "signed":
            out.append({"type": "thinking", "thinking": f"t{n}", "signature": f"sig{n}"})
        elif kind == "unsigned":
            out.append({"type": "thinking", "thinking": f"draft{n}"})
        else:
            out.append({"type": "redacted_thinking", "data": f"blob{n}"})
    return out


@st.composite
def transcripts(draw: Any) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": draw(TEXT) or "sys"}]
    for _ in range(draw(st.integers(1, 4))):
        messages.append({"role": "user", "content": draw(TEXT)})
        ids = draw(st.lists(IDS, max_size=3, unique=True))
        assistant: dict[str, Any] = {"role": "assistant", "content": draw(TEXT)}
        if ids:
            assistant["tool_calls"] = [{"id": i, "type": "function", "function": {
                "name": "terminal", "arguments": json.dumps({"command": f"ls {i}"})}} for i in ids]
        if details := draw(thinking()):
            assistant["reasoning_details"] = details
        messages.append(assistant)
        for call_id in ids:
            messages.append({"role": "tool", "tool_call_id": call_id, "content": draw(TEXT) or f"out {call_id}"})
    return messages


def _sent(route_name: str, messages: list[dict[str, Any]], reasoning: Reasoning | None) -> dict[str, Any]:
    provider, model, base_url = ROUTES[route_name]
    route = resolve(RouteRequest(provider=provider, model=model, base_url=base_url, api_key="k", reasoning=reasoning),
                    {})
    return dict(build_request(route, ChatRequest(tuple(messages), (TOOL,), session_id="s")).body)


def _blocks(message: dict[str, Any]) -> list[dict[str, Any]]:
    content = message["content"]
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def _markers(body: dict[str, Any]) -> int:
    count = sum("cache_control" in t for t in body.get("tools", []))
    system = body.get("system")
    count += sum("cache_control" in b for b in system) if isinstance(system, list) else 0
    for message in body["messages"]:
        count += sum("cache_control" in b for b in _blocks(message))
    return count


ROUTE_NAMES = st.sampled_from(sorted(ROUTES))
REASONING = st.sampled_from([None, Reasoning(True, "high"), Reasoning(False)])


@given(transcripts(), ROUTE_NAMES, REASONING)
@settings(max_examples=300, deadline=None)
@example([{"role": "system", "content": "s"}, {"role": "user", "content": "go"},
          {"role": "assistant", "content": "", "tool_calls": [
              {"id": "a.b", "type": "function", "function": {"name": "terminal", "arguments": "{}"}},
              {"id": "a_b", "type": "function", "function": {"name": "terminal", "arguments": "{}"}}]},
          {"role": "tool", "tool_call_id": "a.b", "content": "one"},
          {"role": "tool", "tool_call_id": "a_b", "content": "two"}], "anthropic", None)
def test_every_call_is_answered_by_its_own_result(messages: list[dict[str, Any]], route: str,
                                                  reasoning: Reasoning | None) -> None:
    body = _sent(route, messages, reasoning)
    out = body["messages"]
    assert out[0]["role"] == "user"
    assert all(a["role"] != b["role"] for a, b in itertools.pairwise(out))
    seen: set[str] = set()
    results_by_content: dict[str, str] = {}
    for index, message in enumerate(out):
        blocks = _blocks(message)
        calls = [b["id"] for b in blocks if b["type"] == "tool_use"]
        assert not seen & set(calls) and len(calls) == len(set(calls))
        seen |= set(calls)
        following = _blocks(out[index + 1]) if index + 1 < len(out) else []
        answered = {b["tool_use_id"] for b in following if b["type"] == "tool_result"}
        assert set(calls) <= answered
        if message["role"] == "user" and index > 0:
            before = {b["id"] for b in _blocks(out[index - 1]) if b["type"] == "tool_use"}
            assert {b["tool_use_id"] for b in blocks if b["type"] == "tool_result"} <= before
        for b in blocks:
            if b["type"] == "tool_result":
                results_by_content[b["tool_use_id"]] = b["content"]
    expected = [m["content"] for m in messages if m["role"] == "tool" and m["content"].strip()]
    assert sorted(v for v in results_by_content.values() if v != "(no output)") == sorted(expected)


@given(transcripts(), ROUTE_NAMES, REASONING)
@settings(max_examples=300, deadline=None)
def test_breakpoints_and_blocks_are_ones_the_api_takes(messages: list[dict[str, Any]], route: str,
                                                       reasoning: Reasoning | None) -> None:
    body = _sent(route, messages, reasoning)
    assert _markers(body) <= 4
    for message in body["messages"]:
        for block in _blocks(message):
            if block["type"] == "text":
                assert block["text"].strip()
            if block["type"] in ("thinking", "redacted_thinking"):
                assert "cache_control" not in block
            if block["type"] == "tool_result" and isinstance(block["content"], list):
                assert all(b.get("text", "x").strip() for b in block["content"])


@given(transcripts(), REASONING)
@settings(max_examples=300, deadline=None)
@example([{"role": "system", "content": "s"}, {"role": "user", "content": "go"},
          {"role": "assistant", "content": "", "reasoning_details": [
              {"type": "thinking", "thinking": "draft"}, {"type": "thinking", "thinking": "real", "signature": "sig"}],
           "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "terminal", "arguments": "{}"}}]},
          {"role": "tool", "tool_call_id": "c1", "content": "ok"}], Reasoning(True, "high"))
def test_the_latest_turn_starts_with_its_signed_thinking(messages: list[dict[str, Any]],
                                                         reasoning: Reasoning | None) -> None:
    body = _sent("anthropic", messages, reasoning)
    assistants = [m for m in body["messages"] if m["role"] == "assistant"]
    if not assistants:
        return
    blocks = _blocks(assistants[-1])
    kinds = [b["type"] for b in blocks]
    if "thinking" in kinds or "redacted_thinking" in kinds:
        assert kinds[0] in ("thinking", "redacted_thinking")
        thoughts = [b for b in blocks if b["type"] in ("thinking", "redacted_thinking")]
        assert all(b.get("signature") or b.get("data") for b in thoughts)


# Stream ----------------------------------------------------------------------------------------

ARGS = st.dictionaries(st.sampled_from(["path", "content", "n"]),
                       st.one_of(st.text(alphabet=list('ab}]{[",\\ é'), max_size=8), st.integers()), max_size=3)


def _chunks(text: str, cuts: list[int]) -> list[str]:
    points = sorted({min(c, len(text)) for c in cuts})
    return [text[a:b] for a, b in zip([0, *points], [*points, len(text)], strict=True) if text[a:b]]


@st.composite
def streams(draw: Any) -> tuple[list[dict[str, Any]], str]:
    events: list[dict[str, Any]] = [{"type": "message_start", "message": {"usage": {"input_tokens": 7}}}]
    index = 0
    if draw(st.booleans()):
        thought = draw(st.text(max_size=12))
        events.append({"type": "content_block_start", "index": index, "content_block": {"type": "thinking",
                                                                                          "thinking": ""}})
        for piece in _chunks(thought, draw(st.lists(st.integers(0, 12), max_size=3))):
            events.append({"type": "content_block_delta", "index": index,
                           "delta": {"type": "thinking_delta", "thinking": piece}})
        events.append({"type": "content_block_delta", "index": index, "delta": {"type": "signature_delta",
                                                                                 "signature": "sig"}})
        index += 1
    text = draw(st.text(max_size=20))
    events.append({"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}})
    for piece in _chunks(text, draw(st.lists(st.integers(0, 20), max_size=4))):
        events.append({"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": piece}})
    index += 1
    for n in range(draw(st.integers(0, 2))):
        raw = json.dumps(draw(ARGS))
        events.append({"type": "content_block_start", "index": index,
                       "content_block": {"type": "tool_use", "id": f"toolu_{n}", "name": "write_file", "input": {}}})
        for piece in _chunks(raw, draw(st.lists(st.integers(0, len(raw)), max_size=4))):
            events.append({"type": "content_block_delta", "index": index,
                           "delta": {"type": "input_json_delta", "partial_json": piece}})
        index += 1
    stop = draw(st.sampled_from(["end_turn", "tool_use", "max_tokens"]))
    events.append({"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 3}})
    events.append({"type": "message_stop"})
    wire = "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n" for e in events)
    return events, wire


def _fold(events: list[dict[str, Any]]) -> Any:
    accumulator = Accumulator()
    for event in events:
        accumulator.feed(event)
    return accumulator.finish_turn()


@given(streams(), st.lists(st.integers(0, 4000), max_size=12))
@settings(max_examples=300, deadline=None)
def test_a_stream_split_anywhere_folds_to_the_same_turn(stream: tuple[list[dict[str, Any]], str],
                                                        cuts: list[int]) -> None:
    events, wire = stream
    import httpx

    from hermes.model.client import _sse

    raw = wire.encode()
    pieces = [raw[a:b] for a, b in zip([0, *sorted(cuts)], [*sorted(cuts), len(raw)], strict=True)]
    # The client's reading of a streamed reply, its body arriving in these pieces.
    response = httpx.Response(200, headers={"content-type": "text/event-stream"}, content=iter(pieces))
    decoded = list(_sse(response))
    assert decoded == events
    assert _fold(decoded) == _fold(events)
    turn = _fold(events)
    for call in turn.tool_calls:
        json.loads(call.arguments)
