"""Real logs and RPC processes. Originals and other profiles stay untouched."""

import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.agent.conversation import rows
from hermes.agent.conversation.foreign import MAX_LOG_BYTES, discover
from hermes.store import SessionStore, open_state
from hermes.store.foreign import import_history

LIST = "sessions.foreign.list"
PREVIEW = "sessions.foreign.preview"
IMPORT = "sessions.foreign.import"


@pytest.fixture(autouse=True)
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    (tmp_path / ".hermes").mkdir()


def claude(folder: Path) -> Path:
    project = folder / "claude-home/projects/one"
    project.mkdir(parents=True)
    path = project / "source.jsonl"
    turns = [
        ("user", " \n"),
        ("user", "# Files mentioned by the user:\nplan.md\n\n## My request:\nFind the noise"),
        ("assistant", [{"type": "text", "text": "Checking."}, {"type": "tool_use", "name": "Bash"}]),
        ("user", [{"type": "tool_result", "content": "sensitive output"}]),
        ("assistant", "Quieter now."),
        ("user", "<system-reminder>hidden context"),
        ("user", "Thanks"),
    ]
    records: list[dict[str, object]] = [{"type": role, "sessionId": "id-01", "cwd": str(folder),
                "message": {"role": role, "content": content}} for role, content in turns]
    records.append({"type": "user", "isSidechain": True, "message": {"role": "user", "content": "secret"}})
    path.write_text("broken\n" + "\n".join(map(json.dumps, records)), encoding="utf-8-sig")
    return path


def codex(folder: Path, *, name: str = "01", turns: int = 1) -> Path:
    day = folder / "codex-home/sessions/2026/01/02"
    day.mkdir(parents=True, exist_ok=True)
    path = day / f"rollout-{name}.jsonl"
    with path.open("w", encoding="utf-8-sig") as log:
        print(json.dumps({"type": "session_meta", "payload": {"id": name, "cwd": str(folder / "gone")}}), file=log)
        for i in range(turns):
            for role, text in [("developer", "secret"), ("user", "<environment_context>machine"),
                               ("user", f"Question {i}"), ("assistant", "Worked.")]:
                print(json.dumps({"type": "response_item",
                                  "payload": {"type": "message", "role": role,
                                              "content": [{"type": "input_text", "text": text}]}}), file=log)
            for kind in ("function_call", "function_call_output", "reasoning"):
                print(json.dumps({"type": "response_item",
                                  "payload": {"type": kind, "name": "shell", "output": "secret"}}), file=log)
    return path


def test_preview_import_search_concurrent_reopen_and_profile_isolation(tmp_path: Path) -> None:
    path = claude(tmp_path)
    original = path.read_bytes()
    home = tmp_path / ".hermes"
    with closing(Client(home)) as first, closing(Client(home)) as second:
        first.ok("session.follow", {"session": None})
        second.ok("session.follow", {"session": None})
        page = first.ok(LIST)
        session, = page["sessions"]
        assert session["title"] == "Find the noise" and session["turn_count"] == 3
        assert "source.jsonl" not in str(page)
        ref = {"handle": session["handle"]}
        preview = first.ok(PREVIEW, ref)
        assert preview == {"total": 3, "truncated": False, "already_imported": None, "messages": [
            {"role": "user", "content": "# Files mentioned by the user:\nplan.md\n\n## My request:\nFind the noise"},
            {"role": "assistant", "content": "Checking.\n\n[ran tool: Bash]\n\nQuieter now."},
            {"role": "user", "content": "Thanks"}]}
        assert first.ok("sessions.list")["sessions"] == []
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(lambda client: client.ok(IMPORT, ref), (first, second))
        assert a["session"] == b["session"]
        assert a["already_imported"] != b["already_imported"]
        sid = a["session"]
        for client in (first, second):
            client.ok("ping")
        assert [event["session"] for client in (first, second) for event in client.events
                if event["kind"] == "sessions.changed" and event["change"] == "created"] == [sid]
    assert path.read_bytes() == original
    path.rename(path.with_name("moved.jsonl"))
    with closing(Client(home)) as reopened:
        assert reopened.fails(PREVIEW, ref) == "not_found"
        moved = {"handle": reopened.ok(LIST)["sessions"][0]["handle"]}
        assert reopened.ok(PREVIEW, moved)["already_imported"] == sid
        assert reopened.ok(IMPORT, moved) == {"session": sid, "already_imported": True}
        hit, = reopened.ok("sessions.query", {"text": "Quieter"})["rows"]
        assert hit["session"]["id"] == sid
        assert hit["session"]["cwd"] == str(tmp_path)
        assert hit["session"]["source"] == "claude-code"
        assert hit["session"]["message_count"] == 3
        messages = reopened.ok("sessions.messages", {"session": sid})["messages"]
        assert [row["parts"][0]["text"] for row in messages] == [row["content"] for row in preview["messages"]]
    other = home / "profiles/two"
    other.mkdir(parents=True)
    with closing(Client(other)) as separate:
        assert separate.ok(PREVIEW, moved)["already_imported"] is None
        assert separate.ok(IMPORT, moved)["session"] != sid


def test_unreadable_pages_preview_limit_and_confined_handles(tmp_path: Path) -> None:
    good = codex(tmp_path, turns=23)
    empty = good.with_name("rollout-empty.jsonl")
    empty.touch()
    huge = good.with_name("rollout-oversize.jsonl")
    with huge.open("wb") as file:
        file.truncate(MAX_LOG_BYTES + 1)
    for index, path in enumerate([good, empty, huge], start=1):
        os.utime(path, (index, index))
    outside = tmp_path / "outside.jsonl"
    outside.write_bytes(good.read_bytes())
    if os.name != "nt":
        good.with_name("rollout-link.jsonl").symlink_to(outside)
    with closing(Client(tmp_path / ".hermes")) as client:
        assert client.fails(PREVIEW, {"handle": str(outside)}) == "invalid_params"
        assert client.fails(IMPORT, {"handle": "0" * 64}) == "not_found"
        assert client.fails(LIST, {"limit": 51}) == "invalid_params"
        page = client.ok(LIST, {"source": "codex", "limit": 2})
        assert page["sessions"] == [] and page["unreadable"] == 2 and page["next"]
        assert client.fails(LIST, {"after": page["next"]}) == "invalid_params"
        huge.unlink()
        final = client.ok(LIST, {"source": "codex", "after": page["next"]})
        assert final["next"] is None
        item, = final["sessions"]
        ref = {"handle": item["handle"]}
        preview = client.ok(PREVIEW, ref)
        assert preview["truncated"] and preview["total"] == 46
        assert len(preview["messages"]) == 40 and preview["messages"][0]["content"] == "Question 3"
        assert preview["messages"][-1]["content"] == "Worked.\n\n[ran tool: shell]"
        assert "secret" not in str(preview)
        sid = client.ok(IMPORT, ref)["session"]
        header = client.ok("sessions.get", {"session": sid})
        assert header["message_count"] == 46 and header["cwd"] is None
        good.write_text("garbage")
        assert client.fails(IMPORT, ref) == "conflict"


def test_import_rollback_and_typed_user_text(tmp_path: Path) -> None:
    path = claude(tmp_path)
    path.write_text(json.dumps({"type": "user", "message": {"role": "user",
                                                           "content": "[SYSTEM] This is really a person."}}))
    log, = discover("claude", os.environ)
    chat = log.read()
    with closing(open_state(tmp_path / ".hermes")) as db:
        db.write(lambda conn: conn.execute("CREATE TRIGGER fail AFTER INSERT ON messages"
                                           " BEGIN SELECT RAISE(ABORT, 'test rollback'); END"))
        with pytest.raises(sqlite3.IntegrityError, match="test rollback"):
            import_history(db, messages=chat.records(), profile="default", title=chat.title,
                           cwd=None, origin=chat.origin)
        assert not db.read(lambda conn: conn.execute("SELECT 1 FROM sessions").fetchone())
        db.write(lambda conn: conn.execute("DROP TRIGGER fail"))
        result = import_history(db, messages=chat.records(), profile="default", title=chat.title,
                                cwd=None, origin=chat.origin)
        stored = SessionStore(db).load(result.session)
        assert stored is not None
        assert rows.user(stored.messages[0]).user_typed


def test_cli_path_picker_and_duplicate_title(tmp_path: Path) -> None:
    path = codex(tmp_path)
    home = tmp_path / ".hermes"
    env = dict(os.environ, HERMES_HOME=str(home))

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-c", "from hermes.cli.entry import main; raise SystemExit(main())",
                               "sessions", "import", *args],
                              input="", capture_output=True, text=True, env=env, cwd=tmp_path, timeout=15)

    failed = run(str(tmp_path / "missing"))
    assert failed.returncode == 1 and "file not found" in failed.stdout
    picker = run("--from", "codex")
    assert picker.returncode == 1 and "Question 0" in picker.stdout and "Non-interactive" in picker.stdout
    assert not (home / "state.db").exists()
    for args in ((str(path),), ("--from", "codex", str(path))):
        imported = run(*args)
        assert imported.returncode == 0, imported
        assert "Continue it with:  hermes --resume " in imported.stdout
    with closing(sqlite3.connect(home / "state.db")) as conn:
        assert conn.execute("SELECT title, source, message_count FROM sessions ORDER BY rowid").fetchall() == [
            ("Imported from Codex CLI: Question 0", "cli", 2), (None, "cli", 2)]
