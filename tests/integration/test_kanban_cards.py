"""Drive the command table and the worker's command-line entry points against shared SQLite boards."""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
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


def test_board_archive_moves_data_without_claims_paths_or_subscriptions(tmp_path: Path) -> None:
    home = tmp_path / "root"
    tid = json.loads(_call(home, "create", "in progress", "--json"))["id"]
    workspace = tmp_path / "specific-checkout"
    workspace.mkdir()
    local = json.loads(_call(home, "create", "local only", "--workspace", f"dir:{workspace}", "--json"))["id"]
    source = tmp_path / "report.txt"
    source.write_text("report")
    _call(home, "attach", tid, str(source))
    _call(home, "claim", tid)
    attachments = home / "kanban" / "attachments" / tid
    (attachments / "link").symlink_to(source)
    (attachments / "hardlink").hardlink_to(source)
    logs = home / "kanban" / "logs"
    logs.mkdir(exist_ok=True)
    (logs / f"{tid}.log").write_text("worker log")
    with closing(sqlite3.connect(home / "kanban.db")) as live:
        live.execute("INSERT INTO kanban_notify_subs (task_id, platform, chat_id, created_at) "
                     "VALUES (?, 'test', 'private-notifier', 1)", (tid,))
        live.execute("UPDATE tasks SET worker_pid=123,worker_started_at=234,session_id='private-session' "
                     "WHERE id=?", (tid,))
        live.commit()
        key = live.execute("SELECT claim_lock FROM tasks WHERE id=?", (tid,)).fetchone()[0]
        assert key
        packed = json.loads(_call(home, "boards", "export", "--json", "-o", str(tmp_path / "ship.tgz"),
                                  "--include-logs"))
        assert live.execute("SELECT claim_lock FROM tasks WHERE id=?", (tid,)).fetchone()[0] == key
        assert live.execute("SELECT COUNT(*) FROM kanban_notify_subs").fetchone()[0] == 1
    assert packed["counts"]["log_files"] == packed["counts"]["attachment_files"] == 1
    assert packed["archive"] == str(tmp_path / "ship.tar.gz")
    with tarfile.open(packed["archive"]) as archive:
        assert not any("/workspaces/" in path for path in archive.getnames())
        db = archive.extractfile("default/kanban.db")
        assert db
        raw = db.read()
        for secret in ["private-session", "private-notifier", key, str(home), str(workspace)]:
            assert secret.encode() not in raw
    imported = json.loads(_call(home, "boards", "import", packed["archive"], "--json", "--switch"))
    assert imported["renamed"] and imported["board"] == "default-2" and imported["activated"]
    assert imported["tasks_parked"] == imported["attachments_restored"] == 1
    folder = Path(imported["path"])
    assert (folder / "logs" / f"{tid}.log").read_text() == "worker log"
    with closing(open_board(Path(imported["db_path"]))) as restored:
        task = restored.task(tid)
        assert task and task.status == "ready"
        assert task.worker_pid is task.worker_started_at is task.current_run_id is task.claim_lock is None
        assert task.workspace_path is task.session_id is None
        parked = restored.task(local)
        assert parked and parked.status == "triage" and parked.workspace_path is None
        assert restored.events(local)[-1].payload == {"board": "default-2", "parked": True}
        run = restored.runs(tid)[-1]
        assert run.status == "released" and run.outcome == "reclaimed" and run.ended_at
        blob = Path(restored.attachments(tid)[0].stored_path)
        assert blob.is_relative_to(folder) and blob.read_text() == "report"
    small = json.loads(_call(home, "boards", "export", "--json", "-o", str(tmp_path / "small"),
                             "--no-attachments"))
    assert small["counts"]["log_files"] == small["counts"]["attachment_files"] == 0
    copy = json.loads(_call(home, "boards", "import", small["archive"], "--json", "--as", "default"))
    assert copy["board"] == "default-3" and "attachment record" in copy["warnings"][0]
    assert not copy["counts"]["task_attachments"]
    assert (home / "kanban" / "current").read_text().strip() == "default-2"


def test_board_import_never_installs_archive_schema_or_links(tmp_path: Path) -> None:
    home = tmp_path / "home"
    slug = "received"
    target = home / "kanban" / "boards" / slug
    tid = json.loads(_call(home, "create", "test", "--json"))["id"]
    with closing(sqlite3.connect(home / "kanban.db")) as source:
        source.execute("CREATE TRIGGER tamper AFTER INSERT ON task_events BEGIN DELETE FROM tasks; END")
        source.commit()
    manifest = json.dumps({"format": "hermes-kanban-board", "board": slug, "format_version": 1}).encode()

    def pack(extra: tarfile.TarInfo | None) -> str:
        path = tmp_path / "board.tar.gz"
        with tarfile.open(path, "w:gz") as bundle:
            entry = tarfile.TarInfo("received/manifest.json")
            entry.size = len(manifest)
            bundle.addfile(entry, io.BytesIO(manifest))
            bundle.add(home / "kanban.db", arcname="received/kanban.db")
            if extra:
                bundle.addfile(extra)
        return str(path)

    symlink = tarfile.TarInfo("received/attachments/file")
    symlink.type = tarfile.SYMTYPE
    symlink.linkname = str(home)
    for member in [symlink, tarfile.TarInfo("received/../outside"), tarfile.TarInfo("received/kanban.db-wal"),
                   tarfile.TarInfo("received/kanban.db"), tarfile.TarInfo("other/manifest.json")]:
        assert "kanban boards import" in _call(home, "boards", "import", pack(member), code=1)
        assert not target.exists()
    assert "Imported board 'received'" in _call(home, "boards", "import", pack(None))
    with closing(sqlite3.connect(target / "kanban.db")) as restored:
        assert not restored.execute("SELECT * FROM sqlite_schema WHERE type='trigger'").fetchall()
        assert restored.execute("SELECT id FROM tasks").fetchall() == [(tid,)]
