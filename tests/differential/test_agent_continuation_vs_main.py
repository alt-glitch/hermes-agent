"""A reply that stopped short, through `main` and through this tree (`hermes -z`): a stream that closed
after some words (the reply is kept and continued with `main`'s network nudge, the answer is the parts
joined), a stream reset after some words (a one-shot has no live display, so the request is sent again
whole), and a stream that closed while a tool call was being written (the dropped call is named in the
nudge). Each side must send the same requests (the last two messages of each) and print the same words
with the same exit code. The stand-in is `tests/e2e/failing_provider.py`; waits are the model layer's
and are judged in `test_model_recovery_vs_main.py`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_model_recovery_vs_main import ONE_KEY, PRIMARY, run
from tests.e2e import failing_provider

pytestmark = requires_main

OK = {"text": "hello there"}
SCENARIOS: dict[str, Any] = {
    "a stream closed after some words: continued, the parts joined": [{"drop": "text", "text": "Half an ans"}, OK],
    "a stream reset after some words: asked again whole": [{"drop": "text-reset", "text": "Half an ans"}, OK],
    "a stream closed while a call was written: the call named": pytest.param(
        [{"drop": "tool", "text": "Let me"}, OK], marks=pytest.mark.xfail(
            reason="the model layer's partial reply names the dropped call by id (`AssistantTurn.truncated`), "
                   "main's nudge names the tool (`terminal`); asked of the model lead in plans/model.md")),
}


def tails(root: Path, side: str) -> list[Any]:
    """The last two messages of each turn request, the system prompt left out (it names each side's paths)."""
    sent = failing_provider.requests(root / side / "requests.jsonl")
    turns = [r for r in sent if r["method"] == "POST" and r["turn"]]
    return [[m for m in r["tail"] if m and m.get("role") != "system"] for r in turns]


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_a_reply_that_stopped_short_ends_as_on_main(tmp_path: Path, name: str) -> None:
    steps = SCENARIOS[name]
    main = run("main", tmp_path, PRIMARY, ONE_KEY, steps)
    ours = run("ours", tmp_path, PRIMARY, ONE_KEY, steps)
    assert (ours["stdout"], ours["exit"]) == (main["stdout"], main["exit"])
    assert ours["sent"] == main["sent"]
    assert tails(tmp_path, "ours") == tails(tmp_path, "main")
