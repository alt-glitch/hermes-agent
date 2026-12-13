"""A standing goal's row in a real state.db (`hermes.slash.goals`): what `main`'s `GoalState` wrote
loads and saves back with the same keys, and a goal replaced or cleared while the judge ran is never
overwritten by the judge's verdict (`main`'s `unless_replaced`)."""

import json
import sqlite3
from pathlib import Path

from hermes.core.ids import stored_session_id
from hermes.slash.goals import GoalManager, kick_prompt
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


def test_a_judge_that_keeps_failing_pauses_the_goal_after_five_turns(tmp_path: Path) -> None:
    """main 48fc1d780b: transport failures fail open (continue) but five in a row pause the loop and name
    the setting to fix; a good reply in between resets the count."""
    db = open_state(tmp_path)
    GoalManager(db, SESSION).set("ship it")

    def broken(system: str, user: str) -> str:
        raise ConnectionRefusedError("the judge's endpoint refused the connection")

    def fine(system: str, user: str) -> str:
        return '{"verdict": "continue", "reason": "more"}'

    messages = []
    for judge in (broken, broken, fine, broken, broken, broken, broken, broken):
        messages.append(GoalManager(db, SESSION).after_turn("Did a step.", judge).message)
    assert messages[:7] == [
        "↻ Continuing toward goal (1/20): judge error: ConnectionRefusedError",
        "↻ Continuing toward goal (2/20): judge error: ConnectionRefusedError",
        "↻ Continuing toward goal (3/20): more",
        *(f"↻ Continuing toward goal ({n}/20): judge error: ConnectionRefusedError" for n in range(4, 8))]
    assert messages[7].startswith("⏸ Goal paused — judge API returned errors (5 turns). Check the goal_judge "
                                  "provider/key in ~/.hermes/config.yaml:\n  auxiliary:\n    goal_judge:\n")
    assert _row(tmp_path)["status"] == "paused"


def test_the_kickoff_points_back_only_at_a_near_whole_re_paste(tmp_path: Path) -> None:
    """main d3fdcef132: a long goal the user had just pasted as their message gets main's pointer instead of
    a second copy; a short goal, or one that is a small part of the message, is sent as itself."""
    long_goal = "Refactor the billing module so every invoice path goes through one ledger writer. " * 6
    pointer = kick_prompt(long_goal, long_goal + " thanks")
    assert pointer.startswith("[Goal set] Continue with the goal you were just given")
    assert kick_prompt(long_goal, long_goal + " " + "unrelated words " * 60) == long_goal
    assert kick_prompt("write tests", "write tests") == "write tests"
    assert kick_prompt(long_goal, "something else") == long_goal


def _conversation(home: Path, session: str, source: str) -> None:
    from hermes.store.records import MessageRecord, SessionRecord
    from hermes.store.sessions import SessionStore

    store = SessionStore(open_state(home))
    store.create(SessionRecord(id=session, source=source, model="fake-model", started_at=1.0, cwd=None,
                               profile_name="default", user_id=None, system_prompt="", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://127.0.0.1:9/v1"),
                 MessageRecord(role="user", content="hello", timestamp=1.0))
    store.append(session, MessageRecord(role="assistant", content="Did a step.", timestamp=2.0))
    store.db.close()


def test_the_loop_leaves_a_chat_conversation_alone_and_judges_a_terminal_one(tmp_path: Path) -> None:
    """The after-turn hook (`rpc.live.goal_loop`) on a running server: a conversation a chat owns is not
    judged (its replies would go nowhere: the gateway does not deliver server-queued turns yet); one the
    terminal UI owns is (here the judge is unreachable, which fails open: one turn counted, a continuation
    queued)."""
    from hermes.core.home import Home
    from hermes.rpc import assembly
    from hermes.rpc.types import SessionId

    (tmp_path / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          "  base_url: http://127.0.0.1:9/v1\n")
    _conversation(tmp_path, "chat", "telegram")
    _conversation(tmp_path, "term", "tui")
    for session in ("chat", "term"):
        GoalManager(open_state(tmp_path), stored_session_id(session)).set("ship it")
    app = assembly.start(Home.at(tmp_path))
    try:
        hook = app.services.live.after_answered
        assert hook is not None
        hook(SessionId("chat"), 10.0 ** 10)
        hook(SessionId("term"), 10.0 ** 10)
        app.services.live.join(timeout=60)
    finally:
        app.close()
    chat = json.loads(_meta(tmp_path, "chat"))
    term = json.loads(_meta(tmp_path, "term"))
    assert (chat["status"], chat["turns_used"], chat["last_verdict"]) == ("active", 0, None)
    assert (term["turns_used"], term["last_verdict"]) == (1, "continue")


def _meta(home: Path, session: str) -> str:
    with sqlite3.connect(home / "state.db") as conn:
        (value,), = conn.execute("SELECT value FROM state_meta WHERE key = ?", (f"goal:{session}",)).fetchall()
    return value
