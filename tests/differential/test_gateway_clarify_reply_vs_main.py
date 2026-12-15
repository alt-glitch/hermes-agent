"""A chat's typed reply to a clarify question, read as `main`'s gateway reads it.

`main` (`approval/clarify_gateway.py` `_coerce_text_response_detailed`): an answer (a pick, free text, a
skip), a selection that picks nothing (the question stays armed for a retry) or prose (the gateway releases
the question and the message takes over the turn). The rewrite's reader is
`hermes.gateway.inbound.answers.read`. Both read the same replies: the cases `main`'s own tests pin
(tests/approval/test_clarify_gateway.py), plus replies drawn from digits, commas, spaces, signs and the
choices' own words, against single and multi-select questions with and without a recommended first choice.
"""

import json
import random

import pytest
from baseline import requires_baseline, run_baseline

from hermes.gateway.inbound import answers
from hermes.rpc.types import ClarifyQuestion

pytestmark = requires_baseline

MAIN = """
import json, sys
from approval import clarify_gateway as cm
out = []
for choices, multi, text in json.load(sys.stdin):
    entry = cm._ClarifyEntry("id", "sk", "Q?", choices or None, bool(multi) and bool(choices),
                             awaiting_text=not bool(choices))
    value, reason = cm._coerce_text_response_detailed(entry, text)
    if value == cm.SKIPPED:
        out.append(["picked", None])
    elif value is not None:
        out.append(["picked", json.loads(value) if entry.multi_select else value])
    else:
        out.append(["retry" if reason == "invalid_selection" else "prose", None])
print(json.dumps(out))
"""

CHOICES = [[], ["A", "B", "C"], ["staging", "prod"], ["Red (Recommended)", "Blue", "Green"],
           ["deploy now", "wait for review", "cancel"], ["Only one"]]
MINED = ["2", "b", "B", "1,2", "1 3", "99", "nope,nope", "skip", "Skip", " SKIP ", "-1", "0", "1,1,2",
         "staging, prod", "Red", "red (recommended)", "wait for review", "deploy now, cancel", "3, 1",
         "", "   ", "I'd rather talk about something else", "2.5", "+1", "1,", ",", "1, nope", "٣", "1 2 x"]
ALPHABET = ["1", "2", "3", "4", "0", "9", "-", "+", ",", " ", "  ", "a", "B", "red", "Blue", "prod",
            "staging", "skip", "now", "deploy", "wait", "for", "review", "(Recommended)", "x"]


def _cases() -> list[tuple[list[str], bool, str]]:
    rng = random.Random(4519)
    texts = MINED + ["".join(rng.choice(ALPHABET) for _ in range(rng.randint(1, 6))) for _ in range(400)]
    return [(choices, multi, text) for choices in CHOICES for multi in (False, True) for text in texts]


def _ours(choices: list[str], multi: bool, text: str) -> list[object]:
    question = ClarifyQuestion(id="q0", question="Q?", choices=tuple(choices), multi_select=multi and bool(choices))
    match answers.read(question, text):
        case answers.Picked(value=value):
            return ["picked", list(value) if isinstance(value, tuple) else value]
        case answers.Retry():
            return ["retry", None]
        case answers.Prose():
            return ["prose", None]


@pytest.fixture(scope="module")
def theirs() -> list[list[object]]:
    return run_baseline(MAIN, _cases())


def test_every_reply_reads_as_mains(theirs: list[list[object]]) -> None:
    cases = _cases()
    differ = [(case, mine, main) for case, main in zip(cases, theirs, strict=True)
              if (mine := _ours(*case)) != main]
    assert not differ, json.dumps(differ[:10], ensure_ascii=False)


def test_the_cases_reach_every_outcome(theirs: list[list[object]]) -> None:
    """The comparison is not vacuous: picks, skips, retries and prose all occur, singly and multi-selected."""
    kinds = {(case[1], main[0], main[1] is None) for case, main in zip(_cases(), theirs, strict=True)}
    assert {(False, "picked", False), (False, "picked", True), (False, "retry", True), (False, "prose", True),
            (True, "picked", False), (True, "retry", True), (True, "prose", True)} <= kinds
