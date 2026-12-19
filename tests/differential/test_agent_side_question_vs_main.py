"""`/btw`'s fallback transcript and fork history against `main`'s, on generated conversations.

When the side-question fork fails or answers nothing, one tool-less request answers over a rendered transcript
(`main`'s `render_history_for_side_question`): user, assistant and tool rows labelled, a tool-calling assistant
row named by its tools, each message cut at 2,000 characters, the newest rows kept within 24,000 with a marker
for what was left out, the text of a multimodal message's parts joined. The fork itself starts from the
history trimmed back to the last finished answer (`trim_snapshot_for_fork`). Both must be `main`'s for any
conversation.
"""

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.agent.delegation.fork import render, trimmed

pytestmark = requires_baseline

_MAIN = """
import json, sys
from agent.side_question import render_history_for_side_question, trim_snapshot_for_fork
print(json.dumps([[render_history_for_side_question(h), trim_snapshot_for_fork(h)] for h in json.load(sys.stdin)]))
"""

_text = st.one_of(st.sampled_from(("", "  ", "ok", "Turn done.\n\nNext step?", "  padded  ")),
                  st.integers(1, 9000).map(lambda n: ("word " * n)[:n]))
_parts = st.lists(st.one_of(st.builds(lambda t: {"type": "text", "text": t}, _text),
                            st.just({"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}})),
                  min_size=1, max_size=3)
_call = st.builds(lambda name, n: {"id": f"call_{n}", "type": "function",
                                   "function": {"name": name, "arguments": "{}"}},
                  st.sampled_from(("terminal", "read_file", "web_search")), st.integers(0, 99))
_row = st.one_of(
    st.builds(lambda c: {"role": "user", "content": c}, st.one_of(_text, _parts)),
    st.builds(lambda c: {"role": "assistant", "content": c}, _text),
    st.builds(lambda c, calls: {"role": "assistant", "content": c, "tool_calls": calls}, _text,
              st.lists(_call, min_size=1, max_size=3)),
    st.builds(lambda c: {"role": "tool", "content": c, "tool_call_id": "call_1"}, _text),
    st.builds(lambda c: {"role": "system", "content": c}, _text),
)


@given(histories=st.lists(st.lists(_row, max_size=40), min_size=20, max_size=20))
@settings(max_examples=5, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
def test_the_fallback_transcript_and_the_fork_history_are_mains(histories):
    theirs = run_baseline(_MAIN, histories)
    ours = [[render(h), trimmed(h)] for h in histories]
    for history, mine, main in zip(histories, ours, theirs, strict=True):
        assert mine == main, history
