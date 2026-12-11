"""A reply that stopped short, through `main` and through this tree (`hermes -z`): a stream that closed
after some words (the reply is kept and continued with `main`'s network nudge, the answer is the parts
joined), a stream reset after some words (a one-shot has no live display, so the request is sent again
whole), and a stream that closed while a tool call was being written (the dropped call is named in the
nudge). Each side must send the same requests (the last two messages of each) and print the same words
with the same exit code. The stand-in is `tests/e2e/failing_provider.py`; waits are the model layer's
and are judged in `test_model_recovery_vs_main.py`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_model_recovery_vs_main import ONE_KEY, PRIMARY, Case, run
from tests.differential import oneshot
from tests.differential.intended import as_intended
from tests.e2e import failing_provider

pytestmark = requires_main

OK = {"text": "hello there"}
SCENARIOS: dict[str, list[dict[str, Any]]] = {
    "a stream closed after some words: continued, the parts joined": [{"drop": "text", "text": "Half an ans"}, OK],
    "a stream reset after some words: asked again whole": [{"drop": "text-reset", "text": "Half an ans"}, OK],
    "a stream closed while a call was written: the call named": [{"drop": "tool", "text": "Let me"}, OK],
}
NAMES_THE_CALL_BY_ID = pytest.mark.xfail(
    reason="the model layer's partial reply names the dropped call by id (`AssistantTurn.truncated`), main's nudge "
           "names the tool (`terminal`); asked of the model lead in plans/model.md")


def tails(root: Path, side: str) -> list[Any]:
    """The last two messages of each turn request, the system prompt left out (it names each side's paths)."""
    sent = failing_provider.requests(root / side / "requests.jsonl")
    turns = [r for r in sent if r["method"] == "POST" and r["turn"]]
    return [[m for m in r["tail"] if m and m.get("role") != "system"] for r in turns]


@pytest.mark.parametrize("name", [pytest.param(name, marks=NAMES_THE_CALL_BY_ID) if "call" in name else name
                                  for name in SCENARIOS])
def test_a_reply_that_stopped_short_ends_as_on_main(tmp_path: Path, name: str) -> None:
    steps = SCENARIOS[name]
    main = run("main", tmp_path, Case(PRIMARY, ONE_KEY, steps))
    ours = run("ours", tmp_path, Case(PRIMARY, ONE_KEY, steps))
    assert (ours["stdout"], ours["exit"]) == (main["stdout"], main["exit"])
    assert ours["sent"] == as_intended(main["sent"])
    assert tails(tmp_path, "ours") == as_intended(tails(tmp_path, "main"))


CAPPED = {
    "an output cap cut the reply once: continued, the parts joined": [
        {"text": "The first half of the answer", "finish": "length"}, {"text": "and the second half."}],
    "an output cap cut every reply: the partial answer after four tries": [
        {"text": f"part {n}", "finish": "length"} for n in range(1, 5)],
}


@pytest.mark.parametrize("name", list(CAPPED))
def test_an_output_cap_is_continued_as_on_main(tmp_path: Path, name: str) -> None:
    usage = ("--usage-file", "$WORK/usage.json")
    code_main, out_main, sent_main = oneshot.invoke("main", tmp_path, "Explain it.", CAPPED[name], args=usage)
    code_ours, out_ours, sent_ours = oneshot.invoke("ours", tmp_path, "Explain it.", CAPPED[name], args=usage)
    assert (out_ours, code_ours) == (out_main, code_main)
    reports = [json.loads((tmp_path / side / "work" / "usage.json").read_text()) for side in ("main", "ours")]
    keys = ("completed", "partial", "failed", "interrupted", "api_calls")
    assert [{k: r.get(k) for k in keys} for r in reports][1] == {k: reports[0].get(k) for k in keys}

    def typed(bodies: list[dict]) -> list[list[dict]]:
        return [[m for m in b["messages"] if m["role"] != "system"] for b in bodies if b.get("tools")]

    assert typed(sent_ours) == as_intended(typed(sent_main))
