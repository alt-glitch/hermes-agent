"""`hermes insights` as a process over a real `state.db` (the same home is run through `main` by
`tests/differential/test_services_insights_vs_main.py`).

The home: sessions on four platforms (one created by the terminal UI as `local`), models with a
bundled price (one usage row priced when written, one side-task row estimated now), a subscription
route (included), a custom endpoint and a provider nobody prices (unknown), tool calls recorded both
ways, skill loads and edits, and one session whose end time is a corrupt TEXT cell. Dates are fixed
in 2026 and the window is wide, so the page is the same on every run.
"""

import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.slash import Surface, dispatch
from hermes.store.sessions import open_state

NEW = Path(sys.executable).parent / "hermes"
DAY = 86400.0
T0 = 1_792_886_400.0  # 2026-10-25 00:00 UTC, a Sunday
WIDE = ["--days", "36500"]


def call(name: str, arguments: object, n: int) -> dict[str, object]:
    return {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def build(home: Path, *, malformed_call: bool = True) -> None:
    """The synthetic history described in the module docstring. With *malformed_call* one assistant
    row also holds a call whose `function` is not an object: skipped here, while `main` fails the
    whole report on it ("'str' object has no attribute 'get'"), so the differential leaves it out."""
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    sessions = [
        # id, source, created_source, model, started, ended, messages, tool calls, in, out, cache read,
        # billing provider, base url, estimated cost, status
        ("20261025_090000_aaaaaa", "cli", None, "anthropic/claude-opus-4-6", T0 + 9 * 3600, T0 + 11 * 3600, 12, 4,
         1_000_000, 100_000, 50_000, "anthropic", None, 7.525, "estimated"),
        ("20261026_140000_bbbbbb", "telegram", None, "gpt-5.6-luna", T0 + DAY + 14 * 3600, T0 + DAY + 15 * 3600, 6, 3,
         2_000, 300, 0, "openai-codex", None, 0.0, "included"),
        ("20261027_230000_cccccc", "discord", None, "qwen3-coder", T0 + 2 * DAY + 23 * 3600, None, 3, 0,
         500, 50, 0, "custom", "http://127.0.0.1:8080/v1", 0.0, "unknown"),
        ("20261029_100000_dddddd", "local", "cli", "deepseek-chat", T0 + 4 * DAY + 10 * 3600, "garbage", 4, 1,
         10_000, 1_000, 0, "deepseek", None, 0.0021, "estimated"),
        ("20261030_100000_eeeeee", "tui", None, "mystery-model", T0 + 5 * DAY + 10 * 3600,
         T0 + 5 * DAY + 10 * 3600 + 42, 2, 0, 100, 10, 0, "somewhere", None, 0.0, None),
    ]
    for (sid, source, created, model, start, end, msgs, tools, inp, out, read, provider, url, cost,
         status) in sessions:
        conn.execute(
            "INSERT INTO sessions (id, source, created_source, model, started_at, ended_at, message_count,"
            " tool_call_count, input_tokens, output_tokens, cache_read_tokens, billing_provider, billing_base_url,"
            " estimated_cost_usd, cost_status, api_call_count) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1)",
            (sid, source, created, model, start, end, msgs, tools, inp, out, read, provider, url, cost, status))
    usage = [
        # Priced when written: the session's own model.
        ("20261025_090000_aaaaaa", "anthropic/claude-opus-4-6", "anthropic", "", 1_000_000, 100_000, 50_000,
         7.525, "estimated", "official_docs_snapshot", ""),
        # A side task (title) on another model, never priced: estimated from the bundled table now.
        ("20261025_090000_aaaaaa", "claude-haiku-4-5", "anthropic", "", 100_000, 10_000, 0, 0.0, None, None, "title"),
    ]
    for sid, model, provider, url, inp, out, read, cost, status, source, task in usage:
        conn.execute(
            "INSERT INTO session_model_usage (session_id, model, billing_provider, billing_base_url, task,"
            " api_call_count, input_tokens, output_tokens, cache_read_tokens, estimated_cost_usd, cost_status,"
            " cost_source) VALUES (?,?,?,?,?,1,?,?,?,?,?,?)", (sid, model, provider, url, task, inp, out, read, cost,
                                                              status, source))
    messages = [
        ("20261025_090000_aaaaaa", "user", None, None, T0 + 9 * 3600 + 1),
        ("20261025_090000_aaaaaa", "assistant", [call("terminal", {"command": "ls"}, 1), call("terminal", {}, 2),
                                                  call("read_file", {"path": "a"}, 3),
                                                  call("skill_view", {"name": "pdf"}, 4)], None, T0 + 9 * 3600 + 2),
        ("20261025_090000_aaaaaa", "tool", None, "terminal", T0 + 9 * 3600 + 3),
        ("20261025_090000_aaaaaa", "assistant", [call("skill_manage", {"name": "pdf", "action": "patch"}, 5)], None,
         T0 + 10 * 3600),
        ("20261026_140000_bbbbbb", "user", None, None, T0 + DAY + 14 * 3600 + 1),
        ("20261026_140000_bbbbbb", "tool", None, "web_search", T0 + DAY + 14 * 3600 + 2),
        ("20261026_140000_bbbbbb", "tool", None, "web_search", T0 + DAY + 14 * 3600 + 3),
        ("20261026_140000_bbbbbb", "tool", None, "web_search", T0 + DAY + 14 * 3600 + 4),
        ("20261029_100000_dddddd", "user", None, None, T0 + 4 * DAY + 10 * 3600 + 1),
        ("20261029_100000_dddddd", "assistant", [call("skill_view", {"name": "notes"}, 6),
                                                  *([{"function": "not a dict"}] if malformed_call else [])],
         None, T0 + 4 * DAY + 10 * 3600 + 2),
    ]
    for sid, role, calls, tool, at in messages:
        conn.execute("INSERT INTO messages (session_id, role, content, tool_calls, tool_name, timestamp)"
                     " VALUES (?,?,?,?,?,?)", (sid, role, "x", json.dumps(calls) if calls else None, tool, at))
    conn.close()


def run(home: Path, *argv: str) -> tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), HOME=str(home.parent), NO_COLOR="1", TZ="UTC")
    done = subprocess.run([str(NEW), "insights", *argv], env=env, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=60, cwd=home.parent)
    return done.returncode, done.stdout, done.stderr


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "h"
    build(home)
    return home


PAGE = """
  ╔══════════════════════════════════════════════════════════╗
  ║                    📊 Hermes Insights                    ║
  ║                     Last 36500 days                      ║
  ╚══════════════════════════════════════════════════════════╝

  Period: Oct 25, 2026 — Oct 30, 2026

  📋 Overview
  ────────────────────────────────────────────────────────
  Sessions:          5             Messages:        27
  Tool calls:        8             User messages:   3
  Input tokens:      1,112,600     Output tokens:   111,360
  Total tokens:      1,273,960
  Active time:       ~3h           Avg session:     ~1h
  Avg msgs/session:  5.4

  💰 Cost
  ────────────────────────────────────────────────────────
  Estimated:          ~$7.68
  Included:           1 session(s) (subscription — no provider invoice)
  Unknown:            2 session(s) (no pricing data)

  🤖 Models Used
  ────────────────────────────────────────────────────────
  Model                          Sessions       Tokens
  claude-opus-4-6                       1    1,150,000
  claude-haiku-4-5                      1      110,000
  deepseek-chat                         1       11,000
  gpt-5.6-luna                          1        2,300
  qwen3-coder                           1          550
  mystery-model                         1          110

  📱 Platforms
  ────────────────────────────────────────────────────────
  Platform       Sessions   Messages         Tokens
  tui                   1          2            110
  local                 1          4         11,000
  discord               1          3            550
  telegram              1          6          2,300
  cli                   1         12      1,150,000

  🔧 Top Tools
  ────────────────────────────────────────────────────────
  Tool                            Calls        %
  web_search                          3    33.3%
  skill_view                          2    22.2%
  terminal                            2    22.2%
  read_file                           1    11.1%
  skill_manage                        1    11.1%

  🧠 Top Skills
  ────────────────────────────────────────────────────────
  Skill                          Loads   Edits   Last used
  pdf                                1       1      Oct 25
  notes                              1       0      Oct 29
  Distinct skills: 2  Loads: 2  Edits: 1

  📅 Activity Patterns
  ────────────────────────────────────────────────────────
  Mon  ███████████████ 1
  Tue  ███████████████ 1
  Wed                  0
  Thu  ███████████████ 1
  Fri  ███████████████ 1
  Sat                  0
  Sun  ███████████████ 1

  Peak hours: 10AM (2), 9AM (1), 2PM (1), 11PM (1)
  Active days: 5
  Best streak: 3 consecutive days

  🏆 Notable Sessions
  ────────────────────────────────────────────────────────
  Longest session      2h                 (Oct 25, 20261025_090000_)
  Most messages        12 msgs            (Oct 25, 20261025_090000_)
  Most tokens          1,100,000 tokens   (Oct 25, 20261025_090000_)
  Most tool calls      4 calls            (Oct 25, 20261025_090000_)

"""


def test_the_page_over_the_whole_history(home: Path) -> None:
    """Every section; the corrupt end time leaves its session out of the times and nothing else."""
    assert run(home, *WIDE) == (0, PAGE, "")


def test_a_source_filter_takes_the_local_sessions_that_surface_created(home: Path) -> None:
    code, out, _ = run(home, *WIDE, "--source", "cli")
    assert code == 0
    assert "  ║                  Last 36500 days (cli)                   ║" in out
    assert "  Sessions:          2             Messages:        16" in out
    assert "  cli                   1         12      1,150,000" in out
    assert "  local                 1          4         11,000" in out


def test_an_empty_window_and_an_empty_history(home: Path, tmp_path: Path) -> None:
    assert run(home) == (0, "  No sessions found in the last 30 days.\n", "")
    assert run(home, *WIDE, "--source", "slack") == (
        0, "  No sessions found in the last 36500 days (source: slack).\n", "")
    empty = tmp_path / "empty"
    open_state(empty).close()
    assert run(empty, "--days", "7") == (0, "  No sessions found in the last 7 days.\n", "")


def test_no_state_db_yet(tmp_path: Path) -> None:
    home = tmp_path / "fresh"
    home.mkdir()
    assert run(home) == (0, "  No session data yet.\n", "")
    assert not (home / "state.db").exists()


def test_a_sub_cent_total_keeps_four_places(tmp_path: Path) -> None:
    """#79220: a cheap model's cost is not shown as $0.00."""
    home = tmp_path / "h"
    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("INSERT INTO sessions (id, source, model, started_at, input_tokens, output_tokens, billing_provider)"
                 " VALUES ('s', 'cli', 'deepseek-chat', ?, 1000, 100, 'deepseek')", (T0,))
    conn.execute("INSERT INTO session_model_usage (session_id, model, billing_provider, input_tokens, output_tokens)"
                 " VALUES ('s', 'deepseek-chat', 'deepseek', 1000, 100)")
    conn.close()
    _, out, _ = run(home, *WIDE)
    assert "  Estimated:          ~$0.0002\n" in out


class _Host:
    """The terminal's side of `/insights`: a home and the English strings."""

    surface = Surface.CLI
    busy = False
    session_id = None

    def __init__(self, home: Path) -> None:
        self.home = Home.at(home)
        self.config: Mapping[str, Any] = {}
        self.environ: Mapping[str, str] = {"HOME": str(home.parent)}
        self.strings = Strings("en")
        self.cwd = home

    def messages(self) -> tuple[Mapping[str, Any], ...]:
        return ()

    def setting(self, name: str) -> Any:
        return None

    def set_setting(self, name: str, value: Any) -> None:
        return None


def test_the_terminal_slash_command_shows_the_same_page(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`/insights 36500` and `/insights --days 36500` print what `hermes insights --days 36500` prints;
    a bad `--days` is one line."""
    from hermes.cli.slash import HANDLERS

    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    host = _Host(home)
    for line in ("/insights 36500", "/insights --days 36500"):
        assert dispatch(line, host, HANDLERS).plain() + "\n" == PAGE
    assert dispatch("/insights --days soon", host, HANDLERS).plain() == "  Invalid --days value: soon"


def test_reading_a_snapshot_without_the_assistant_index_has_the_same_report(home: Path) -> None:
    from hermes.services.insights import history, report, terminal
    from hermes.services.insights.pricing import PriceBook

    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    windows = [history.Window(0, source) for source in (None, "cli")]

    def pages() -> list[str]:
        return [terminal(report.build(history.read(conn, window), 36500, window.source, PriceBook(home)))
                for window in windows]

    try:
        before = pages()
        conn.execute("DROP INDEX idx_messages_assistant_calls_by_session")
        conn.execute("PRAGMA query_only=1")
        assert pages() == before
    finally:
        conn.close()


def test_clock_drift_cannot_create_a_negative_longest_session(home: Path) -> None:
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    try:
        conn.execute("UPDATE sessions SET ended_at=started_at-60")
    finally:
        conn.close()
    code, out, _ = run(home, *WIDE)
    assert code == 0 and "Sessions:          5" in out
    assert "Active time:" not in out and "Longest session" not in out


def test_skill_totals_follow_the_call_even_with_escaped_json(home: Path) -> None:
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    try:
        conn.execute("UPDATE messages SET tool_calls=replace(tool_calls, 'skill_view', ?)", (r"skill_\u0076iew",))
    finally:
        conn.close()
    assert run(home, *WIDE) == (0, PAGE, "")
