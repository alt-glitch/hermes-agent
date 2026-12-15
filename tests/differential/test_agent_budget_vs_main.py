"""The iteration cap (`agent.max_turns`): at the cap `main` asks the model once more for a final
answer in words, with its tools still on the request; the one-shot prints that answer. The same
scripted conversation through `main` and through this tree sends the same requests and prints the
same text. The opt-in budget warning (`agent.budget_warning_ratio`) is judged the same way, plus the
tool rows each side stored."""

import json
import re
import sqlite3
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CALL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "printf step"}}]}


@pytest.mark.parametrize("final", ["Here is what I did: two steps.", "<think>hmm</think>", ""])
def test_the_cap_asks_for_a_summary_as_main_does(tmp_path: Path, final: str) -> None:
    steps = [CALL, CALL, {"text": final}, {"text": "Second try."}]
    config = "agent:\n  max_turns: 2\n"
    main_out, main_requests = oneshot.run("main", tmp_path, "Keep going.", steps, config)
    our_out, our_requests = oneshot.run("ours", tmp_path, "Keep going.", steps, config)
    assert [r["messages"][1:] for r in our_requests] == as_intended([r["messages"][1:] for r in main_requests])
    assert our_out == main_out


def calls(n: int) -> list[dict]:
    """*n* rounds of distinct commands (`main` notes a third identical call in a row, which no case wants)."""
    return [{"tool_calls": [{"name": "terminal", "arguments": {"command": f"printf {k}"}}]} for k in range(n)]


# A round that only runs a program: `main` refunds its iteration (turn_tool_round.py), so the warning comes later.
CODE = [{"tool_calls": [{"name": "execute_code", "arguments": {"code": f"print({k})"}}]} for k in range(3)]
TWO = {"tool_calls": [{"name": "terminal", "arguments": {"command": "printf a"}},
                      {"name": "terminal", "arguments": {"command": "printf b"}}]}
DONE = {"text": "Done."}


def steady(value: object) -> object:
    """*value* with a program's measured run time zeroed (it differs between any two runs, not between the trees)."""
    return json.loads(re.sub(r'(\\?"duration_seconds\\?": )[0-9.]+', r"\g<1>0", json.dumps(value)))


def stored_results(home: Path) -> list[str]:
    """Each stored tool row's content, in order."""
    with sqlite3.connect(home / "state.db") as db:
        return [row[0] for row in db.execute("SELECT content FROM messages WHERE role = 'tool' ORDER BY id")]


@pytest.mark.parametrize(("ratio", "cap", "steps"), [
    pytest.param("0.5", 5, [*calls(4), DONE], id="half-of-five"),                 # min(2.5, 4): after the 3rd call
    pytest.param("0.99", 5, [*calls(4), DONE], id="capped-at-cap-less-one"),      # min(4.95, 4): after the 4th
    pytest.param("'0.4'", 5, [*calls(1), TWO, *calls(1), DONE], id="quoted-two-results"),  # the round's first
    pytest.param("1.5", 5, [*calls(4), DONE], id="out-of-range-is-off"),
    pytest.param("true", 5, [*calls(4), DONE], id="boolean-is-off"),
    pytest.param("0.5", 1, [*calls(1), DONE], id="a-cap-of-one-is-off"),
    pytest.param("0.5", 6, [CODE[0], CODE[1], *calls(3), DONE], id="program-rounds-are-refunded"),
    pytest.param("0.5", 6, [*calls(2), CODE[0], *calls(2), DONE], id="a-program-round-at-the-threshold"),
])
def test_the_budget_warning_lands_where_main_puts_it(tmp_path: Path, ratio: str, cap: int, steps: list) -> None:
    """`agent.budget_warning_ratio`: once per turn, on the tool result that crosses
    `min(ratio * cap, cap - 1)` model calls, appended before the row is stored."""
    config = f"agent:\n  max_turns: {cap}\n  budget_warning_ratio: {ratio}\n"
    programs = any(c is s for c in CODE for s in steps)
    if programs:   # a one-shot refuses execute_code unless told it may run unattended (both trees)
        config += "approvals:\n  single_query_mode: approve\n"
    main_out, main_requests = oneshot.run("main", tmp_path, "Keep going.", steps, config)
    our_out, our_requests = oneshot.run("ours", tmp_path, "Keep going.", steps, config)
    assert steady([r["messages"][1:] for r in our_requests]) == \
        steady(as_intended([r["messages"][1:] for r in main_requests]))
    assert our_out == main_out
    theirs, ours = stored_results(tmp_path / "main" / "home"), stored_results(tmp_path / "ours" / "home")
    assert steady(ours) == steady(as_intended(theirs))
    warned = sum("iteration budget checkpoint" in text for text in theirs)
    assert warned == (1 if ratio in ("0.5", "0.99", "'0.4'") and cap > 1 else 0)
    if programs:   # the program rounds ran (a refund needs them to)
        assert any('"status": "success"' in text for text in ours)
