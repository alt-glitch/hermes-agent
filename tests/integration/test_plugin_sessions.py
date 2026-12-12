"""A launcher chooses visible chats by the profile's actual title, surface and workspace."""

import json
from pathlib import Path

from tests.integration.test_plugins_tern import hermes

from hermes.plugins.runtime.sessions import StoredSessions
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


def _seed(home: Path, work: Path) -> None:
    store = SessionStore(open_state(home))
    try:
        for idx, (source, folder) in enumerate((("cli", work / "sub"), ("tui", work.parent), ("local", work))):
            session = SessionRecord(id=f"chat-{idx}", source=source, model="m", started_at=1000.0 + idx,
                                    cwd=str(folder), profile_name="default", user_id=None, system_prompt="",
                                    tool_surface="[]", billing_provider="custom", billing_base_url="http://localhost")
            store.create(session, MessageRecord(role="user", content="hello", timestamp=1000.0 + idx))
        store.rename("chat-0", "My titled conversation")
        store.db.write(lambda conn: conn.execute("UPDATE sessions SET created_source='desktop' WHERE id='chat-2'"))
    finally:
        store.db.close()


def test_continue_prefers_this_git_checkout_and_resume_uses_the_conversation_title(tmp_path: Path) -> None:
    home, work = tmp_path / "home", tmp_path / "repo"
    home.mkdir()
    work.mkdir()
    (work / ".git").mkdir()
    (work / "sub").mkdir()
    _seed(home, work)
    sessions = StoredSessions(home)
    facts = sessions.get("chat-0")
    assert facts and facts.title == "My titled conversation"
    assert sessions.resolve(facts.title) == "chat-0"
    assert sessions.latest(("cli",), workspace=work) == "chat-0"
    assert sessions.latest(("tui",), workspace=work) is None
    assert sessions.latest(("tui",)) == "chat-1"

    installed = hermes(home, "plugins", "install", "hermes-tern", "--enable", cwd=work)
    assert installed.returncode == 0, installed.stderr + installed.stdout
    # Capture exactly what the launcher hands the Node process. The real SDK has its own PTY test.
    entry = home / "plugins/hermes-tern/frontend/dist/entry.js"
    entry.write_text("console.log(process.env.HERMES_TERN_LAUNCH)\n")
    for flags in (("-c",), ("-r", facts.title), ("-c", facts.title)):
        done = hermes(home, "tern", *flags, cwd=work)
        assert done.returncode == 0, done.stderr
        spec = json.loads(done.stdout.splitlines()[0])
        assert spec["resume"] == "chat-0" and Path(spec["cwd"]) == work / "sub"
