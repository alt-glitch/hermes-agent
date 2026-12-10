"""AC6: a replayed assistant turn carries the thinking the native Anthropic wire accepts.

Generated latest-in-loop assistant turns mix signed, unsigned and redacted thinking with text and
tool_use, stored either as ``reasoning_details`` or as the ordered block sidecar. Invariants on the
converted turn: no unsigned thinking and no dataless redacted block; when the received turn's
leading thinking run holds a valid signed block, the turn still starts with thinking; kept thinking
and the turn's tool_use blocks keep their received order.
"""

import json

from hypothesis import example, given, settings, strategies as st

from agent.anthropic_message_convert import convert_messages_to_anthropic

thinking = st.one_of(
    st.builds(lambda t: {"type": "thinking", "thinking": t}, st.sampled_from(["draft", "", "plan"])),
    st.builds(lambda t, s: {"type": "thinking", "thinking": t, "signature": s},
              st.sampled_from(["real", "more"]), st.sampled_from(["sig1", "sig2"])),
    st.sampled_from([{"type": "redacted_thinking", "data": "opaque"}, {"type": "redacted_thinking"}]),
)


def _signed(b):
    return bool(b.get("data") if b["type"] == "redacted_thinking" else b.get("signature"))


@st.composite
def turns(draw):
    n_calls = draw(st.integers(0, 2))
    calls = [{"id": f"c{k}", "type": "function", "function": {"name": "t", "arguments": json.dumps({"k": k})}}
             for k in range(n_calls)]
    leading = draw(st.lists(thinking, min_size=1, max_size=3))
    if draw(st.booleans()):
        later = []
        for k in range(n_calls):
            later += draw(st.lists(thinking, max_size=1)) + [{"type": "tool_use", "id": f"c{k}", "name": "t", "input": {"k": k}}]
        assistant = {"role": "assistant", "content": "", "tool_calls": calls, "anthropic_content_blocks": leading + later}
    else:
        assistant = {"role": "assistant", "content": draw(st.sampled_from(["", "ok"])), "tool_calls": calls,
                     "reasoning_details": leading}
    return leading, assistant, [{"role": "tool", "tool_call_id": c["id"], "content": "r"} for c in calls]


@settings(max_examples=400, deadline=None)
@given(turns())
@example(([{"type": "thinking", "thinking": "draft"}, {"type": "thinking", "thinking": "real", "signature": "sig"}],
          {"role": "assistant", "content": "", "reasoning_details": [
              {"type": "thinking", "thinking": "draft"}, {"type": "thinking", "thinking": "real", "signature": "sig"}],
           "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
          [{"role": "tool", "tool_call_id": "c1", "content": "r"}]))
def test_latest_turn_replays_valid_thinking_first(turn):
    leading, assistant, results = turn
    _, out = convert_messages_to_anthropic([{"role": "user", "content": "q"}, assistant, *results],
                                           base_url=None, model="claude-opus-4-6")
    blocks = next(m["content"] for m in out if m["role"] == "assistant")
    kept = [b for b in blocks if b.get("type") in ("thinking", "redacted_thinking")]
    assert all(_signed(b) for b in kept), f"unsigned thinking on the wire: {blocks}"
    if any(_signed(b) for b in leading):
        assert blocks[0].get("type") in ("thinking", "redacted_thinking"), f"turn does not start with thinking: {blocks}"
    stored = assistant.get("anthropic_content_blocks") or assistant["reasoning_details"]
    signed_in = [b.get("signature") or b.get("data") for b in stored if b["type"] != "tool_use" and _signed(b)]
    assert [b.get("signature") or b.get("data") for b in kept] == signed_in
    assert [b["id"] for b in blocks if b.get("type") == "tool_use"] == [c["id"] for c in assistant["tool_calls"]]
