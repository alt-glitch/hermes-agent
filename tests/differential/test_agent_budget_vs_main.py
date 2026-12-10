"""The iteration cap (`agent.max_turns`): at the cap `main` asks the model once more for a final
answer in words, with its tools still on the request; the one-shot prints that answer. The same
scripted conversation through `main` and through this tree sends the same requests and prints the
same text."""
from __future__ import annotations

from pathlib import Path

import pytest
from tests.differential import oneshot

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CALL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "printf step"}}]}


@pytest.mark.parametrize("final", ["Here is what I did: two steps.", "<think>hmm</think>", ""])
def test_the_cap_asks_for_a_summary_as_main_does(tmp_path: Path, final: str) -> None:
    steps = [CALL, CALL, {"text": final}, {"text": "Second try."}]
    config = "agent:\n  max_turns: 2\n"
    main_out, main_requests = oneshot.run("main", tmp_path, "Keep going.", steps, config)
    our_out, our_requests = oneshot.run("ours", tmp_path, "Keep going.", steps, config)
    assert [r["messages"][1:] for r in our_requests] == [r["messages"][1:] for r in main_requests]
    assert our_out == main_out
