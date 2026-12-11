"""The synthetic benchmark home (`scripts/metrics/terminal_synth.py`) as a terminal UI would meet it:
written by the real store, opened again by it, and read through the real server over stdio
(`sessions.list` to the last page, `sessions.messages` through the whole long session), and the same
for the same seed."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from hermes.store import SessionStore, open_state

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "metrics" / "terminal_synth.py"


def synth(home: Path, seed: int) -> dict[str, Any]:
    done = subprocess.run([sys.executable, str(SCRIPT), str(home), "--seed", str(seed)], capture_output=True,
                          text=True, check=True, timeout=300)
    return json.loads(done.stdout)


def digest(home: Path) -> str:
    """Every session and message as written, without the file's own instance rows."""
    db = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    try:
        h = hashlib.sha256()
        for row in db.execute("SELECT id, source, title, parent_session_id, started_at, pinned FROM sessions"
                              " ORDER BY id"):
            h.update(repr(row).encode())
        for row in db.execute("SELECT session_id, role, content, tool_calls, tool_call_id, tool_name, reasoning,"
                              " message_uid, timestamp FROM messages ORDER BY id"):
            h.update(repr(row).encode())
        return h.hexdigest()
    finally:
        db.close()


class Server:
    def __init__(self, home: Path) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC")
        self.proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
        self.next_id = 0

    def call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.next_id += 1
        self.proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.next_id, "method": method,
                                           "params": params}) + "\n").encode())
        self.proc.stdin.flush()
        while True:
            message = json.loads(self.proc.stdout.readline())
            if message.get("id") == self.next_id:
                assert "result" in message, message
                return message["result"]

    def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        assert self.proc.wait(timeout=20) == 0


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    home = tmp_path_factory.mktemp("synth") / "home"
    return home, synth(home, seed=7)


def test_the_store_opens_it_with_the_real_shapes(written: tuple[Path, dict[str, Any]]) -> None:
    home, named = written
    db = open_state(home)
    try:
        store = SessionStore(db)
        longest = store.messages(named["largest"])
        median = store.messages(named["median"])
    finally:
        db.close()
    roles = [m.role for m in longest]
    assert 3_000 <= len(longest) <= 4_200 and 60 <= len(median) <= 160
    assert 120 <= roles.count("user") <= 160 and roles.count("tool") > roles.count("assistant") > 900
    sizes = {role: max(len(m.content or "") for m in longest if m.role == role) for role in ("user", "tool")}
    assert sizes["user"] >= 63_000 and sizes["tool"] >= 86_000
    text = "".join(m.content or "" for m in longest)
    for planted in ("```", "|---|", "终端", "‍", "́", "\x1b]8;;", "\x1b[2J", "\x07", "x" * 2_000):
        assert planted in text, repr(planted)
    assert sum(1 for m in longest if m.reasoning) > 700
    assert sum(1 for m in longest if m.role == "assistant" and m.tool_calls and not m.content) > 800


def test_the_server_lists_every_session_and_pages_the_long_one(written: tuple[Path, dict[str, Any]]) -> None:
    home, named = written
    server = Server(home)
    try:
        server.call("hello", {"protocol": 1, "client": "test"})
        listed: list[dict[str, Any]] = []
        cursor = None
        while True:
            page = server.call("sessions.list", {"limit": 500, "before": cursor} if cursor else {"limit": 500})
            listed += page["sessions"]
            if not (cursor := page["next"]):
                break
        assert len(listed) >= 2_000 and len({s["id"] for s in listed}) == len(listed)
        assert {named["largest"], named["second"], named["median"]} <= {s["id"] for s in listed}

        rows: list[dict[str, Any]] = []
        before = None
        while True:
            params: dict[str, Any] = {"session": named["largest"], "limit": 500}
            if before:
                params["before"] = before
            page = server.call("sessions.messages", params)
            rows = page["messages"] + rows
            if not page["more"]:
                break
            before = page["messages"][0]["id"]
        assert len(rows) == next(s for s in listed if s["id"] == named["largest"])["message_count"]
        assert any("\\u001b]8;;" in json.dumps(r["parts"]) for r in rows)  # hostile bytes reach the client
    finally:
        server.close()


def test_delegation_children_go_two_levels_deep(written: tuple[Path, dict[str, Any]]) -> None:
    home, named = written
    db = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    try:
        depth = db.execute("WITH RECURSIVE t(id, d) AS (SELECT id, 0 FROM sessions WHERE id = ?"
                           " UNION ALL SELECT s.id, t.d + 1 FROM sessions s JOIN t ON s.parent_session_id = t.id)"
                           " SELECT max(d), count(*) - 1 FROM t", (named["largest"],)).fetchone()
    finally:
        db.close()
    assert depth[0] == 2 and depth[1] >= 20


def test_the_same_seed_writes_the_same_sessions(written: tuple[Path, dict[str, Any]], tmp_path: Path) -> None:
    home, named = written
    again = synth(tmp_path / "again", seed=7)
    assert again == named and digest(tmp_path / "again") == digest(home)
