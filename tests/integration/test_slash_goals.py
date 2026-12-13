"""A standing goal's row in a real state.db (`hermes.slash.goals`): what `main`'s `GoalState` wrote
loads and saves back with the same keys, and a goal replaced or cleared while the judge ran is never
overwritten by the judge's verdict (`main`'s `unless_replaced`)."""

import json
import sqlite3
from pathlib import Path

from hermes.core.ids import stored_session_id
from hermes.slash.goals import GoalManager
from hermes.store.sessions import open_state

SESSION = stored_session_id("20261213_101010_abcdef12")
# A row as main's GoalState.to_json writes it (asdict order, nulls, a gate and a wait it set).
MAINS_ROW = {
    "goal": "ship it", "status": "active", "turns_used": 3, "max_turns": 20, "created_at": 1797150000.5,
    "last_turn_at": 1797150100.25, "last_verdict": "continue", "last_reason": "tests still red",
    "paused_reason": None, "consecutive_parse_failures": 0, "consecutive_transport_failures": 1,
    "subgoals": ["docs updated"], "waiting_on_pid": None, "waiting_on_session": None, "waiting_until": 0.0,
    "waiting_on_delegations": 0, "waiting_reason": None, "waiting_since": 0.0,
    "contract": {"outcome": "", "verification": "pytest passes", "constraints": "", "boundaries": "",
                 "stop_when": ""},
    "gates": [{"command": "pytest -q", "timeout_seconds": 300, "max_retries": 3, "attempts": 0,
               "last_exit_code": None, "last_output_tail": "", "frozen": {}}],
}


def _row(home: Path) -> dict[str, object]:
    with sqlite3.connect(home / "state.db") as conn:
        (value,), = conn.execute("SELECT value FROM state_meta WHERE key = ?", (f"goal:{SESSION}",)).fetchall()
    return json.loads(value)


def _write(home: Path, row: dict[str, object]) -> None:
    with sqlite3.connect(home / "state.db") as conn:
        conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)",
                     (f"goal:{SESSION}", json.dumps(row)))


def test_mains_row_loads_and_saves_back_with_its_keys_and_nulls(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    _write(tmp_path, MAINS_ROW)
    mgr = GoalManager(db, SESSION)
    assert mgr.status_line() == "⊙ Goal (active, 3/20 turns, 1 subgoal, contract, 1 gate): ship it"
    assert mgr.add_subgoal("changelog") == "changelog"
    saved = _row(tmp_path)
    assert list(saved) == list(MAINS_ROW)
    assert saved == {**MAINS_ROW, "subgoals": ["docs updated", "changelog"]}


def test_a_goal_cleared_while_the_judge_ran_stays_cleared_and_nothing_is_queued(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    GoalManager(db, SESSION).set("ship it")
    judged = GoalManager(db, SESSION)

    def judge(system: str, user: str) -> str:
        GoalManager(db, SESSION).clear()          # the user typed /goal clear meanwhile
        return '{"verdict": "continue", "reason": "more to do"}'

    decision = judged.after_turn("Did some work.", judge)
    assert (decision.should_continue, decision.prompt, decision.message) == (False, None, "")
    assert judged.superseded and _row(tmp_path)["status"] == "cleared"


def test_a_goal_replaced_while_the_judge_ran_keeps_the_new_goal(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    GoalManager(db, SESSION).set("old goal")
    judged = GoalManager(db, SESSION)

    def judge(system: str, user: str) -> str:
        GoalManager(db, SESSION).set("new goal")
        return '{"verdict": "done", "reason": "finished"}'

    assert judged.after_turn("All done.", judge).message == ""
    row = _row(tmp_path)
    assert (row["goal"], row["status"], row["turns_used"]) == ("new goal", "active", 0)
