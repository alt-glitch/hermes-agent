"""Drive the command table and the worker's command-line entry points against shared SQLite boards."""

import json
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from hermes.store.kanban import open_board

HERMES = Path(sys.executable).with_name("hermes")


def _call(home: Path, *args: str, code: int = 0, extra: dict[str, str] | None = None) -> str:
    env = {"HOME": str(home.parent), "HERMES_HOME": str(home), "PATH": os.environ["PATH"], **(extra or {})}
    result = subprocess.run([str(HERMES), "kanban", *args], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == code, (result.stdout, result.stderr)
    return result.stdout if code == 0 else result.stderr


def test_claim_heartbeat_reclaim_fences_old_worker_and_logs(tmp_path: Path) -> None:
    home = tmp_path / "root"
    assert str(home / "kanban.db") in _call(home, "init")
    tid = json.loads(_call(home, "create", "write report", "--json"))["id"]
    first = _call(home, "claim", tid)
    assert str(home / "kanban" / "workspaces" / tid) in first
    with closing(open_board(home / "kanban.db")) as store:
        claimed = store.task(tid)
        assert claimed and claimed.current_run_id and claimed.claim_lock
        old = {
            "HERMES_KANBAN_TASK": tid,
            "HERMES_KANBAN_RUN_ID": str(claimed.current_run_id),
            "HERMES_KANBAN_CLAIM_LOCK": claimed.claim_lock,
        }
        assert "Heartbeat recorded" in _call(home, "heartbeat", tid, "--note", "first draft", extra=old)
        assert "write report" in _call(home, "context", tid)
        _call(home, "reclaim", tid)
        _call(home, "claim", tid)
        for verb in [["heartbeat", tid], ["comment", tid, "lost"], ["complete", tid, "--summary", "lost"]]:
            assert "no longer owns" in _call(home, *verb, code=1, extra=old)
        assert not store.comments(tid) and store.runs(tid)[-1].ended_at is None
        _call(home, "complete", tid, "--summary", "new draft")
        _call(home, "edit", tid, "--result", "final copy", "--summary", "approved", "--metadata", '{"ok":true}')
        card = json.loads(_call(home, "show", tid, "--json", "--state-type", "outcome", "--state-name", "completed"))
        assert card["task"]["result"] == "final copy" and card["latest_summary"] == "approved"
        assert len(card["runs"]) == 1 and card["runs"][0]["metadata"] == {"ok": True}
        log = home / "kanban" / "logs" / f"{tid}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("start\npassed")
        assert _call(home, "log", tid, "--tail", "6") == "passed\n"


def test_named_board_attachments_review_and_wake(tmp_path: Path) -> None:
    home = tmp_path / "root"
    reviewer = home / "profiles" / "reviewer"
    reviewer.mkdir(parents=True)
    (reviewer / "config.yaml").write_text("{}")
    _call(home, "boards", "create", "docs", "--switch")
    card = json.loads(_call(home, "create", "review doc", "--assignee", "default", "--json"))
    tid = card["id"]
    source = tmp_path / "draft.txt"
    source.write_text("text")
    _call(home, "attach", tid, str(source), "--name", "../../first.txt")
    files = json.loads(_call(home, "attachments", tid, "--json"))
    blob = Path(files[0]["stored_path"])
    assert blob.is_relative_to(home / "kanban" / "boards" / "docs" / "attachments" / tid)
    assert blob.read_text() == "text"
    _call(home, "attach-rm", str(files[0]["id"]))
    assert not blob.exists() and source.read_text() == "text"
    assert not json.loads(_call(home, "attachments", tid, "--json"))
    _call(home, "schedule", tid, "wait", "--until", "invalid", code=1)
    assert not json.loads(_call(home, "show", tid, "--json"))["comments"]
    _call(home, "schedule", tid, "wait", "--until", "2020-01-02T03:00:00Z")
    _call(home, "dispatch", "--max", "0")
    _call(home, "request-review", tid, "--summary", "ready", "--reviewer", "reviewer")
    entry = json.loads(_call(home, "show", tid, "--json"))["task"]
    assert entry["assignee"] == "reviewer" and entry["status"] == "review"
    _call(home, "reopen-review", tid, "--reason", "revise")
    entry = json.loads(_call(home, "show", tid, "--json"))["task"]
    assert entry["assignee"] == "default" and entry["status"] == "ready"
    assert "CHANGES REQUESTED: revise" in _call(home, "context", tid)


def test_notification_cli_preserves_anchors_and_thread_scope(tmp_path: Path) -> None:
    home = tmp_path / "root"
    tid = json.loads(_call(home, "create", "watch", "--json"))["id"]
    address = ["--platform", "loopback", "--chat-id", "chat"]
    _call(
        home,
        "notify-subscribe",
        tid,
        *address,
        "--thread-id",
        "one",
        "--chat-type",
        "thread",
        "--user-id",
        "u1",
        "--guild-id",
        "guild",
        "--notifier-profile",
        "maker",
        "--delivery-mode",
        "wake",
    )
    _call(home, "notify-subscribe", tid, *address, "--parent-chat-id", "root")
    rows = json.loads(_call(home, "notify-list", tid, "--json"))
    assert len(rows) == 1
    row = rows[0]
    assert row["thread_id"] == "one" and row["notifier_profile"] == "maker" and row["delivery_mode"] == "wake"
    assert row["delivery_metadata"] == {"guild_id": "guild", "chat_type": "thread", "parent_chat_id": "root"}
    _call(home, "notify-subscribe", tid, *address, "--thread-id", "two")
    _call(home, "notify-unsubscribe", tid, *address, code=1)
    _call(home, "notify-unsubscribe", tid, *address, "--thread-id", "two")
    _call(home, "notify-unsubscribe", tid, *address)
    assert _call(home, "notify-list", tid) == "(no subscriptions)\n"
