"""A session whose messages are missing from `state.db` is refused, never continued without them.

A row counts its messages (`sessions.message_count`): every writer, this tree's and `main`'s, counts a row in with its
insert and recounts on an undo or a rewrite, and keeps the rows an undo or a compaction retires. So a file holding
fewer rows than the row counts lost them behind Hermes (restored from an older copy, edited, partly recovered).
`main` resumes such a session as if nothing were missing and sends the model what is left (harness invariant 19:
a deliberate difference, `REASONS.md`); this tree refuses with one plain message, sends nothing and changes nothing.
`main`'s own row-removing paths (undo, clearing a chat) and a conversation `main` simply wrote never refuse.
Skipped without `HERMES_MAIN`.
"""

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main, venv
from test_cli_repl_vs_main import stop_daemons
from tests.e2e import fake_provider
from tests.e2e.test_rpc_conversation import Peer
from tests.integration.test_rpc_settings import Client

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")

# main's own store, run in its interpreter: the undo of the last user turn, or clearing every row of the chat.
_MAIN_EDIT = """
import sys
from pathlib import Path
from persistence_assembly import open_persistence, profile_scope
from hermes_state import SessionDB
home, session, how = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
if how == "undo":
    handle = open_persistence(profile_scope(home=home))
    assert handle.messages.rewind_user_turn(session, 1).rewound_count > 0
    handle.close()
else:
    SessionDB(home / "state.db").clear_messages(session)
"""


def _run(side: str, home: Path, work: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    work.mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1",
           "TERM": "dumb", "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "new":
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home), PATH=f"{NEW.parent}:/usr/bin:/bin")
    else:  # "main" runs main's hermes; "main-python" its interpreter
        program = main_hermes() if side == "main" else venv() / "bin" / "python"
        command = [str(launcher()), str(program), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(work))
    try:
        return subprocess.run(command, capture_output=True, text=True, env=env, cwd=work,
                              stdin=subprocess.DEVNULL, timeout=300)
    finally:
        if side != "new":
            stop_daemons(home)


def _turns(log: Path) -> list[dict]:
    """The agent turns the provider was sent (titles and model probes carry no tools)."""
    return [r["body"] for r in fake_provider.requests(log) if r["body"].get("tools")]


def _rows(home: Path, session: str) -> tuple:
    """What the refusal must leave as it was: the session row and every message row of it."""
    with closing(sqlite3.connect(home / "state.db")) as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session,)).fetchone()
        messages = conn.execute("SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session,)).fetchall()
    return row, messages


def _counts(home: Path, session: str) -> tuple[int, int]:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return conn.execute("SELECT message_count, (SELECT COUNT(*) FROM messages WHERE session_id = s.id)"
                            " FROM sessions s WHERE id = ?", (session,)).fetchone()


def _copy(source: Path, home: Path) -> None:
    shutil.copytree(source, home, ignore=shutil.ignore_patterns("*.sock"))


def _remove_first(home: Path, session: str, count: int) -> None:
    """Rows taken out behind Hermes: the counters stay as every writer left them."""
    with closing(sqlite3.connect(home / "state.db")) as conn, conn:
        conn.execute("DELETE FROM messages WHERE id IN (SELECT id FROM messages WHERE session_id = ? ORDER BY id"
                     " LIMIT ?)", (session, count))


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory):
    base = tmp_path_factory.mktemp("history-missing")
    log = base / "requests.jsonl"
    server = fake_provider.serve([], log, "Fake title")  # every turn answers "done"
    try:
        yield base, log, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def written(served: tuple[Path, Path, int]) -> tuple[Path, str]:
    """Two turns `main` wrote: four rows, counted four."""
    base, _log, port = served
    home = base / "written" / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n", encoding="utf-8")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n", encoding="utf-8")
    work = base / "written" / "work"
    done = _run("main", home, work, ["chat", "-Q", "-q", "hello"])
    assert done.returncode == 0, done.stdout + done.stderr
    with closing(sqlite3.connect(home / "state.db")) as conn:
        (session,), = conn.execute("SELECT id FROM sessions").fetchall()
    done = _run("main", home, work, ["chat", "-Q", "--resume", session, "-q", "again"])
    assert done.returncode == 0, done.stdout + done.stderr
    assert _counts(home, session) == (4, 4)
    return home, session


@pytest.mark.parametrize("argv", [["chat", "-Q", "--resume", "{s}", "-q", "next"], ["-z", "next", "--resume", "{s}"]],
                         ids=["chat", "oneshot"])
def test_a_session_with_rows_removed_is_refused_where_main_continues_without_them(
        served: tuple[Path, Path, int], written: tuple[Path, str], tmp_path: Path, argv: list[str]) -> None:
    _base, log, _port = served
    source, session = written
    argv = [a.replace("{s}", session) for a in argv]
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        _copy(source, home)
        _remove_first(home, session, 2)
        before = _rows(home, session)
        sent = len(_turns(log))
        done = _run(side, home, source.parent / "work", argv)
        turns = _turns(log)[sent:]
        if side == "main":  # main's bug: it answers from the two rows left as if they were the whole chat
            assert done.returncode == 0, (done.stdout, done.stderr)
            (turn,) = turns
            assert [m["role"] for m in turn["messages"]] == ["system", "user", "assistant", "user"]
            continue
        assert done.returncode == 1, (done.stdout, done.stderr)
        assert turns == []
        assert f"Session {session} was not resumed: state.db holds 2 of its 4 messages" in done.stderr
        assert "hermes sessions recover --source" in done.stderr
        assert "Traceback" not in done.stderr
        assert _rows(home, session) == before


@pytest.mark.parametrize("how", ["undo", "clear"])
def test_after_mains_own_removals_the_session_resumes(served: tuple[Path, Path, int], written: tuple[Path, str],
                                                      tmp_path: Path, how: str) -> None:
    """`main`'s undo retires rows and recounts the active ones; clearing a chat deletes its rows and zeroes the count.
    Neither leaves fewer rows than counted, so this tree continues both."""
    _base, log, _port = served
    source, session = written
    home = tmp_path / "home"
    _copy(source, home)
    script = tmp_path / "edit.py"
    script.write_text(_MAIN_EDIT, encoding="utf-8")
    done = _run("main-python", home, source.parent / "work", [str(script), str(home), session, how])
    assert done.returncode == 0, done.stdout + done.stderr
    counted, present = _counts(home, session)
    assert counted <= present and counted == (2 if how == "undo" else 0)
    sent = len(_turns(log))
    done = _run("new", home, source.parent / "work", ["chat", "-Q", "--resume", session, "-q", "next"])
    assert done.returncode == 0, (done.stdout, done.stderr)
    (turn,) = _turns(log)[sent:]
    assert len(turn["messages"]) == (4 if how == "undo" else 2)  # system + what is active + the new user message


def test_the_copy_the_message_names_holds_the_rows(served: tuple[Path, Path, int], written: tuple[Path, str],
                                                   tmp_path: Path) -> None:
    """The way on the refusal names: `hermes sessions recover --source <copy>` reads a copy of state.db kept from
    before the rows went missing and rebuilds the session whole, without touching the live file; with the rebuilt
    file in place the conversation continues with all of its history."""
    _base, log, _port = served
    source, session = written
    home = tmp_path / "home"
    _copy(source, home)
    kept = home / "backups" / "state" / "state.db.before"
    kept.parent.mkdir(parents=True)
    with closing(sqlite3.connect(home / "state.db")) as live, closing(sqlite3.connect(kept)) as copy:
        live.backup(copy)
    _remove_first(home, session, 2)
    digest = hashlib.sha256((home / "state.db").read_bytes()).hexdigest()
    output = tmp_path / "recovered.db"
    done = _run("new", home, source.parent / "work", ["sessions", "recover", "--source", str(kept),
                                                     "--output", str(output)])
    assert done.returncode == 0, (done.stdout, done.stderr)
    with closing(sqlite3.connect(output)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session,)).fetchone() == (4,)
    assert hashlib.sha256((home / "state.db").read_bytes()).hexdigest() == digest
    for name in ("state.db", "state.db-wal", "state.db-shm"):
        (home / name).unlink(missing_ok=True)
    shutil.copy(output, home / "state.db")
    sent = len(_turns(log))
    done = _run("new", home, source.parent / "work", ["chat", "-Q", "--resume", session, "-q", "next"])
    assert done.returncode == 0, (done.stdout, done.stderr)
    (turn,) = _turns(log)[sent:]
    assert [m["role"] for m in turn["messages"]] == ["system", "user", "assistant", "user", "assistant", "user"]


def test_the_desktop_and_terminal_ui_are_told_and_nothing_runs(served: tuple[Path, Path, int],
                                                               written: tuple[Path, str], tmp_path: Path) -> None:
    """Over the wire (`session.info`, what a client asks before it shows and continues a chat): a conflict carrying
    the same words; no turn reaches the provider and the rows stay as they were."""
    _base, log, _port = served
    source, session = written
    home = tmp_path / "home"
    _copy(source, home)
    _remove_first(home, session, 2)
    before = _rows(home, session)
    sent = len(_turns(log))
    client = Client(home)
    try:
        reply = client.call("session.info", {"session": session})
    finally:
        client.close()
    assert "result" not in reply, reply
    assert f"Session {session} was not resumed: state.db holds 2 of its 4 messages" in reply["error"]["message"]
    assert _turns(log)[sent:] == []
    assert _rows(home, session) == before


def test_a_message_sent_to_it_fails_with_the_same_words(served: tuple[Path, Path, int], written: tuple[Path, str],
                                                       tmp_path: Path) -> None:
    """A message a client sends to such a session (`turn.send`) is admitted, and its turn ends `failed` with the
    refusal as its error; the provider is sent nothing and the rows stay as they were."""
    _base, log, _port = served
    source, session = written
    home = tmp_path / "home"
    _copy(source, home)
    _remove_first(home, session, 2)
    before = _rows(home, session)
    sent = len(_turns(log))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=home)
    assert proc.stdin is not None and proc.stdout is not None
    stdin, stdout = proc.stdin, proc.stdout

    def send(text: str) -> None:
        stdin.write(text.encode() + b"\n")
        stdin.flush()

    try:
        peer = Peer(send, lambda timeout: stdout.readline().decode())
        peer.call("hello", {"protocol": 1, "client": "test"})
        peer.call("session.follow", {"session": session})
        peer.call("turn.send", {"session": session, "request": "after-loss", "text": "next"})
        finished = peer.until("turn.finished")["event"]
    finally:
        stdin.close()
        proc.wait(timeout=30)
    assert finished["outcome"] == "failed"
    assert f"Session {session} was not resumed: state.db holds 2 of its 4 messages" in finished["error"]
    assert _turns(log)[sent:] == []
    assert _rows(home, session) == before
