"""A standing goal through the real server: `python -m hermes.rpc --stdio` as the terminal UI's peer,
`tests/e2e/fake_provider.py` as both the model and the goal judge (`auxiliary.goal_judge` falls back
to the main route; the judge's request carries no tools, so it gets the provider's side text).

`/goal <text>` sets the goal and sends it as the first turn; after each answered turn the judge's
verdict decides: `continue` queues `main`'s continuation prompt as the next turn, the budget
(`goals.max_turns`) pauses the loop, `done` ends it, `blocked` pauses it with the judge's reason.
The state is `main`'s `state_meta` row, so `main` would find the same goal.
"""

import json
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer, environ

GOAL = "write a haiku about the sea"


@pytest.fixture
def peer(tmp_path: Path) -> Iterator[Callable[[str, int], tuple[Peer, Path]]]:
    servers, procs = [], []

    def start(verdict: str, budget: int) -> tuple[Peer, Path]:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        server = fake_provider.serve([{"text": "First try."}, {"text": "Second try."}, {"text": "Third try."}], log,
                                     aux_text=verdict)
        servers.append(server)
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"goals:\n  max_turns: {budget}\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environ(home), cwd=home)
        procs.append(proc)
        assert proc.stdin is not None and proc.stdout is not None
        stdin, stdout = proc.stdin, proc.stdout

        def send(text: str) -> None:
            stdin.write(text.encode() + b"\n")
            stdin.flush()

        client = Peer(send, lambda timeout: stdout.readline().decode())
        client.call("hello", {"protocol": 1, "client": "tui"})
        client.call("session.follow", {"session": "goal"})
        client.call("turn.send", {"session": "goal", "request": "g-0", "text": "hello", "create": {"source": "tui"}})
        client.until("turn.finished", since=0)
        return client, home

    yield start
    for proc in procs:
        if proc.stdin:
            proc.stdin.close()
        proc.wait(timeout=20)
    for server in servers:
        server.shutdown()
        server.server_close()


def _notices(client: Peer, since: int) -> list[str]:
    return [e["event"]["text"] for e in client.events[since:] if e["event"]["kind"] == "notice"]


def _users(client: Peer) -> list[str]:
    rows = client.call("sessions.messages", {"session": "goal"})["messages"]
    return [m["parts"][0]["text"] for m in rows if m["role"] == "user"]


def _stored(home: Path) -> dict[str, Any]:
    with sqlite3.connect(home / "state.db") as conn:
        (key, value), = conn.execute("SELECT key, value FROM state_meta WHERE key LIKE 'goal:%'").fetchall()
    assert key.startswith("goal:")
    return json.loads(value)


def test_a_goal_runs_its_kickoff_then_continues_until_the_budget_pauses_it(peer: Any) -> None:
    client, home = peer('{"verdict": "continue", "reason": "the haiku is not written yet"}', 2)
    mark = len(client.events)
    set_reply = client.call("commands.run", {"session": "goal", "request": "g-1", "line": f"/goal {GOAL}"})
    assert set_reply["output"].startswith(f"⊙ Goal set (2-turn budget): {GOAL}\nAfter each turn, a judge model")
    client.until("turn.finished", since=mark)                       # the kickoff
    mark = len(client.events)
    client.until("turn.finished", since=mark)                       # one continuation
    client.pump(lambda: len(_notices(client, 0)) >= 2, 30)
    assert _notices(client, 0) == [
        "↻ Continuing toward goal (1/2): the haiku is not written yet",
        "⏸ Goal paused — 2/2 turns used. Use /goal resume to keep going, or /goal clear to stop."]
    users = _users(client)
    assert users[1] == GOAL
    assert users[2] == ("[Continuing toward your standing goal]\nGoal: " + GOAL + "\n\nContinue working toward "
                        "this goal. Take the next concrete step. If you believe the goal is complete, state so "
                        "explicitly and stop. If you are blocked and need input from the user, say so clearly "
                        "and stop.")
    assert len(users) == 3                                          # paused: nothing more was queued
    stored = _stored(home)
    assert (stored["goal"], stored["status"], stored["turns_used"], stored["max_turns"]) == (GOAL, "paused", 2, 2)
    assert stored["paused_reason"] == "turn budget exhausted (2/2)"
    status = client.call("commands.run", {"session": "goal", "request": "g-2", "line": "/goal status"})
    assert status["output"] == f"⏸ Goal (paused, 2/2 turns — turn budget exhausted (2/2)): {GOAL}"


def test_a_done_verdict_ends_the_goal_and_a_blocked_one_pauses_it(peer: Any) -> None:
    client, home = peer('{"verdict": "done", "reason": "the haiku is written"}', 5)
    mark = len(client.events)
    client.call("commands.run", {"session": "goal", "request": "g-1", "line": f"/goal {GOAL}"})
    client.until("turn.finished", since=mark)
    client.pump(lambda: bool(_notices(client, mark)), 30)
    assert _notices(client, mark) == ["✓ Goal achieved: the haiku is written"]
    assert _stored(home)["status"] == "done"
    assert len(_users(client)) == 2


def test_goal_verbs_answer_in_mains_words(peer: Any) -> None:
    client, home = peer('{"verdict": "blocked", "reason": "no pen"}', 5)

    def run(line: str) -> dict[str, Any]:
        run.count += 1
        return client.call("commands.run", {"session": "goal", "request": f"v-{run.count}", "line": line})
    run.count = 0

    assert run("/goal")["output"] == "No active goal. Set one with /goal <text>."
    assert run("/goal add tests pass")["output"] == "No active goal. Set one with /goal <text>."
    mark = len(client.events)
    reply = run(f"/goal {GOAL}\nverify: count the syllables")
    assert "Completion contract:\n- Verification: count the syllables" in reply["output"]
    client.until("turn.finished", since=mark)
    client.pump(lambda: bool(_notices(client, mark)), 30)
    assert _notices(client, mark) == ["🚫 Goal judged unachievable — paused: no pen Re-scope with /goal set, or "
                                      "override with /goal resume."]
    assert run("/goal add five seven five")["output"] == "✓ Added subgoal 1: five seven five"
    assert run("/goal subgoals")["output"] == (f"⏸ Goal (paused, 1/5 turns, 1 subgoal, contract — judged "
                                               f"unachievable: no pen): {GOAL}\n- 1. five seven five")
    assert run("/goal remove 2")["output"] == "/goal remove: index out of range (1..1)"
    assert run("/goal remove all")["output"] == "✓ Cleared 1 subgoal."
    assert run("/goal pause now")["output"].endswith(
        "(ignored 'now': a control command never sets goal text — use /goal -- <text> when the goal really "
        "starts with a control word.)")
    assert run("/goal gate add pytest")["output"] == "/goal gate is not in this build of Hermes yet."
    assert run("/goal clear")["output"] == "✓ Goal cleared."
    assert run("/goal clear")["output"] == "No active goal."
    assert _stored(home)["status"] == "cleared"
