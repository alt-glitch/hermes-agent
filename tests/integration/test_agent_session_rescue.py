"""A live session whose `state.db` is replaced under it keeps its rows (`main`'s `session_rescue.py`).

A restored backup, an import or a desktop reset swaps `state.db` while a session still holds the old file. Its next
rows go to `<home>/sessions/<id>.jsonl` in `main`'s key order, the turn still answers, and the file now in place is
left as it was put there.
"""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from tests.e2e.fake_provider import serve

from hermes.agent import EndReason, Session
from hermes.core.home import Home

# `main`'s divert wire order (agent/session_persistence.py).
MAIN_KEYS = ["role", "content", "tool_name", "tool_calls", "tool_call_id", "effect_disposition", "token_count",
             "finish_reason", "reasoning", "reasoning_content", "reasoning_details", "codex_reasoning_items",
             "codex_message_items", "_compressed_summary", "timestamp", "api_content", "display_kind",
             "display_metadata", "platform_message_id", "observed"]


def _rows(db: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT role, content FROM messages ORDER BY id").fetchall()


def test_rows_written_after_the_store_was_replaced_land_in_the_rescue_file(tmp_path: Path) -> None:
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    server = serve([{"text": "First answer."}, {"text": "Second answer."}], log, "Fake title")
    try:
        (home_dir / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                              f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir)}
        with Session.open(Home.at(home_dir), environ=environ, cwd=work) as session:
            assert session.run_turn("one").reason is EndReason.ANSWER
            restored = tmp_path / "restored.db"  # what a restore puts in place: another file at the same path
            with closing(sqlite3.connect(home_dir / "state.db")) as live, closing(sqlite3.connect(restored)) as copy:
                live.backup(copy)
            before = _rows(restored)
            os.replace(restored, home_dir / "state.db")
            for sidecar in ("-wal", "-shm"):
                (home_dir / f"state.db{sidecar}").unlink(missing_ok=True)
            second = session.run_turn("two")
            assert second.reason is EndReason.ANSWER and second.text == "Second answer."
            sid = session.id
    finally:
        server.shutdown()
        server.server_close()
    assert _rows(home_dir / "state.db") == before  # the file put in place was not written into
    rescued = [json.loads(line) for line in (home_dir / "sessions" / f"{sid}.jsonl").read_text().splitlines()]
    assert [(r["role"], r["content"]) for r in rescued] == [("user", "two"), ("assistant", "Second answer.")]
    assert all(list(r)[:len(MAIN_KEYS)] == MAIN_KEYS for r in rescued)


def test_a_store_left_in_place_is_written_as_usual(tmp_path: Path) -> None:
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    server = serve([{"text": "First answer."}, {"text": "Second answer."}], log, "Fake title")
    try:
        (home_dir / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                              f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir)}
        with Session.open(Home.at(home_dir), environ=environ, cwd=work) as session:
            session.run_turn("one")
            session.run_turn("two")
    finally:
        server.shutdown()
        server.server_close()
    assert [role for role, _ in _rows(home_dir / "state.db")] == ["user", "assistant", "user", "assistant"]
    assert not (home_dir / "sessions").exists() or not list((home_dir / "sessions").glob("*.jsonl"))
