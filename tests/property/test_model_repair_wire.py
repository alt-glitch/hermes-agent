"""The REPAIR step always resends something new, stops within two moves, and never touches its input.

`main` resends after a refusal only when the reshape changed something (agent/turn_recovery.py:230-238,
agent/bedrock_adapter.py:715-731: "the same object back means no retry can help"); a repair that keeps
"changing" an already repaired request loops the recovery ladder on one refusal. And the transcript is
stored history: a repair works on a copy (main's image strip is copy-on-write,
agent/conversation_compression_image_shrink.py:122). For generated conversations (images in user and
tool turns, signed and encrypted reasoning, tool schemas with grammar keywords) and each refusal
wording, repairing again with the same refusal reaches None within two moves (the reasoning setting
takes two: a level, then none), no resend repeats the request it answers, and the input is unchanged.
"""
from __future__ import annotations

import copy
import json
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.model import ChatRequest, RouteRequest, classify, repair, resolve

PNG = "data:image/png;base64,iVBORw0KGgo="
REFUSALS = (
    (400, "Invalid PNG image."),
    (400, "tool message content must be a string"),
    (400, "messages.1.content.0: Invalid `signature` in `thinking` block"),
    (400, "The encrypted content could not be decrypted or parsed."),
    (400, "Unable to generate parser for this template. Automatic parser generation failed: error parsing grammar"),
    (400, "Reasoning is mandatory for this endpoint and cannot be disabled."),
    (422, '{"detail": [{"type": "extra_forbidden", "loc": ["body", "stream_options"], "msg": "Extra inputs"}]}'),
    (400, "This response_format type is unavailable now"),
    (400, "ValidationException: #/system/1: extraneous key [cachePoint] is not permitted"),
)
ROUTES = (("custom", "my-model", "http://127.0.0.1:8080/v1"), ("anthropic", "claude-sonnet-4-5", ""),
          ("openai-api", "gpt-5.5", ""), ("bedrock", "us.anthropic.claude-sonnet-4-5-v1:0", ""),
          ("bedrock", "arn:aws:bedrock:us-east-1:1:inference-profile/us.anthropic.claude-sonnet-4-5-v1:0", ""))
IMAGE = {"type": "image_url", "image_url": {"url": PNG}}
TEXT = st.builds(lambda t: {"type": "text", "text": t}, st.sampled_from(["a", "look", ""]))
CONTENT = st.one_of(st.sampled_from(["", "hi"]), st.lists(st.one_of(TEXT, st.just(IMAGE)), max_size=3))
DETAIL = st.sampled_from([
    {"type": "thinking", "thinking": "t", "signature": "s"}, {"type": "redacted_thinking", "data": "eA=="},
    {"type": "reasoning", "encrypted_content": "gAAA", "summary": []}, {"type": "reasoning.text", "text": "x"}])


@st.composite
def conversations(draw: st.DrawFn) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": "sys"}]
    for turn in range(draw(st.integers(1, 3))):
        messages.append({"role": "user", "content": draw(CONTENT)})
        assistant: dict[str, Any] = {"role": "assistant", "content": draw(st.sampled_from(["", "ok"]))}
        if draw(st.booleans()):
            assistant["reasoning_details"] = draw(st.lists(DETAIL, min_size=1, max_size=3))
            assistant["reasoning_content"] = "t"
        if draw(st.booleans()):
            assistant["codex_reasoning_items"] = [{"type": "reasoning", "encrypted_content": "gAAB"}]
        if draw(st.booleans()):
            assistant["tool_calls"] = [{"id": f"c{turn}", "type": "function",
                                        "function": {"name": "mail", "arguments": "{}"}}]
            messages.append(assistant)
            messages.append({"role": "tool", "tool_call_id": f"c{turn}", "content": draw(CONTENT)})
        else:
            messages.append(assistant)
    messages.append({"role": "user", "content": "next"})
    return messages


TOOLS = ({"type": "function", "function": {"name": "mail", "description": "Send.", "parameters": {
    "type": "object", "properties": {"to": {"type": "string", "format": "email", "pattern": ".+@.+"}}}}},)


@settings(max_examples=150, deadline=None)
@given(conversations(), st.sampled_from(ROUTES), st.sampled_from(REFUSALS), st.booleans(),
       st.sampled_from([None, "high", "off"]))
def test_a_repair_settles_in_one_move_and_leaves_its_input_alone(
        messages: list[dict[str, Any]], where: tuple[str, str, str], refusal: tuple[int, str], structured: bool,
        effort: str | None) -> None:
    from hermes.model import Reasoning

    provider, model, url = where
    reasoning = None if effort is None else Reasoning(effort != "off", None if effort == "off" else effort)
    route = resolve(RouteRequest(provider=provider, model=model, base_url=url, api_key="sk-ant-api03-x",
                                 reasoning=reasoning), {"AWS_REGION": "us-east-1"})
    request = ChatRequest(tuple(messages), TOOLS, response_format={"type": "json_object"} if structured else None)
    before = copy.deepcopy((messages, request.tools))
    refused = classify(*refusal)
    repaired = repair(route, request, refused)
    assert (list(request.messages), request.tools) == before, "repair changed the stored transcript"
    if repaired is None:
        return
    seen = [json.dumps(_wire(route, request), sort_keys=True)]
    while repaired is not None:
        sent = json.dumps(_wire(repaired.route, repaired.request), sort_keys=True)
        assert sent != seen[-1], f"{repaired.note}: the resend is the request just refused"
        seen.append(sent)
        assert len(seen) <= 3, f"{repaired.note}: still reshaping after two moves"
        repaired = repair(repaired.route, repaired.request, refused)


def _wire(route: Any, request: Any) -> Any:
    from hermes.model import build_request

    sent = build_request(route, request)
    return {"url": sent.url, "headers": sent.headers, "body": sent.body}
