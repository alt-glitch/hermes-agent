"""History row actions against a real profile and a compressed conversation, over stdio."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, insert_message, open_state

ROOT = {"session": "original1"}
TIP = {"session": "continued"}


def _chat(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO sessions(id, source, started_at, end_reason, title)"
                 " VALUES('original1', 'desktop', 1, 'compression', 'A / B \\ C?')")
    insert_message(conn, "original1", MessageRecord("user", "start here", 2), None)
    conn.execute("INSERT INTO sessions(id, source, started_at, parent_session_id)"
                 " VALUES('continued', 'desktop', 3, 'original1')")
    insert_message(conn, "continued", MessageRecord("assistant", "reply", 4), None)


def test_a_matching_compression_segment_opens_the_visible_chat_with_archive_filters(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    with closing(Client(tmp_path)) as client:
        needle = {"text": "TINu", "sort": "discovery"}
        [hit] = client.ok("sessions.query", needle)["rows"]
        assert hit["session"]["id"] == ROOT["session"]
        assert hit["match"] == {"kind": "identifier", "snippet": "continued", "ranges": [{"start": 3, "end": 7}]}
        assert client.ok("sessions.query", {**needle, "sort": "activity"})["rows"] == []
        client.ok("sessions.update", {**ROOT, "archived": True})
        assert client.ok("sessions.query", needle)["rows"] == []
        [archived] = client.ok("sessions.query", {**needle, "filters": [{"kind": "archived"}]})["rows"]
        assert archived["session"]["archived"] and archived["match"] == hit["match"]


def test_actions_survive_reopening_and_address_both_segments(tmp_path: Path) -> None:
    folder = tmp_path / "work"
    folder.mkdir()
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    with closing(Client(tmp_path)) as client:
        project = client.ok("projects.open", {"cwd": str(folder)})["id"]
        assert not client.ok("sessions.get", ROOT)["unread"]
        assert client.fails("sessions.update", {**TIP, "unread": True, "project": "elsewhere"}) == "not_found"
        assert not client.ok("sessions.get", ROOT)["unread"]
        updated = client.ok("sessions.update", {**TIP, "unread": True, "project": project,
                                                "pinned": True, "archived": True})
        assert updated["id"] == ROOT["session"]
        assert updated["pinned"] and updated["unread"] and updated["archived"]
        assert updated["cwd"] is None and updated["project"] == project
        assert not client.ok("sessions.list")["sessions"]
    with closing(open_state(tmp_path)) as db:
        flags = db.read(lambda c: c.execute("SELECT last_read_at,pinned,archived,project_id FROM sessions").fetchall())
        assert [tuple(row) for row in flags] == [(0, 1, 1, project)] * 2
    with closing(Client(tmp_path)) as client:
        assert client.ok("sessions.list", {"archived": True})["sessions"] == [updated]
        restored = client.ok("sessions.update", {**ROOT, "archived": False, "title": "", "unread": False,
                                                 "project": ""})
        assert not restored["unread"] and restored["title"] is None and restored["project"] == ""
        assert client.ok("sessions.list")["sessions"] == [restored]
        moved = client.ok("sessions.update", {**TIP, "cwd": str(folder)})
        assert moved["cwd"] == str(folder) and moved["project"] is None
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: insert_message(c, "continued", MessageRecord("assistant", "new", time.time()), None))
        assert client.ok("sessions.get", ROOT)["unread"]
        assert not client.ok("sessions.update", {**TIP, "unread": False})["unread"]


def test_first_message_observes_the_selected_project_before_commit(tmp_path: Path) -> None:
    with closing(Client(tmp_path)) as client:
        project = client.ok("projects.create", {"name": "Ideas"})["id"]
    with closing(open_state(tmp_path)) as db:
        db.write(lambda c: c.execute(
            "CREATE TRIGGER first_filing BEFORE INSERT ON messages WHEN NOT EXISTS ("
            "SELECT 1 FROM sessions WHERE id = NEW.session_id AND project_id IS NOT NULL) "
            "BEGIN SELECT RAISE(ABORT, 'missing initial project'); END"))
        SessionStore(db).create(SessionRecord(
            id="fresh", source="desktop", model="test", started_at=1, cwd=None,
            profile_name="default", user_id=None, system_prompt="", tool_surface="[]",
            billing_provider="test", billing_base_url="", project=project), MessageRecord("user", "hello", 2))
    with closing(Client(tmp_path)) as client:
        session = client.ok("sessions.get", {"session": "fresh"})
        assert session["project"] == project and session["cwd"] is None


def test_move_undo_restores_automatic_or_detached_membership_and_preserves_later_moves(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    work = tmp_path / "work"
    work.mkdir()
    with closing(Client(tmp_path)) as client:
        project = client.ok("projects.create", {"name": "Launch", "folder": str(work)})
        other = client.ok("projects.create", {"name": "Notes"})
        assert client.fails("projects.create", {"name": "  launch  "}) == "conflict"
        assert client.fails("projects.create", {"name": "Code", "folder": str(work)}) == "conflict"
        assert client.fails("projects.create", {"name": "  "}) == "invalid_params"
        assert client.fails("projects.create", {"name": "X", "folder": "relative"}) == "invalid_params"
        send = {"request": "new-chat", "session": "draft", "text": "hello", "create": {"project": "missing"}}
        assert client.fails("turn.send", send) == "not_found"
        assert client.fails("sessions.get", {"session": "draft"}) == "not_found"
        remove = {"id": project["id"], "expected": project}
        assign = {"expected": None, "target": project["id"]}
        undo = {"expected": project["id"], "target": None}
        assert client.ok("sessions.update", {**ROOT, "project": assign})["project"] == project["id"]
        assert client.fails("projects.delete", remove) == "conflict"
        assert client.ok("sessions.update", {**TIP, "project": undo})["project"] is None
        client.ok("sessions.update", {**ROOT, "project": ""})
        assert client.fails("sessions.update", {**TIP, "project": assign, "pinned": True}) == "conflict"
        assert not client.ok("sessions.get", ROOT)["pinned"]
        client.ok("sessions.update", {**TIP, "project": {**assign, "expected": ""}})
        assert client.ok("sessions.update", {**ROOT, "project": {**undo, "target": ""}})["project"] == ""
        client.ok("sessions.update", {**ROOT, "project": other["id"]})
        assert client.fails("sessions.update", {**ROOT, "project": undo}) == "conflict"
        assert client.fails("projects.delete", {**remove, "expected": other}) == "conflict"
        assert client.ok("projects.delete", remove)["deleted"]
        assert not client.ok("projects.delete", remove)["deleted"]
    with closing(Client(tmp_path)) as client:
        assert client.ok("projects.list")["projects"] == [other]
        assert client.ok("sessions.get", TIP)["project"] == other["id"]
    with closing(sqlite3.connect(tmp_path / "projects.db")) as db:
        assert db.execute("SELECT COUNT(*) FROM project_folders").fetchone()[0] == 0
    assert work.is_dir()


def test_project_edits_reject_stale_snapshots_without_clobbering_later_work(tmp_path: Path) -> None:
    with closing(Client(tmp_path)) as client:
        original = client.ok("projects.create", {"name": "Draft"})
        client.ok("projects.create", {"name": "Other"})
        ref = {"id": original["id"]}
        old = {**ref, "expected": original}
        assert client.fails("projects.update", {**old, "name": "  "}) == "invalid_params"
        assert client.fails("projects.update", {**old, "name": "other", "icon": "a"}) == "conflict"
        assert client.fails("projects.add_folder", {**old, "path": "relative"}) == "invalid_params"
        renamed = client.ok("projects.update", {**old, "name": "Launch"})
        assert renamed == {**original, "name": "Launch"}
        assert client.fails("projects.update", {**old, "name": "Lost"}) == "conflict"
        assert client.fails("projects.add_folder", {**old, "path": str(tmp_path)}) == "conflict"
        assert client.fails("projects.delete", old) == "conflict"
        client.ok("projects.set_active", ref)
        assert client.fails("projects.set_active", {"id": "missing"}) == "not_found"
    with closing(Client(tmp_path)) as client:
        saved = client.ok("projects.list")
        assert saved["active_id"] == ref["id"] and saved["projects"][0] == renamed
        client.ok("projects.set_active", {})
        assert client.ok("projects.list")["active_id"] is None
        client.ok("projects.delete", {**ref, "expected": renamed})
        assert client.fails("projects.update", {**ref, "name": "Lost"}) == "not_found"
        assert client.fails("projects.add_folder", {**ref, "path": str(tmp_path)}) == "not_found"


def test_project_pages_survive_new_arrivals_and_keep_pins_and_archives_separate(tmp_path: Path) -> None:
    with closing(Client(tmp_path)) as client:
        pid = client.ok("projects.create", {"name": "Launch"})["id"]
        empty = client.ok("projects.create", {"name": "Empty"})["id"]

        def seed(conn: sqlite3.Connection) -> None:
            conn.executemany("INSERT INTO sessions(id,source,started_at,project_id,pinned,archived,hidden)"
                             " VALUES(?,?,1,?,?,?,?)", [
                                 ("a", "desktop", pid, 0, 0, 0), ("b", "desktop", pid, 0, 0, 0),
                                 ("c", "desktop", pid, 0, 0, 0), ("pin", "desktop", pid, 1, 0, 0),
                                 ("old", "desktop", pid, 1, 1, 0), ("hidden", "desktop", pid, 0, 0, 1),
                                 ("worker", "subagent", pid, 0, 0, 0)])

        with closing(open_state(tmp_path)) as db:
            db.write(seed)
        archived = {"include_archived": True}
        for scope, count in [({}, 3), (archived, 4)]:
            rows = client.ok("projects.counts", scope)["counts"]
            assert {row["id"]: row["count"] for row in rows} == {pid: count, empty: 0}
        page = client.ok("projects.sessions", {"id": pid, "limit": 2})
        assert [row["id"] for row in page["sessions"]] == ["c", "b"]
        assert page["next"]
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: c.execute("INSERT INTO sessions(id,source,started_at,project_id)"
                                         " VALUES('new','desktop',3,?)", (pid,)))
        rest = {"id": pid, "before": page["next"]}
        last = client.ok("projects.sessions", rest)
        assert [row["id"] for row in last["sessions"]] == ["a"]
        assert last["next"] is None
        assert client.fails("projects.sessions", {**rest, "id": empty}) == "invalid_params"
        assert client.fails("projects.sessions", {**rest, **archived}) == "invalid_params"
        assert client.fails("projects.sessions", {"id": pid, "limit": 0}) == "invalid_params"
        assert client.fails("projects.sessions", {"id": "missing"}) == "not_found"
        all_rows = client.ok("projects.sessions", {"id": pid, **archived})["sessions"]
        assert [row["id"] for row in all_rows] == ["new", "old", "c", "b", "a"]


def test_project_pages_exclude_current_routine_runs_without_hiding_their_branches(tmp_path: Path) -> None:
    with closing(Client(tmp_path)) as client:
        pid = client.ok("projects.create", {"name": "Review"})["id"]
        with closing(open_state(tmp_path)) as db:
            db.write(lambda conn: conn.executemany(
                "INSERT INTO sessions(id,source,started_at,project_id,pinned,archived,ended_at) VALUES(?,?,?,?,?,?,5)",
                [("regular", "desktop", 1, pid, 0, 0), ("run", "cron", 2, pid, 0, 0),
                 ("starred", "cron", 3, pid, 1, 0), ("saved", "cron", 4, pid, 0, 1)]))
        branch = client.ok("sessions.branch", {"session": "run", "request": "fork", "new_session": "copy"})["id"]
        for scope, expected in [({}, [branch, "regular"]), ({"include_archived": True}, [branch, "saved", "regular"])]:
            counts = client.ok("projects.counts", scope)["counts"]
            assert counts == [{"id": pid, "count": len(expected)}]
            page = client.ok("projects.sessions", {"id": pid, **scope})
            assert [row["id"] for row in page["sessions"]] == expected


def test_project_membership_uses_the_latest_segment_and_offline_folders(tmp_path: Path) -> None:
    work = tmp_path / "work"
    nested = work / "app"
    nested.mkdir(parents=True)
    with closing(Client(tmp_path)) as client:
        outer = client.ok("projects.create", {"name": "Work", "folder": str(work)})["id"]
        inner = client.ok("projects.create", {"name": "App", "folder": str(nested)})["id"]
        work.rename(tmp_path / "offline")

        def seed(conn: sqlite3.Connection) -> None:
            _chat(conn)
            conn.execute("UPDATE sessions SET project_id = ? WHERE id = 'continued'", (outer,))
            conn.executemany("INSERT INTO sessions(id,source,started_at,parent_session_id,cwd,project_id)"
                             " VALUES(?,'desktop',6,?,?,?)", [
                                 ("fork", "continued", None, None), ("child", "fork", None, None),
                                 ("nested", "continued", str(nested / "src"), None),
                                 ("sibling", None, str(work / "apple"), None),
                                 ("detached", "continued", str(nested), ""),
                                 ("missing", "continued", str(nested), "deleted")])

        with closing(open_state(tmp_path)) as db:
            db.write(seed)
        for pid, expected in [(outer, {"original1", "fork", "child", "sibling"}), (inner, {"nested"})]:
            rows = client.ok("projects.sessions", {"id": pid})["sessions"]
            assert {row["id"] for row in rows} == expected
        client.ok("sessions.update", {**TIP, "pinned": True})
        counts = client.ok("projects.counts")["counts"]
        assert {row["id"]: row["count"] for row in counts} == {outer: 3, inner: 1}


def test_export_keeps_the_complete_display_history_without_replay_metadata(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        _chat(conn)
        for i in range(500):
            insert_message(conn, "continued", MessageRecord("user", f"test {i}", 5 + i), None)
        insert_message(conn, "continued", MessageRecord("assistant", "π", 506, reasoning="thought",
                       api_content="private scaffolding", tool_calls=({"id": "ref", "function": {"name": "clock",
                       "arguments": "{}"}},)), None)
        insert_message(conn, "continued", MessageRecord("tool", "12:00", 507, tool_name="clock",
                                                       tool_call_id="ref"), None)

    with closing(open_state(tmp_path)) as db:
        db.write(seed)
    with closing(Client(tmp_path)) as client:
        export = client.ok("sessions.export", {**TIP, "format": "json"})
        assert export["filename"] == "a-b-c-original.json"
        assert export["mime"] == "application/json"
        assert "private scaffolding" not in export["content"]
        doc = json.loads(export["content"])
        assert datetime.fromisoformat(doc["exported_at"]).tzinfo is not None
        assert doc["session_id"] == doc["session"]["id"] == ROOT["session"]
        assert doc["title"] == doc["session"]["title"]
        rows = doc["messages"]
        assert doc["message_count"] == len(rows) == 504
        assert [row["content"] for row in rows[:3]] == ["start here", "reply", "test 0"]
        assert [row["content"] for row in rows[-3:]] == ["test 499", "π", "12:00"]
        assert rows[-2]["reasoning"] == "thought"
        assert rows[-2]["tool_calls"][0]["id"] == rows[-1]["tool_call_id"] == "ref"
        assert rows[-1]["parts"][0]["kind"] == "tool_result"
        md = client.ok("sessions.export", ROOT)
        assert md["filename"] == "a-b-c-original.md"
        assert "**User:** start here" in md["content"] and "12:00" in md["content"]


def test_read_receipt_only_acknowledges_the_reply_visible_to_the_window(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    with closing(Client(tmp_path)) as client:
        previous = client.ok("sessions.messages", ROOT)["messages"][-1]["id"]
        read = {**ROOT, "unread": False, "seen_through": previous}
        assert client.fails("sessions.update", {**read, "unread": True}) == "invalid_params"
        assert not client.ok("sessions.update", read)["unread"]
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: insert_message(c, "continued", MessageRecord(
                "assistant", "later", time.time(), uid="late"), None))
        assert client.ok("sessions.update", read)["unread"]
        assert not client.ok("sessions.update", {**read, **TIP, "seen_through": "late"})["unread"]
        client.ok("sessions.update", {**ROOT, "unread": True})
        assert client.ok("sessions.update", {**read, "seen_through": "unknown"})["unread"]


def test_another_window_holds_the_conversation_during_delete(tmp_path: Path) -> None:
    from hermes.rpc.live.busy import SessionLeases
    from hermes.rpc.types import SessionId

    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    with closing(Client(tmp_path)) as client:
        held = SessionLeases(tmp_path).take(SessionId(ROOT["session"]))
        assert held is not None
        try:
            assert client.fails("sessions.delete", TIP) == "busy"
            assert client.ok("sessions.get", ROOT)["message_count"] == 2
        finally:
            held.release()
        assert client.ok("sessions.delete", TIP) == {"deleted": True}
        assert client.fails("sessions.get", ROOT) == "not_found"
        assert client.ok("sessions.delete", ROOT) == {"deleted": False}


def test_branch_parent_is_the_listed_root_but_new_is_not_a_fork(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        _chat(conn)
        conn.execute("INSERT INTO sessions(id,source,started_at,parent_session_id,model_config)"
                     " VALUES('fresh','desktop',5,'continued',?)", (json.dumps({"_reset_from": "continued"}),))
        insert_message(conn, "fresh", MessageRecord("user", "new chat", 6), None)

    with closing(open_state(tmp_path)) as db:
        db.write(seed)
    with closing(Client(tmp_path)) as client:
        branch = client.ok("sessions.branch", {**TIP, "request": "fork", "new_session": "copy"})
        assert branch["parent"] == ROOT["session"]
        nested = client.ok("sessions.branch", {"session": "copy", "request": "again", "new_session": "nested"})
        assert nested["parent"] == "copy"
        parents = {row["id"]: row["parent"] for row in client.ok("sessions.list")["sessions"]}
        assert parents == {"original1": None, "fresh": None, "copy": "original1", "nested": "copy"}


def test_branch_refuses_a_taken_name_and_never_inherits_a_schedule(tmp_path: Path) -> None:
    def seed(conn: sqlite3.Connection) -> None:
        _chat(conn)
        conn.execute("INSERT INTO sessions(id,source,started_at,model_config,cwd,tool_names)"
                     " VALUES('scheduled','cron',1,?,?,'scheduled tools')",
                     (json.dumps({"cron_inbox": {"job_id": "job"}}), str(tmp_path)))
        insert_message(conn, "scheduled", MessageRecord("user", "review", 2), None)

    with closing(open_state(tmp_path)) as db:
        db.write(seed)
    request = {"session": "scheduled", "new_session": "copy", "request": "fork"}
    with closing(Client(tmp_path)) as client:
        assert client.fails("sessions.branch", request) == "busy"
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: c.execute("UPDATE sessions SET ended_at = 3 WHERE id = 'scheduled'"))
        taken = client.ok("sessions.get", ROOT)["title"]
        assert client.fails("sessions.branch", {**request, "title": taken}) == "conflict"
        assert client.fails("sessions.get", {"session": "copy"}) == "not_found"
        child = client.ok("sessions.branch", request)
        assert child["source"] == "desktop" and child["cwd"] == str(tmp_path)
        assert child["id"] == "copy" and child["title"] == "branch"
        assert client.ok("sessions.branch", request) == child
    with closing(open_state(tmp_path)) as db:
        config, tools = db.read(lambda c: c.execute(
            "SELECT model_config,tool_names FROM sessions WHERE id = 'copy'").fetchone())
        boundary = db.read(lambda c: c.execute(
            "SELECT MAX(id) FROM messages WHERE session_id = 'copy'").fetchone()[0])
        assert json.loads(config) == {"_branched_from": "scheduled", "_fork_after_row_id": boundary} and tools is None


def test_uploads_survive_a_fork_and_preflight_before_an_edit(tmp_path: Path) -> None:
    from hermes.agent.conversation import codec, wire
    from hermes.agent.conversation.parts import Image, Kept, Upload, UserMessage

    with closing(Client(tmp_path)) as client:
        staged = client.ok("attachments.put", {"name": "square.png", "mime": "image/png", "data": "YQ=="})
    upload = Upload(staged["id"], staged["name"], staged["mime"])
    image = tmp_path / "attachments" / upload.id / upload.name
    message = UserMessage.typed("Which shape?", uploads=(upload,)).plus(
        Image(Kept(image, upload.mime), None, shown_as=f"@image:{image}"))
    original = wire.stored(message)
    metadata = codec.encode(message, original)
    assert metadata
    assert codec.decode(metadata, original.content, original.api_content) == message

    def seed(conn: sqlite3.Connection) -> None:
        _chat(conn)
        insert_message(conn, "continued", MessageRecord("user", original.content, 6, uid="photo",
                       api_content=original.api_content, display_metadata=metadata), None)
        insert_message(conn, "continued", MessageRecord("assistant", "a square", 7), None)

    with closing(open_state(tmp_path)) as db:
        db.write(seed)
    with closing(Client(tmp_path)) as client:
        request = {**ROOT, "request": "fork", "new_session": "copy"}
        expected = [{"kind": "text", "text": "Which shape?"},
                    {"kind": "attachment", "name": upload.name, "attachment": upload.id, "mime": upload.mime}]
        assert client.ok("sessions.messages", ROOT)["messages"][-2]["parts"] == expected
        client.ok("sessions.branch", request)
        rows = client.ok("sessions.messages", {"session": "copy"})["messages"]
        assert rows[-2]["parts"] == expected
        image.write_bytes(b"!")
        refused = client.call("sessions.rewind", {"session": "copy", "through": rows[-2]["id"]})
        assert refused["error"]["data"]["kind"] == "not_found"
        assert client.ok("sessions.messages", {"session": "copy"})["messages"] == rows
        image.write_bytes(b"a")
        image.rename(tmp_path / "gone")
        refused = client.call("sessions.rewind", {"session": "copy", "through": rows[-2]["id"]})
        assert refused["error"]["data"]["kind"] == "not_found"
        assert "square.png" in refused["error"]["message"]
        assert client.ok("sessions.messages", {"session": "copy"})["messages"] == rows
        with closing(open_state(tmp_path)) as db:
            db.write(lambda c: c.execute("UPDATE messages SET content='changed' WHERE message_uid='photo'"))
        assert client.ok("sessions.messages", ROOT)["messages"][-2]["parts"] == [{"kind": "text", "text": "changed"}]


def test_edits_before_compaction_say_why_the_original_cannot_be_replaced(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    with closing(Client(tmp_path)) as client:
        rows = client.ok("sessions.messages", ROOT)["messages"]
        reply = client.call("sessions.rewind", {**ROOT, "through": rows[0]["id"]})
        assert reply["error"]["data"]["kind"] == "conflict"
        assert "summarized" in reply["error"]["message"]
        assert client.ok("sessions.messages", ROOT)["messages"] == rows


def test_sidebar_reads_other_profiles_without_starting_or_mutating_them(tmp_path: Path) -> None:
    from hermes.store.projects import NewProject, open_projects, slug_from_name

    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "scout"})
        peer = tmp_path / "profiles" / "scout"
        scope = {"profile": "scout"}
        before = set(peer.iterdir())
        for method, key in [("sessions.list", "sessions"), ("sessions.query", "rows"),
                            ("projects.list", "projects"), ("projects.counts", "counts")]:
            assert client.ok(method, scope)[key] == []
            assert client.fails(method, {"profile": "missing"}) == "not_found"
            assert client.fails(method, {"profile": "../other"}) == "invalid_params"
        assert client.ok("bots.activity", scope)["session"] is None
        assert set(peer.iterdir()) == before
        with closing(open_projects(peer)) as projects:
            pid = projects.create(NewProject("Plan", slug_from_name("Plan"), (), None))
        with closing(open_state(peer)) as db:
            db.write(_chat)
            db.write(lambda c: c.execute("UPDATE sessions SET project_id = ?", (pid,)))
        before_data = {path: path.read_bytes() for path in peer.glob("*.db")}
        assert not client.ok("sessions.list")["sessions"]
        assert client.ok("sessions.list", scope)["sessions"][0]["id"] == "original1"
        hit = client.ok("sessions.query", {**scope, "text": "reply"})["rows"][0]
        assert hit["session"]["id"] == "original1" and not hit["live"]
        assert client.ok("projects.list", scope)["projects"][0]["id"] == pid
        assert client.ok("projects.counts", scope)["counts"] == [{"id": pid, "count": 1}]
        page = client.ok("projects.sessions", {**scope, "id": pid})
        assert page["sessions"][0]["id"] == "original1"
        assert client.ok("bots.activity", scope)["session"] == "original1"
        assert not (peer / "rpc").exists()
        assert {path: path.read_bytes() for path in peer.glob("*.db")} == before_data
        client.ok("profiles.rename", {"name": "scout", "to": "ranger"})
        assert client.fails("sessions.list", scope) == "not_found"
        assert client.ok("sessions.list", {"profile": "ranger"})["sessions"][0]["id"] == "original1"


def test_sidebar_reads_an_incomplete_project_store_without_migrating_it(tmp_path: Path) -> None:
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "scout"})
        peer = tmp_path / "profiles" / "scout"
        path = peer / "projects.db"
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE projects (id TEXT PRIMARY KEY, slug TEXT, name TEXT, created_at INTEGER);
                INSERT INTO projects VALUES ('p1', 'plan', 'Plan', 1);
                CREATE TABLE project_meta (key TEXT PRIMARY KEY, value TEXT);
                INSERT INTO project_meta VALUES ('active_id', 'p1');
            """)
        before = path.read_bytes()
        scope = {"profile": "scout"}
        result = client.ok("projects.list", scope)
        assert [(p["name"], p["archived"], p["folders"]) for p in result["projects"]] == [("Plan", False, [])]
        assert result["active_id"] == "p1"
        assert client.ok("projects.counts", scope)["counts"] == [{"id": "p1", "count": 0}]
        assert client.ok("projects.sessions", {**scope, "id": "p1"})["sessions"] == []
        assert path.read_bytes() == before
        assert not (peer / "state.db").exists()


def test_branch_row_keeps_the_first_new_prompt_and_explicit_title_after_restart(tmp_path: Path) -> None:
    with closing(open_state(tmp_path)) as db:
        db.write(_chat)
    fork = {"session": "alternative"}
    with closing(Client(tmp_path)) as client:
        child = client.ok("sessions.branch", {**TIP, "request": "fork", "new_session": fork["session"]})
        assert child["first_branch_message"] is None and child["title_source"] == "derived"
    with closing(open_state(tmp_path)) as db:
        store = SessionStore(db)
        store.append(fork["session"], MessageRecord("user", "Branch opening", 5))
        store.append(fork["session"], MessageRecord("user", "Branch followup", 6))
    with closing(Client(tmp_path)) as client:
        row = client.ok("sessions.get", fork)
        assert row["first_branch_message"] == "Branch opening"
        assert row["title"] == child["title"] and row["preview"] == "start here"
        client.ok("sessions.update", {**fork, "title": "Branch #4"})
    with closing(Client(tmp_path)) as client:
        rows = {r["id"]: r for r in client.ok("sessions.list")["sessions"]}
        assert rows["alternative"]["title_source"] == "user"
        assert rows["alternative"]["title"] == "Branch #4"
        assert rows["alternative"]["first_branch_message"] == "Branch opening"
        assert rows["original1"]["first_branch_message"] is None
