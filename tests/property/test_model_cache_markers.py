"""AC4: cache_control markers land only where the destination honours them.

Generated histories (string / None / "" / whitespace / list content with image and blank text
parts, across roles) decorated for the native Anthropic wire and the OpenAI-style envelope, with
tool-part markers on and off. Invariants: at most 4 markers; on the envelope no marker sits on a
blank text block, a role:tool message when tool-part markers are off, or at message level;
decoration is idempotent and never mutates its input.
"""

import copy
import json

from hypothesis import example, given, settings, strategies as st

from agent.prompt_caching import apply_anthropic_cache_control

texts = st.sampled_from(["", " ", "  \n", "hi", "list files", "\t"])
parts = st.one_of(
    texts.map(lambda t: {"type": "text", "text": t}),
    st.builds(lambda: {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}),
)
contents = st.one_of(st.none(), texts, st.lists(parts, max_size=3))
roles = st.sampled_from(["user", "assistant", "tool"])
messages = st.lists(st.builds(lambda r, c: {"role": r, "content": c}, roles, contents), min_size=1, max_size=8).map(
    lambda ms: [{"role": "system", "content": "You are a test agent."}, *ms])


def _markers(messages):
    found = []
    for i, msg in enumerate(messages):
        if "cache_control" in msg:
            found.append((i, None, msg))
        content = msg.get("content")
        if isinstance(content, list):
            for j, part in enumerate(content):
                if isinstance(part, dict) and "cache_control" in part:
                    found.append((i, j, msg))
    return found


@settings(max_examples=500, deadline=None)
@given(messages, st.booleans(), st.booleans())
@example([{"role": "system", "content": "s"}, {"role": "assistant", "content": [
    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}, {"type": "text", "text": "  "}]}],
    False, True)
@example([{"role": "system", "content": "s"}, {"role": "user", "content": " "}], False, True)
@example([{"role": "system", "content": "s"}, {"role": "user", "content": [
    {"type": "text", "text": "hi"}, {"type": "text", "text": ""}]}], False, False)
def test_markers_only_where_honoured(history, native, tool_part_markers):
    before = copy.deepcopy(history)
    out = apply_anthropic_cache_control(history, native_anthropic=native, tool_part_markers=tool_part_markers)
    assert history == before, "decoration mutated its input"
    found = _markers(out)
    assert len(found) <= 4
    if not native:
        for i, j, msg in found:
            assert j is not None, f"message-level marker on the envelope: {msg}"
            part = msg["content"][j]
            if part.get("type") == "text":
                assert str(part.get("text") or "").strip(), f"marker on a blank text block: {msg}"
            if msg.get("role") == "tool":
                assert tool_part_markers, f"part marker on role:tool with tool-part markers off: {msg}"
    again = apply_anthropic_cache_control(out, native_anthropic=native, tool_part_markers=tool_part_markers)
    assert json.dumps(again, sort_keys=True) == json.dumps(out, sort_keys=True)
