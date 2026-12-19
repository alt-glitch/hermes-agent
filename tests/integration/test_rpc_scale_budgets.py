"""What a person's sidebar and chat actions cost through the real server (`python -m hermes.rpc --stdio`, what the
desktop and the terminal UI talk to) on a home of many sessions and long chats: the statements each call runs and
the most any one statement shape runs in it (a read per row shows here), counted by the scale benchmark's tracer
(`scripts/bench/scale/hook`: `sqlite3.connect` wrapped in the server's process only; the server's code runs as
shipped). The store's own budgets (`test_store_scale_budgets`) price the queries; these price the calls, so a
handler that reads once per row it answers, or a call that grows with the home, goes red here.

The home is `test_store_scale_budgets`'s (6,000 short conversations, three long chats, 40 compressed ones), with
five old conversations pinned through the wire as a person pins them. Counts, not times: the benchmark
(`scripts/bench/scale/check.py`) times the same calls on a 12,011-session home. Budgets are about twice what this
build runs, noted beside each.
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_store_scale_budgets import LONG, MESSAGES, build_home, full_scans

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "scripts" / "bench" / "scale" / "hook"
PINNED = ("s00010", "s00500", "s01000", "s02000", "long-a")
SIDEBAR = {"profile": "default"}
SEARCH = {"profile": "default", "text": "deploy", "sort": "discovery", "limit": 50,
          "filters": [{"kind": "archived", "value": False}]}


@dataclass(frozen=True)
class Calls:
    statements: int
    repeated: int                    # the most any one statement shape ran
    scans: tuple[str, ...]           # full scans of messages or a full-text table
    result: Any
    every_session: tuple[str, ...] = ()   # full scans of `sessions`
    rows: int = 0                    # rows the call's statements returned to the server
    writes: int = 0                  # statements that write (or take the file's write lock)


class Traced:
    """The server as its own process with every statement it runs traced to *trace*/<pid>.jsonl."""

    def __init__(self, home: Path, trace: Path) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(home), "TZ": "UTC", "HERMES_BUNDLED_SKILLS": str(home / "no-bundled-skills"),
                "HERMES_SQLTRACE": str(trace), "PYTHONPATH": str(HOOK)}
        self.trace = trace
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
        self.next = 0
        self.windows: list[tuple[str, float, float, Any]] = []

    def call(self, method: str, params: dict[str, Any]) -> Any:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.next += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.next, "method": method,
                                           "params": params}) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            assert line, f"the server closed during {method}"
            frame = json.loads(line)
            if frame.get("id") == self.next:
                assert "result" in frame, frame
                return frame["result"]

    def action(self, name: str, run: Callable[[], Any]) -> Any:
        start = time.monotonic()
        result = run()
        self.windows.append((name, start, time.monotonic(), result))
        return result

    def close(self) -> None:
        """Stop the server (its tracer writes its last statements at exit)."""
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


def _shape(sql: str) -> str:
    return re.sub(r"\(\s*\?(\s*,\s*\?)+\s*\)", "(?…)", " ".join(sql.split()))


def _writes(sql: str) -> bool:
    return sql.lstrip().upper().startswith(("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE", "INSERT", "UPDATE", "DELETE",
                                             "REPLACE", "CREATE", "DROP", "ALTER"))


def _scans(db: Path, events: list[dict[str, Any]], table: str = MESSAGES) -> tuple[str, ...]:
    found = []
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        for event in events:
            sql, args = event["sql"], event["args"]
            if not sql.lstrip().upper().startswith(("SELECT", "WITH")) or not isinstance(args, list | dict):
                continue
            # An argument the tracer cut short still binds: a plan does not read the values it is given.
            found += full_scans(conn, sql, args, table)
    return tuple(found)


@pytest.fixture(scope="module")
def calls(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[Calls]]:
    """Every action once (a click ten times, a page back twenty times), then the costs of each by name."""
    home = tmp_path_factory.mktemp("scale-rpc")
    build_home(home).close()
    trace = tmp_path_factory.mktemp("trace")
    server = Traced(home, trace)
    try:
        server.call("hello", {"protocol": 1, "client": "desktop"})
        for ident in PINNED:
            server.call("sessions.update", {"session": ident, "pinned": True})
        first = server.action("sidebar first page", lambda: server.call("sessions.list", SIDEBAR))
        page = first
        for _ in range(30):
            page = server.call("sessions.list", {**SIDEBAR, "before": page["next"]})
        server.action("a deep sidebar page", lambda: server.call("sessions.list", {**SIDEBAR, "before": page["next"]}))
        server.action("a search keystroke", lambda: server.call("sessions.query", SEARCH))
        server.action("message search", lambda: server.call("sessions.search", {"query": "deploy"}))
        server.action("open a long chat", lambda: (server.call("sessions.get", {"session": "long-c2"}),
                                                    server.call("sessions.messages", {"session": "long-c2",
                                                                                      "limit": 50}))[1])
        newest = server.windows[-1][3]
        older = newest
        for _ in range(20):  # 1,000 rows back: 250 into the first segment (750 rows each)
            older = server.action("a page back", lambda o=older: server.call(
                "sessions.messages", {"session": "long-c2", "before": o["messages"][0]["id"], "limit": 50}))
        for row in first["sessions"][5:15]:
            server.action("click a chat", lambda r=row: (server.call("sessions.get", {"session": r["id"]}),
                                                         server.call("sessions.messages", {"session": r["id"],
                                                                                           "limit": 50}))[1])
        # Another process in the middle of a write (a turn storing its rows, an import): reads answer from the
        # file as it was, never queue behind it (`main` 8bef4ccb93 moved its listing reads off the writer for this).
        with closing(sqlite3.connect(home / "state.db", timeout=1, isolation_level=None)) as holder:
            holder.execute("BEGIN IMMEDIATE")
            holder.execute("UPDATE sessions SET title = title WHERE id = 's00001'")
            try:
                server.action("while another writes", lambda: (
                    server.call("sessions.list", SIDEBAR), server.call("sessions.query", SEARCH),
                    server.call("sessions.get", {"session": "long-c2"}),
                    server.call("sessions.messages", {"session": "long-c2", "limit": 50}))[3])
            finally:
                holder.execute("ROLLBACK")
    finally:
        server.close()
    events = [json.loads(line) for f in trace.glob("*.jsonl") for line in f.read_text().splitlines() if line]
    assert any(e["db"] == "state.db" for e in events), "the tracer saw no statement: every budget would pass"
    costs: dict[str, list[Calls]] = {}
    for name, start, end, result in server.windows:
        mine = [e for e in events if start <= e["mono"] <= end and e["db"] == "state.db"]
        shapes = Counter(_shape(e["sql"]) for e in mine)
        costs.setdefault(name, []).append(Calls(len(mine), max(shapes.values(), default=0),
                                                _scans(home / "state.db", mine), result,
                                                _scans(home / "state.db", mine, "sessions"),
                                                sum(e["rows"] for e in mine),
                                                sum(1 for e in mine if _writes(e["sql"]))))
    return costs


def test_the_sidebars_first_page_costs_its_pins_and_its_page(calls: dict[str, list[Calls]]) -> None:
    [cost] = calls["sidebar first page"]
    sessions = cost.result["sessions"]
    assert {row["id"] for row in sessions[:len(PINNED)]} == set(PINNED) and len(sessions) == len(PINNED) + 50
    assert cost.scans == ()
    assert len(cost.every_session) <= 1, cost   # the pinned lookup (`pinned = 1`, no index yet: plans/users.md)
    assert cost.statements <= 24 and cost.repeated <= 4, cost   # this build 12, at most 2 of one shape


def test_a_deep_sidebar_page_costs_its_own_rows(calls: dict[str, list[Calls]]) -> None:
    [cost] = calls["a deep sidebar page"]
    assert len(cost.result["sessions"]) == 50
    assert cost.scans == () and cost.every_session == (), cost
    assert cost.statements <= 20 and cost.repeated <= 3, cost   # this build 9, none repeated twice


def test_a_search_keystroke_costs_its_page(calls: dict[str, list[Calls]]) -> None:
    [cost] = calls["a search keystroke"]
    assert len(cost.result["rows"]) == 50
    # A title is matched anywhere in it (`title LIKE '%deploy%'`, as `main` matches it): that reads every session's
    # title once a keystroke, and no index can answer it. Messages are read through the full-text index only.
    assert cost.scans == (), cost
    # One snippet per row shown (50) and a few statements per chunk of matches: this build 70, 50 of one shape.
    assert cost.statements <= 50 + 40 and cost.repeated <= 50, cost


def test_a_message_search_costs_its_page(calls: dict[str, list[Calls]]) -> None:
    [cost] = calls["message search"]
    assert len(cost.result["hits"]) == 20    # the verb's default page
    assert cost.scans == () and cost.every_session == (), cost
    # One snippet per hit (20): this build 26, 20 of one shape.
    assert cost.statements <= 20 + 20 and cost.repeated <= 20, cost


def test_a_long_chat_opens_and_pages_back_at_a_pages_cost(calls: dict[str, list[Calls]]) -> None:
    [opened] = calls["open a long chat"]
    assert len(opened.result["messages"]) == 50 and opened.result["more"]
    assert opened.scans == () and opened.every_session == (), opened
    assert opened.statements <= 18 and opened.repeated <= 4, opened   # this build 9, at most 3 of one shape
    # Rows the server read for it: the page and the lookups beside it (this build 110). An older page read by
    # skipping every newer row (`main` before a8215d9a75) reads 1,000 rows at this depth.
    assert opened.rows <= 250, opened
    pages = calls["a page back"]
    assert sum(len(p.result["messages"]) for p in pages) == 20 * 50 < LONG
    for cost in pages:
        assert cost.scans == () and cost.every_session == (), cost
        assert cost.statements <= 18 and cost.repeated <= 4, cost   # this build 9 a page, at most 2 of one shape
        assert cost.rows <= 250, cost                               # this build 60-111 a page


def test_clicking_around_costs_each_chat_its_newest_page(calls: dict[str, list[Calls]]) -> None:
    clicks = calls["click a chat"]
    assert len(clicks) == 10
    for cost in clicks:
        assert cost.scans == () and cost.every_session == (), cost
        assert cost.statements <= 20 and cost.repeated <= 4, cost   # this build 10, at most 3 of one shape
        assert cost.rows <= 250, cost                               # this build 18 (short chats)


def test_reads_never_write_so_never_wait_for_a_writer(calls: dict[str, list[Calls]]) -> None:
    """A sidebar page, a search, opening and paging a chat and clicking around take no write lock, and answer while
    another process holds it (a reader that wrote would wait out the busy timeout, then fail)."""
    for name, costs in calls.items():
        for cost in costs:
            assert cost.writes == 0, (name, cost)
    [held] = calls["while another writes"]
    assert held.result["messages"] and held.statements > 0, held
