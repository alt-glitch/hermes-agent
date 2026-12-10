"""AC1 (wire half): tool-call ids on the Anthropic Messages and Responses wires.

Generated transcripts draw ids from a small alphabet of overlapping spellings: duplicates across
and within turns, ``call|fc`` composites, characters Anthropic rejects (``a.x`` next to ``a_x``),
blanks, stored ``_dup`` names, and Responses calls whose ``id``/``call_id``/``response_item_id``
differ while the result names only one of them. Each call carries unique arguments so it can be
found on the wire.

Invariants per wire: call ids are unique in the request; every result names a call of its own
turn exactly once; and a result whose key is a stored spelling of exactly one call in its turn is
delivered under that call's wire id (no result moves to another call or vanishes).
"""

import json
from collections import Counter

from hypothesis import example, given, settings, strategies as st

from agent.anthropic_message_convert import convert_messages_to_anthropic
from agent.transports import get_transport

IDS = ["a", "a|x", "a_x", "a.x", "", "fc_1", "call_1", "call_1|fc_1", "a_dup1", "x", "t:0"]


def _call(spellings, tag):
    return {**spellings, "type": "function", "function": {"name": "t", "arguments": json.dumps({"n": tag})}}


call_spellings = st.fixed_dictionaries({"id": st.sampled_from(IDS)}, optional={
    "call_id": st.sampled_from(["call_1", "call_xyz", "a"]),
    "response_item_id": st.sampled_from(["fc_1", "fc_r", "fc_abc"]),
})
turn = st.lists(st.tuples(call_spellings, st.sampled_from(["id", "call_id", "response_item_id"]), st.booleans()),
                min_size=1, max_size=3)
transcripts = st.lists(turn, min_size=1, max_size=4)


def _build(turns, *, responses):
    """Messages plus, per expected delivery, (call tag, result content)."""
    messages, expected = [{"role": "user", "content": "go"}], []
    for j, calls in enumerate(turns):
        stored = [c if responses else {"id": c["id"]} for c, _, _ in calls]
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            _call(s, f"{j}.{k}") for k, s in enumerate(stored)]})
        for k, (spellings, key_field, answered) in enumerate(calls):
            if not answered:
                continue
            key = stored[k].get(key_field if responses else "id", stored[k]["id"])
            content = f"r{j}.{k}"
            messages.append({"role": "tool", "tool_call_id": key, "content": content})
            owners = [i for i, s in enumerate(stored) if key in {v for f, v in s.items()}]
            if owners == [k] and (key or not responses):
                expected.append((f"{j}.{k}", content))
    return messages, expected


def _check(calls, outputs, expected):
    """``calls``: (wire id, tag) in order; ``outputs``: (wire id, content) in order."""
    wire_ids = [w for w, _ in calls]
    assert len(set(wire_ids)) == len(wire_ids), f"duplicate wire call ids {wire_ids}"
    answered = Counter(w for w, _ in outputs)
    assert all(n == 1 for n in answered.values()), f"call answered twice {outputs}"
    assert set(answered) <= set(wire_ids), f"result names no call {outputs} {calls}"
    by_tag = dict((t, w) for w, t in calls)
    delivered = {c: w for w, c in outputs}
    for tag, content in expected:
        assert delivered.get(content) == by_tag[tag], f"{content} not delivered to call {tag}: {calls} {outputs}"


@settings(max_examples=400, deadline=None)
@given(transcripts)
@example([[({"id": "fc_abc", "call_id": "call_xyz"}, "id", True)]])
@example([[({"id": "a"}, "id", True)], [({"id": "a"}, "id", True)], [({"id": "a_dup1"}, "id", True)]])
@example([[({"id": "a"}, "id", True), ({"id": "a|x"}, "id", True)]])
def test_responses_wire_pairs_each_result_with_its_call(turns):
    messages, expected = _build(turns, responses=True)
    items = get_transport("codex_responses").convert_messages(messages)
    calls = [(i["call_id"], json.loads(i["arguments"])["n"]) for i in items if i["type"] == "function_call"]
    outputs = [(i["call_id"], i["output"]) for i in items if i["type"] == "function_call_output"]
    _check(calls, outputs, expected)


@settings(max_examples=400, deadline=None)
@given(transcripts)
@example([[({"id": "a.x"}, "id", True), ({"id": "a_x"}, "id", True)]])
@example([[({"id": ""}, "id", True), ({"id": ""}, "id", True)]])
def test_anthropic_wire_pairs_each_result_with_its_call(turns):
    messages, expected = _build(turns, responses=False)
    _, out = convert_messages_to_anthropic(messages)
    calls, outputs = [], []
    for i, m in enumerate(out):
        blocks = m["content"] if isinstance(m["content"], list) else []
        if m["role"] == "assistant":
            calls += [(b["id"], b["input"]["n"]) for b in blocks if b.get("type") == "tool_use"]
            continue
        results = [b for b in blocks if b.get("type") == "tool_result"]
        prev = out[i - 1] if i else {}
        prev_ids = {b.get("id") for b in prev.get("content", []) if isinstance(b, dict) and b.get("type") == "tool_use"}
        assert all(b["tool_use_id"] in prev_ids for b in results), f"tool_result not right after its tool_use: {out}"
        outputs += [(b["tool_use_id"], b["content"]) for b in results]
    _check(calls, outputs, expected)
