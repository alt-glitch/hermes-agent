"""A turn in a long chat costs the store what the same turn costs in a short one, through the real server
(`python -m hermes.rpc --stdio`, what the desktop and the terminal UI talk to) with `tests/e2e/fake_provider.py`
as the model and every statement the server runs counted by the scale benchmark's tracer
(`scripts/bench/scale/hook`, as in `test_rpc_scale_budgets`).

The operator's long sessions keep working: a person resumes a chat of thousands of rows and the agent runs a
loop of tool calls in it. The model is sent the whole history (it must be), but the store writes only the rows
the turn makes and reads per step what a short chat's step reads. `main` re-appended an entire resumed
transcript as new rows when a flush lost the identity boundary (#92231, 016ba66176: a session grew
998 -> 1,995 -> 3,990 -> 7,981 rows); a per-step read or write that grows with the history shows here as the
long turn costing more than the short one.

Measured on this build (12 tool steps a turn; schema checks run where the store opens are left out: they are the
same in both chats): every turn writes its 26 rows and runs 161-169 statements; the first turn in the 2,000-row chat
reads 2,050-2,056 rows (its history once, where it is resumed) against a short chat's 50-56; the next turns read
39-44. Red with the resumed rows stored again when the store is attached (main's #92231: 2,028 rows written) and with
each published row read back through its whole conversation (53,094 rows read in the long chat's second turn).
Windows are cut by the monotonic clock: the host's wall clock stepped back ~0.9 s during a run.
"""

import itertools
import json
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.store.records import MessageRecord
from hermes.store.sessions import insert_message, open_state

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "scripts" / "bench" / "scale" / "hook"
HISTORY = 2_000     # rows already in the long chat: short ones, so resuming it stays under the compaction trigger
STEPS = 12          # tool calls in the measured turn
TURN_ROWS = 2 * STEPS + 2   # the prompt, each call and its result, the answer
ORDER = ("short", "long", "short", "long")   # the measured turns, in the order sent
WARM = 4            # one-reply turns before the measured ones: three chats made, one warm-up turn
SLACK = 12          # statements the long turn may run beyond the short one (measured: within a handful)


def _steps(tag: str) -> list[dict[str, Any]]:
    calls = [{"tool_calls": [{"name": "terminal", "arguments": {"command": f"echo {tag}-{i}"}}]} for i in range(STEPS)]
    return [*calls, {"text": f"{tag} done."}]


class Server:
    """One `hermes.rpc --stdio` process on *home*, its statements traced to *trace*, its events collected."""

    def __init__(self, home: Path, trace: Path) -> None:
        user = home.parent / "user"
        user.mkdir(exist_ok=True)
        trace.mkdir(exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HOME": str(user), "HERMES_HOME": str(home), "TZ": "UTC", "NO_COLOR": "1",
                "HERMES_SQLTRACE": str(trace), "PYTHONPATH": str(HOOK)}
        self.trace = trace
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
        assert self.proc.stdout is not None
        stdout = self.proc.stdout
        self.lines: queue.Queue[bytes] = queue.Queue()
        threading.Thread(target=lambda: [self.lines.put(line) for line in iter(stdout.readline, b"")],
                         daemon=True).start()
        self.next = 0
        self.events: list[dict[str, Any]] = []
        self.call("hello", {"protocol": 1, "client": "desktop"})

    def _frame(self) -> dict[str, Any]:
        try:
            frame = json.loads(self.lines.get(timeout=120))
        except queue.Empty:
            raise AssertionError(f"nothing from the server for 120 s; last events {self.events[-5:]}") from None
        if frame.get("method") == "event":
            self.events.append(frame["params"]["event"])
        return frame

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self.proc.stdin is not None
        self.next += 1
        ident = self.next
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": ident, "method": method,
                                           "params": params}) + "\n").encode())
        self.proc.stdin.flush()
        while (frame := self._frame()).get("id") != ident:
            pass
        assert "result" in frame, frame
        return frame["result"]

    def turn(self, session: str, text: str, *, create: bool = False) -> float:
        """Send *text* to *session*, wait for its turn to finish answered and for the store to close its admission
        (the turn's last statement, which can come after `turn.finished`): when the turn began, as the trace
        clocks it."""
        began = time.monotonic()
        self.call("session.follow", {"session": session})
        seen = len(self.events)
        request = uuid.uuid4().hex
        sent = self.call("turn.send", {"session": session, "request": request, "text": text,
                                       **({"create": {}} if create else {})})
        assert sent.get("turn"), sent
        while not (done := [e for e in self.events[seen:] if e["kind"] == "turn.finished"
                            and e["turn"] == sent["turn"]]):
            self._frame()
        assert done[0]["outcome"] == "answered", done[0]
        until(lambda: _closed(self.statements(), request), timeout=60, why=f"the admission of {request} never closed")
        return began

    def statements(self) -> list[dict[str, Any]]:
        """Every statement traced so far on state.db (the tracer writes each line as the statement ends)."""
        return [event for f in self.trace.glob("*.jsonl") for line in f.read_text().splitlines()
                if line.endswith("}") for event in [json.loads(line)] if event["db"] == "state.db"]

    def close(self) -> list[dict[str, Any]]:
        """Stop the server; every statement it ran on state.db."""
        if self.proc.stdin is not None:
            self.proc.stdin.close()
        try:
            self.proc.wait(30)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait()
            if self.proc.stdout is not None:
                self.proc.stdout.close()
        return [event for event in self.statements() if not _schema(event["sql"])]


def _schema(sql: str) -> bool:
    """A check of the file's schema, run where the store is opened: the same in a long chat and a short one, and as
    often as a component opens the store (one more open lands in a turn or before it, by timing). Not counted."""
    text = sql.lstrip()
    return text.startswith("PRAGMA") or "sqlite_master" in text or "schema_version" in text


@dataclass(frozen=True)
class Turn:
    statements: int
    rows_written: int     # INSERT INTO messages
    repeated: int         # the most any one statement shape ran
    rows_read: int        # rows the statements returned (a SELECT's fetched rows, an executemany's count)
    sent: int             # messages in the model's last request: the history really went to the model


@dataclass(frozen=True)
class Turns:
    """Each turn's window runs from its follow to the next turn's: the turn, then whatever it left to do after its
    admission closed (none of it in this build)."""

    short: Turn           # a turn in a short chat, after another short one: the baseline
    long: Turn            # the first turn in the resumed long chat (its history read here)
    after_long: Turn      # a short chat's turn again, now carrying whatever the long turn left to do
    long_again: Turn      # a second turn in the long chat
    added: int            # rows the long chat gained over its two turns


def _closed(events: list[dict[str, Any]], request: str) -> bool:
    """Whether the store has closed the admission of the turn sent as *request*."""
    admitted = [e["args"][0] for e in events if e["sql"].lstrip().startswith("INSERT INTO session_admissions")
                and e["args"][1] == request]
    return any(e["sql"].lstrip().startswith("UPDATE session_admissions SET status = 'terminal'")
               and e["args"][-1] in admitted for e in events)


def _rows(home: Path, session: str) -> int:
    with sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True) as conn:
        return conn.execute("SELECT count(*) FROM messages WHERE session_id = ?", (session,)).fetchone()[0]


@pytest.fixture(scope="module")
def turns(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Turns]:
    """Two chats made through the server (so each keeps the tools it was started with), the long one given
    HISTORY rows as an earlier version stored them; then a STEPS-call turn in each, twice in the long one."""
    folder = tmp_path_factory.mktemp("turn-scale")
    home, log = folder / "home", folder / "requests.jsonl"
    home.mkdir()
    provider = fake_provider.serve([*[{"text": "Hello."}] * WARM, *(step for turn in ORDER for step in _steps(turn))],
                                   log)
    try:
        # The background review (main's memory/skill nudge after ten calls) would race the turns for the script.
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{provider.server_address[1]}/v1\n"
                                          "auxiliary:\n  background_review:\n    enabled: false\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        seed = Server(home, folder / "trace-seed")
        try:
            seed.turn("long", "Start.", create=True)
            seed.turn("short", "Start.", create=True)
            seed.turn("warm", "Start.", create=True)
        finally:
            seed.close()
        db = open_state(home)
        try:
            def history(conn: sqlite3.Connection) -> None:
                at = time.time() - HISTORY * 30.0
                for n in range(HISTORY):
                    role = "user" if n % 2 == 0 else "assistant"
                    insert_message(conn, "long", MessageRecord(role, f"{role} row {n} about the deploy", at + n * 30.0),
                                   None)
            db.write(history)
        finally:
            db.close()
        before = _rows(home, "long")
        server = Server(home, folder / "trace")
        began = []
        try:
            # Once in another chat first: what a server does once after its start (a store open from a background
            # owner) lands here, not in a measured turn.
            server.turn("warm", "Again.")
            began = [server.turn(session, "Run the steps.") for session in ORDER]
        finally:
            events = server.close()
        requests = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
        tool_requests = [body for body in requests if body.get("tools")]
        measured = []
        for n, (start, end) in enumerate(itertools.pairwise([*began, float("inf")]), start=1):
            mine = [e for e in events if start <= e["mono"] < end]
            shapes = Counter(" ".join(e["sql"].split()) for e in mine)
            written = sum(1 for e in mine if e["sql"].lstrip().startswith("INSERT INTO messages"))
            sent = len(tool_requests[WARM + n * (STEPS + 1) - 1]["messages"])
            measured.append(Turn(len(mine), written, max(shapes.values(), default=0), sum(e["rows"] for e in mine),
                                 sent))
        short, long, after_long, long_again = measured
        yield Turns(short, long, after_long, long_again, _rows(home, "long") - before)
    finally:
        provider.shutdown()
        provider.server_close()


def test_the_long_chat_was_resumed_whole(turns: Turns) -> None:
    assert turns.long.sent > HISTORY > turns.after_long.sent > turns.short.sent, turns
    assert turns.long_again.sent == turns.long.sent + TURN_ROWS, turns


def test_a_turn_in_a_long_chat_writes_only_its_own_rows(turns: Turns) -> None:
    for turn in (turns.short, turns.long, turns.after_long, turns.long_again):
        assert turn.rows_written == TURN_ROWS, turns
    assert turns.added == 2 * TURN_ROWS, turns   # main #92231: no re-appended history


def test_a_tool_loop_in_a_long_chat_costs_each_step_what_it_costs_in_a_short_one(turns: Turns) -> None:
    short = turns.short
    for turn in (turns.long, turns.after_long, turns.long_again):
        assert turn.statements <= short.statements + SLACK, turns
        assert turn.repeated <= short.repeated + 2, turns
    # The history is read once, where the chat is resumed: never once per step, nor again for its next turn.
    assert turns.long.rows_read <= short.rows_read + HISTORY + 2 * TURN_ROWS + SLACK, turns
    for turn in (turns.after_long, turns.long_again):
        assert turn.rows_read <= short.rows_read + SLACK, turns
