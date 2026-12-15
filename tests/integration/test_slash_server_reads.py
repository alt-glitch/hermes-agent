"""Slash commands on the server (`rpc.handlers.slash.ServerHost`, the terminal UI's, desktop's and chats'
host) over stored conversations it has not opened: reading one (`/status`, `/context`, `/usage`,
`/config`) leaves its row as stored (a cron run is not reopened, an ended conversation is not resumed),
and a change a cron run refuses (`/undo`, `/retry`, `/yolo`) is answered in words, not raised."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from hermes.core.home import Home
from hermes.core.i18n import Strings
from hermes.rpc import assembly
from hermes.rpc.handlers.slash import TABLE, RpcHost
from hermes.rpc.types import SessionId
from hermes.slash import dispatch
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


@pytest.fixture
def server(tmp_path: Path) -> Any:
    (tmp_path / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          "  base_url: http://127.0.0.1:9/v1\n")
    store = SessionStore(open_state(tmp_path))
    for session, source, cron in (("run", "cron", ("job1", "exec1")), ("old", "tui", None)):
        store.create(SessionRecord(id=session, source=source, model="fake-model", started_at=1.0, cwd=None,
                                   profile_name="default", user_id=None, system_prompt="sys", tool_surface="[]",
                                   billing_provider="custom", billing_base_url="http://127.0.0.1:9/v1", cron=cron),
                     MessageRecord(role="user", content="hello", timestamp=1.0))
        store.append(session, MessageRecord(role="assistant", content="hi", timestamp=2.0))
    store.end("old", "user_exit", 3.0)
    store.end("run", "cron_complete", 3.0)
    store.db.close()
    app = assembly.start(Home.at(tmp_path))
    yield app, tmp_path
    app.close()


def _rows(home: Path) -> dict[str, dict[str, object]]:
    with sqlite3.connect(home / "state.db") as conn:
        conn.row_factory = sqlite3.Row
        return {row["id"]: dict(row) for row in conn.execute("SELECT * FROM sessions")}


def _run(app: Any, home: Path, session: str, line: str) -> str:
    host = RpcHost(app.services, SessionId(session), {}, {}, Strings.for_profile(home, {}, {}))
    return dispatch(line, host, TABLE).plain()


@pytest.mark.parametrize("session", ["run", "old"])
def test_reading_a_stored_conversation_does_not_open_it(server: Any, session: str) -> None:
    app, home = server
    before = _rows(home)
    answers = {line: _run(app, home, session, line) for line in ("/status", "/context", "/usage", "/config")}
    assert answers["/status"].startswith("Hermes TUI Status\n\nSession ID: " + session)
    assert answers["/context"].startswith("Conversation: 2 messages")
    assert "Model:    fake-model" in answers["/config"]
    assert _rows(home) == before


def test_a_cron_run_refuses_changes_in_words(server: Any) -> None:
    app, home = server
    before = _rows(home)
    assert _run(app, home, "run", "/undo") == "This scheduled run is read-only."
    assert _run(app, home, "run", "/retry") == "This scheduled run is read-only."
    assert _run(app, home, "run", "/yolo") == "This scheduled run is read-only."
    assert _rows(home) == before


def test_a_queue_verb_is_not_sent_as_a_prompt(server: Any) -> None:
    """main's terminal UI grammar (`queueSlash.ts`): `/queue list` and `/q clear` manage the queue (empty for a
    conversation this server has not opened) instead of queueing the word for the model; nothing is stored."""
    app, home = server
    before = _rows(home)
    assert _run(app, home, "old", "/queue list").startswith("Queue is empty.  Usage: /queue <prompt> | ")
    assert _run(app, home, "old", "/q clear") == "Cleared 0 queued prompts."
    assert _rows(home) == before


def test_a_side_question_does_not_resume_an_ended_conversation(server: Any) -> None:
    """`/btw` answers beside the conversation and stores nothing: an ended one stays ended."""
    app, home = server
    before = _rows(home)
    assert _run(app, home, "old", "/btw what was that?") == "no active session for /btw"
    assert _run(app, home, "run", "/btw what was that?") == "no active session for /btw"
    app.services.live.join(timeout=60)
    assert _rows(home) == before
