"""`delegation.child_timeout_seconds` through a real `Session`: a child frozen outside any request or
tool is warned at 80% of its quiet window, then stopped, and its task answers with `main`'s timeout
entry (fields, key order, error text, the warning that never landed reported as a missed steer).

The child freezes the way a real one does: its reply arrives, and the write of that reply to
`state.db` waits on a lock another connection holds (a real file, real SQLite). The window runs on
a clock twenty times faster than the wall (`Delegations.clock`, the one collaborator a test swaps:
`main`'s 30 s floor would otherwise cost 30 s), so the whole run takes a few seconds. `main` cannot
be made to reach this by running it (its own frozen-child paths need minutes of real silence); the
entry is built from `agent/subagents/child_run.py:1104-1190` and `resumable.py:425-436`.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from tests.integration.test_agent_delegation import ONE_SHOT, delegate, provider, tool_results

from hermes.agent import Session

WARNING = ("[delegation budget warning] No progress signal for 24s of your 30s inactivity window. Finish the current "
           "step and return your summary now — the work is discarded if the window elapses.")
TIMED_OUT = ("Subagent timed out after 30.0s with 1 API call(s) completed — no progress in that window (no completed "
             "call, tool change, or activity-clock tick): a stalled provider request or an unresponsive network "
             "request.")


@dataclass
class Fast:
    """Twenty seconds of the window per second of the wall."""

    rate: float = 20.0
    base: float = field(default_factory=time.monotonic)

    def now(self) -> float:
        return self.base + (time.monotonic() - self.base) * self.rate

    def wait(self, event: threading.Event, seconds: float) -> bool:
        return event.wait(max(0.0, seconds) / self.rate)


def _hold_lock_once_asked(log: Path, db: Path, marker: str, seconds: float) -> threading.Thread:
    def hold() -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not (log.exists() and marker in log.read_text()):
            time.sleep(0.01)
        conn = sqlite3.connect(db, timeout=10, isolation_level=None)
        conn.execute("BEGIN IMMEDIATE")
        time.sleep(seconds)
        conn.execute("COMMIT")
        conn.close()

    thread = threading.Thread(target=hold, daemon=True)
    thread.start()
    return thread


def test_a_frozen_child_is_warned_then_answers_with_mains_timeout_entry(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "FROZEN-GOAL: run echo and report"}]), {"text": "Parent final."}],
              "FROZEN-GOAL": [{"delay": 1.0, "text": "Thinking about it.",
                               "tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}]}
    config = "delegation:\n  child_timeout_seconds: 30\n"
    with provider(tmp_path, queues, config) as (home, environ, work, log):
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session._delegations.clock = Fast()
            holder = _hold_lock_once_asked(log, home.path / "state.db", "FROZEN-GOAL", 4.5)
            result = session.run_turn("Delegate the task.")
            holder.join()
            (combined,) = tool_results(session)
    (entry,) = combined["results"]
    assert result.text == "Parent final."
    assert list(entry) == ["task_index", "status", "summary", "error", "exit_reason", "api_calls", "duration_seconds",
                           "timeout_seconds", "timed_out_after_seconds", "timeout_phase", "last_event_age",
                           "diagnostic_path", "missed_steer", "resume_mode", "subagent_id", "live_transcript"]
    assert entry["status"] == entry["exit_reason"] == "timeout" and entry["summary"] is None
    assert entry["api_calls"] == 1 and entry["timeout_seconds"] == 30.0
    assert entry["timeout_phase"] == "after_llm_calls" and entry["diagnostic_path"] is None
    assert entry["missed_steer"] == WARNING
    assert entry["error"] == f"{TIMED_OUT} [steer did not land before the subagent stopped: {WARNING}]"
    assert entry["resume_mode"] == "ON_FIX"
    assert entry["timed_out_after_seconds"] == entry["duration_seconds"] < 4.5
    assert entry["last_event_age"] >= 30.0
    assert json.dumps(combined["note"]).startswith('"Background delegation is not available')
