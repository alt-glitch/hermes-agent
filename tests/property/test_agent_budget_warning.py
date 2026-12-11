"""AC13 (an iteration budget charged or reported by the wrong event), for the opt-in budget warning.

`agent.budget_warning_ratio` puts one notice, once per turn, on the first tool result that comes back
once `used >= min(ratio * cap, cap - 1)` model calls; never after an interrupt; and it is part of the
row when that row is stored, so what the model is sent and what the conversation keeps are the same
bytes (the notice is never written into a row already stored).

Drives a real `Session` (real home, `state.db`, `read_file`, the scripted provider) through generated
turns: a cap of 2 to 8 model calls, a ratio, rounds of one to three parallel reads, and sometimes an
interrupt sent when a round's first tool starts.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import Event, Session, SessionOptions, ToolStarted
from hermes.core.home import Home

NOTICE = '<hermes-notice kind="budget" intent="inform">\nYou have used '


def converse(tmp: Path, cap: int, ratio: float, widths: list[int], interrupt_at: int | None) -> tuple[
        list[dict], list[str]]:
    """The last chat request's tool rows and the stored tool rows, in order."""
    home, work, log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
    for path in (home, work):
        path.mkdir(parents=True, exist_ok=True)
    steps = [{"tool_calls": [{"name": "read_file", "arguments": {"path": f"r{n}_{k}.txt"}} for k in range(width)]}
             for n, width in enumerate(widths)] + [{"text": "done"}]
    for n, width in enumerate(widths):
        for k in range(width):
            (work / f"r{n}_{k}.txt").write_text(f"round {n} file {k}\n")
    server = fake_provider.serve(steps, log, "Fake title")
    rounds: list[str] = []

    def on_event(session: Session, event: Event) -> None:
        if isinstance(event, ToolStarted) and (batch := event.call.id.rsplit("_", 1)[0]) not in rounds:
            rounds.append(batch)
            if interrupt_at is not None and len(rounds) - 1 == interrupt_at:
                session.interrupt()

    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"agent:\n  max_turns: {cap}\n  budget_warning_ratio: {ratio}\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home), "TZ": "UTC"}
        with Session.open(Home.at(home), environ=environ, cwd=work, options=SessionOptions(source="cli")) as s:
            s.run_turn("read the files", lambda e: on_event(s, e))
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().split("\n") if line]
    sent = [row for row in (bodies[-1]["messages"] if bodies else []) if row["role"] == "tool"]
    with sqlite3.connect(home / "state.db") as db:
        stored = [row[0] for row in db.execute("SELECT content FROM messages WHERE role = 'tool' ORDER BY id")]
    return sent, stored


# Found against a warning that rides the round's last result instead of its first: `main` appends it to
# the newest row at the moment the first result of the crossing round lands.
FIRST = (4, 0.6, [1, 1, 3, 1], None)
# Found against a warning that ignores an interrupt: the interrupted round's results carried it.
STOPPED = (4, 0.3, [1, 2, 1], 1)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(cap=st.integers(2, 8), ratio=st.floats(0.05, 0.95), widths=st.lists(st.integers(1, 3), max_size=9),
       interrupt_at=st.one_of(st.none(), st.integers(0, 8)))
@example(*FIRST)
@example(*STOPPED)
def test_the_budget_warning_lands_once_where_it_crosses(tmp_path_factory, cap: int, ratio: float, widths: list[int],
                                                        interrupt_at: int | None) -> None:
    sent, stored = converse(Path(tmp_path_factory.mktemp("budget")), cap, ratio, widths, interrupt_at)
    rounds = widths[:cap]  # a round per model call, up to the cap
    stopped = interrupt_at if interrupt_at is not None and interrupt_at < len(rounds) else len(rounds)
    crossing = max(1, math.ceil(min(ratio * cap, cap - 1)))  # the model call whose results cross it
    expected = sum(rounds[:crossing - 1]) if crossing <= stopped else None
    marked = [i for i, text in enumerate(stored) if NOTICE in text]
    assert marked == ([] if expected is None else [expected]), (marked, expected, rounds)
    if not interrupt_at:
        assert [row["content"] for row in sent] == stored[:len(sent)], "a row was sent other than it is stored"
