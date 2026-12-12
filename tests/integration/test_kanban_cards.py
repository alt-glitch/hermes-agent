"""Drive the command table and the worker's command-line entry points against shared SQLite boards."""

import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tarfile
import threading
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from queue import Queue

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


@contextmanager
def _follow(home: Path, *args: str) -> Generator[tuple[subprocess.Popen[str], Queue[str]]]:
    env = {"HOME": str(home.parent), "HERMES_HOME": str(home), "PATH": os.environ["PATH"]}
    with subprocess.Popen([str(HERMES), "kanban", *args], env=env, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as child:
        assert child.stdout
        stream = child.stdout
        output: Queue[str] = Queue()

        def collect() -> None:
            for line in stream:
                if line.strip():
                    output.put(line.strip())
            output.put("EOF")

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        try:
            yield child, output
        finally:
            if child.poll() is None:
                child.kill()
            reader.join(timeout=5)


def test_event_streams_seed_filter_replay_and_stop(tmp_path: Path) -> None:
    home = tmp_path / "home"
    def create(title: str, worker: str, tenant: str) -> str:
        return json.loads(_call(home, "create", title, "--assignee", worker, "--tenant", tenant, "--json"))["id"]

    tid = create("first", "ana", "qa")
    other = create("second", "sam", "qa")
    tenant = create("third", "ana", "design")
    _call(home, "comment", tid, "old note")
    with _follow(home, "watch", "--kinds", "commented, completed", "--assignee", "ana", "--tenant", "qa",
                 "--interval", "0.1") as (child, output):
        assert "Watching kanban events" in output.get(timeout=10)
        with closing(sqlite3.connect(home / "kanban.db")) as db:
            db.executemany("INSERT INTO task_events (task_id, kind, created_at) VALUES (?, 'ignored', 1)",
                           [(tid,)] * 210)
            db.commit()
        _call(home, "comment", other, "wrong worker")
        _call(home, "comment", tenant, "wrong tenant")
        _call(home, "comment", tid, "new")
        event = output.get(timeout=10)
        assert tid in event and "commented" in event and "(@ana)" in event and "'len': 3" in event
        child.send_signal(signal.SIGINT)
        assert output.get(timeout=10) == "(stopped)"
        assert child.wait(timeout=5) == 0
    with _follow(home, "tail", other, "--interval", "0.1") as (child, output):
        assert f"Tailing events for {other}" in output.get(timeout=10)
        assert "created" in output.get(timeout=10)
        assert "'len': 12" in output.get(timeout=10)
        _call(home, "comment", other, "newer")
        assert "'len': 5" in output.get(timeout=10)
        child.send_signal(signal.SIGINT)
        assert output.get(timeout=10) == "(stopped)"
        assert child.wait(timeout=5) == 0


def test_daemon_warns_on_stalled_queue_and_cleans_pidfile(tmp_path: Path) -> None:
    home = tmp_path / "home"
    pid = tmp_path / "run" / "standalone.pid"
    assert "DEPRECATED" in _call(home, "daemon", "--pidfile", str(pid), code=2)
    assert not pid.exists()
    _call(home, "create", "no assignee")
    with _follow(home, "daemon", "--pidfile", str(pid), "--force", "--interval", "0.1") as (child, output):
        assert "STANDALONE" in output.get(timeout=10)
        assert pid.read_text() == str(child.pid)
        assert "6 consecutive ticks" in output.get(timeout=10)
        child.send_signal(signal.SIGTERM)
        assert output.get(timeout=10) == "(dispatcher stopped)"
        assert child.wait(timeout=5) == 0
    assert not pid.exists()


def _broken_index(path: Path) -> None:
    # Leave a valid tasks table and a deliberately empty status index.
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        sql = conn.execute("SELECT sql FROM sqlite_schema WHERE name='idx_tasks_status'").fetchone()[0]
        conn.execute("PRAGMA writable_schema=ON")
        conn.execute("UPDATE sqlite_schema SET sql=? WHERE name='idx_tasks_status'", (sql + " WHERE 0",))
    with closing(sqlite3.connect(path, isolation_level=None)) as conn:
        conn.execute("REINDEX idx_tasks_status")
        conn.execute("PRAGMA writable_schema=ON")
        conn.execute("UPDATE sqlite_schema SET sql=? WHERE name='idx_tasks_status'", (sql,))


def test_repair_and_first_open_preserve_index_damage_before_rebuilding(tmp_path: Path) -> None:
    home = tmp_path / "home"
    path = home / "kanban.db"
    assert json.loads(_call(home, "repair", "--json"))["status"] == "missing"
    assert not path.exists()
    tid = json.loads(_call(home, "create", "save my work", "--json"))["id"]
    assert json.loads(_call(home, "repair", "--json"))["status"] == "ok"
    _broken_index(path)
    report = json.loads(_call(home, "repair", "--json"))
    assert report["status"] == "repaired"
    assert report["reindexed"] == ["idx_tasks_status"] and report["post_repair_messages"] == ["ok"]
    with closing(sqlite3.connect(report["backup_path"])) as quarantine:
        assert quarantine.execute("PRAGMA integrity_check").fetchone() != ("ok",)
        assert quarantine.execute("SELECT title FROM tasks WHERE id=?", (tid,)).fetchone() == ("save my work",)
    _broken_index(path)
    with closing(open_board(path)) as board:
        assert board.task(tid)
    assert json.loads(_call(home, "repair", "--json"))["status"] == "ok"


def test_repair_refuses_non_index_corruption_and_deduplicates_quarantine(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    path = home / "kanban.db"
    data = b"this synthetic board cannot be opened"
    path.write_bytes(data)
    assert "corrupt copy quarantined" in _call(home, "repair", code=1)
    assert "failed integrity_check" in _call(home, "list", code=1)
    assert path.read_bytes() == data
    [copy] = home.glob("kanban.db.corrupt.*.bak")
    assert copy.read_bytes() == data


def test_completion_preserves_scratch_deliverables_until_dependents_finish(tmp_path: Path) -> None:
    home = tmp_path / "home"
    parent = json.loads(_call(home, "create", "report", "--json"))["id"]
    child = json.loads(_call(home, "create", "follow up", "--parent", parent, "--json"))["id"]
    _call(home, "claim", parent)
    scratch = home / "kanban" / "workspaces" / parent
    report = scratch / "report.md"
    report.write_text("report contents")
    metadata = json.dumps({"artifacts": [str(report), str(scratch / "missing")]})
    assert "unavailable" in _call(home, "complete", parent, "--summary", "ready", "--metadata", metadata, code=1)
    assert report.is_file()
    assert not list((home / "kanban" / "attachments" / parent).iterdir())
    _call(home, "complete", parent, "--summary", f"The report is at `{report}`.")
    assert report.is_file()
    _call(home, "complete", child, "--summary", "ready")
    assert not scratch.exists()
    with closing(open_board(home / "kanban.db")) as board:
        [file] = board.attachments(parent)
        assert Path(file.stored_path).read_text() == "report contents"
        assert board.runs(parent)[0].metadata["artifacts"] == [file.stored_path]


def test_gc_defers_shared_paths_and_prunes_only_expired_terminal_events(tmp_path: Path) -> None:
    home = tmp_path / "home"
    archived = json.loads(_call(home, "create", "first", "--json"))["id"]
    active = json.loads(_call(home, "create", "second", "--json"))["id"]
    _call(home, "claim", archived)
    scratch = home / "kanban" / "workspaces" / archived
    (scratch / "data").write_text("in use")
    _call(home, "boards", "create", "other")
    sibling = json.loads(_call(home, "--board", "other", "create", "sibling", "--workspace", f"dir:{scratch}",
                                "--json"))["id"]
    _call(home, "archive", archived)
    assert (scratch / "data").exists()
    logs = home / "kanban" / "logs"
    logs.mkdir(exist_ok=True)
    (logs / "old.log.1").write_text("expired")
    os.utime(logs / "old.log.1", (1, 1))
    (logs / "new.log").write_text("keep")
    with closing(sqlite3.connect(home / "kanban.db")) as conn:
        conn.executemany("INSERT INTO task_events (task_id,kind,created_at) VALUES (?,?,1)",
                         [(archived, "decomposed"), (archived, "old"), (active, "old")])
        conn.commit()
    assert "0 workspace(s), 0 event row(s), 0 log file(s)" in _call(
        home, "gc", "--event-retention-days", "0", "--log-retention-days", "0"
    )
    assert scratch.exists()
    _call(home, "--board", "other", "archive", sibling)
    assert "1 workspace(s), 1 event row(s), 1 log file(s)" in _call(home, "gc")
    assert not scratch.exists() and not (logs / "old.log.1").exists()
    assert (logs / "new.log").read_text() == "keep"
    with closing(open_board(home / "kanban.db")) as store:
        assert "decomposed" in {e.kind for e in store.events(archived)}
        assert "old" in {e.kind for e in store.events(active)}
        assert "workspace_cleanup_deferred_shared" in {e.kind for e in store.events(archived)}


def test_gc_preserves_the_managed_root_and_paths_outside_it(tmp_path: Path) -> None:
    home = tmp_path / "home"
    outside = tmp_path / "project"
    outside.mkdir()
    (outside / "data").write_text("keep")
    scratch = home / "kanban" / "workspaces"
    scratch.mkdir(parents=True)
    (scratch / "link").symlink_to(outside)
    (scratch / "keep").write_text("safe")
    _call(home, "init")
    with closing(sqlite3.connect(home / "kanban.db")) as conn:
        conn.executemany("INSERT INTO tasks (id,title,status,created_at,workspace_kind,workspace_path) "
                         "VALUES (?, 'unsafe', 'archived', 1, 'scratch', ?)",
                         [(f"t_{i:08}", str(path)) for i, path in enumerate([outside, scratch, scratch / "link"])])
        conn.commit()
    assert "0 workspace(s)" in _call(home, "gc")
    assert (scratch / "keep").read_text() == "safe"
    assert (outside / "data").read_text() == "keep"


def test_diagnostics_separate_stale_claims_from_historical_workers(tmp_path: Path) -> None:
    from hermes.kanban.workers import host_prefix

    home = tmp_path / "home"
    tid = json.loads(_call(home, "create", "stuck", "--json"))["id"]
    _call(home, "claim", tid)
    (home / "config.yaml").write_text("kanban:\n  dispatch_profiles: [zed, ana]\n")
    with closing(sqlite3.connect(home / "kanban.db")) as db:
        run = db.execute("SELECT current_run_id FROM tasks WHERE id=?", (tid,)).fetchone()[0]
        db.execute("UPDATE tasks SET claim_lock=?,claim_expires=1,last_heartbeat_at=NULL WHERE id=?",
                   (host_prefix() + "999999", tid))
        db.execute("INSERT INTO task_events (task_id,kind,created_at,run_id,payload) VALUES (?,?,?,?,?)",
                   (tid, "spawned", 1, run - 1, json.dumps({"pid": os.getpid()})))
        db.commit()
        result = json.loads(_call(home, "diag", "--severity", "critical", "--json"))
        assert result[-1]["dispatch_profiles"] == "ana, zed"
        [alert] = result[0]["diagnostics"]
        assert alert["kind"] == "stale_running" and alert["data"]["recorded_pids"] == []
        assert alert["actions"][0]["suggested"] and "Reclaim the dead claim" in _call(home, "show", tid)
        assert db.execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone() == ("running",)
        db.execute("UPDATE task_events SET run_id=? WHERE task_id=? AND kind='spawned'", (run, tid))
        db.commit()
        assert "No active diagnostics" in _call(home, "diagnostics")


def test_diagnostics_cover_dependencies_failures_and_recovery(tmp_path: Path) -> None:
    home = tmp_path / "home"
    parent = json.loads(_call(home, "create", "implementation", "--json"))["id"]
    child = json.loads(_call(home, "create", "review", "--json", "--parent", parent))["id"]
    _call(home, "block", parent, "review-required: waiting for review")
    (home / "config.yaml").write_text("kanban:\n  failure_limit: 3\n  dispatch_profiles: []\n")
    with closing(sqlite3.connect(home / "kanban.db")) as db:
        db.execute("UPDATE tasks SET consecutive_failures=3,last_failure_error='worker failed' WHERE id=?", (parent,))
        db.execute("UPDATE task_events SET created_at=1 WHERE task_id=?", (parent,))
        db.execute("INSERT INTO task_events(task_id,kind,created_at,payload) "
                   "VALUES (?, 'completion_blocked_hallucination',"
                   "1,?)", (parent, json.dumps({"phantom_cards": ["t_00000000"]})))
        db.commit()
        data = json.loads(_call(home, "diagnostics", "--task", parent, "--json"))
        assert data[-1]["dispatch_profiles"].startswith("none (fail-closed")
        alerts = {e["kind"]: e for e in data[0]["diagnostics"]}
        assert alerts["repeated_failures"]["data"]["failure_threshold"] == 3
        assert alerts["review_dependency_deadlock"]["data"]["waiting_child_ids"] == [child]
        assert alerts["hallucinated_cards"]["data"]["phantom_ids"] == ["t_00000000"]
        assert alerts["stuck_in_blocked"]["severity"] == "warning"
        db.execute("INSERT INTO task_events(task_id,kind,created_at) VALUES (?, 'edited',2)", (parent,))
        db.commit()
        assert "hallucinated_cards" not in _call(home, "diagnostics", "--json")
    _call(home, "comment", parent, "review now available")
    assert "stuck_in_blocked" not in _call(home, "diagnostics", "--json")



def test_unknown_prose_references_are_advisory_and_clear_on_edit(tmp_path: Path) -> None:
    home = tmp_path / "home"
    tid = json.loads(_call(home, "create", "wrap up", "--json"))["id"]
    _call(home, "complete", tid, "--summary", f"{tid} and t_deadbeef and t_deadbeef")
    alert = json.loads(_call(home, "diagnostics", "--task", tid, "--json"))[0]
    assert alert["status"] == "done"
    assert alert["diagnostics"][0]["data"]["phantom_refs"] == ["t_deadbeef"]
    _call(home, "edit", tid, "--result", "corrected")
    assert "No active diagnostics" in _call(home, "diagnostics")


def test_swarm_is_atomic_idempotent_and_dependency_gated(tmp_path: Path) -> None:
    home = tmp_path / "home"
    command = ("swarm", "Launch", "--worker", "maker:Draft:writing,drafts", "--worker", "maker:Review notes",
               "--verifier", "critic", "--synthesizer", "writer", "--idempotency-key", "release",
               "--priority", "9", "--tenant", "qa", "--json")
    _call(home, "init")
    path = home / "kanban.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TRIGGER reject_verify BEFORE INSERT ON tasks WHEN NEW.assignee='critic' "
                     "BEGIN SELECT RAISE(ABORT, 'rejected verifier'); END")
        assert "rejected verifier" in _call(home, *command, code=1)
        for table in ("tasks", "task_comments", "task_links", "task_events"):
            assert not conn.execute(f"SELECT * FROM {table}").fetchall()
        conn.execute("DROP TRIGGER reject_verify")
    topology = json.loads(_call(home, *command))
    assert json.loads(_call(home, *command)) == topology
    root = topology["root_id"]
    first, second = topology["worker_ids"]
    gate, final = topology["verifier_id"], topology["synthesizer_id"]

    def state(key: str) -> str:
        with closing(open_board(path)) as board:
            task = board.task(key)
            assert task and task.priority == 9 and task.tenant == "qa"
            return task.status

    assert state(root) == "done"
    assert state(first) == state(second) == "ready"
    assert state(gate) == state(final) == "todo"
    with closing(open_board(path)) as board:
        assert len(board.tasks()) == 5 and len(board.links()) == 5
        assert board.runs(root)[0].metadata["worker_count"] == 2
        assert board.comments(root)[0].body.startswith("[swarm:blackboard] ")
        assert (task := board.task(first)) and task.skills == ("writing", "drafts")
    _call(home, "complete", first, "--summary", "draft delivered")
    assert state(gate) == "todo"
    _call(home, "complete", second, "--summary", "notes delivered")
    assert state(gate) == "ready" and state(final) == "todo"
    _call(home, "complete", gate, "--summary", "verified", "--metadata", '{"gate":"pass"}')
    assert state(final) == "ready"
