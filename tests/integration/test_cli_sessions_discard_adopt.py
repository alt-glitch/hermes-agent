"""`hermes sessions discard` acknowledges a session's lost turns; `hermes sessions adopt` says nothing needs adopting.

A turn whose process died leaves its input `unknown` in the admissions ledger. `discard` (main's words and exit codes,
`hermes_cli/sessions_discard.py`) finds the session by id or title, refuses without `--yes` on a non-interactive
stdin (exit 2), names an `--admission` that is not one of the session's lost turns (exit 1), acknowledges the
chosen ones (the record becomes terminal, the transcript is untouched, nothing is replayed) and says when there is
nothing to discard. `adopt` changes nothing and says why (this version keeps no gateway ownership receipts).
"""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from tests.e2e import fake_provider

from hermes.agent import Session
from hermes.core.home import Home
from hermes.store.admissions import Admissions, Intent
from hermes.store.sessions import open_state

NEW = Path(sys.executable).with_name("hermes")


def _hermes(home: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"PATH": f"{NEW.parent}:/usr/bin:/bin", "HOME": str(home.parent), "HERMES_HOME": str(home),
           "NO_COLOR": "1", "TERM": "dumb"}
    return subprocess.run([str(NEW), *argv], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
                          timeout=120)


def _rows(home: Path) -> list[tuple[str, str, str | None]]:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return conn.execute("SELECT admission_id, status, outcome FROM session_admissions ORDER BY seq").fetchall()


def test_lost_turns_are_acknowledged_not_replayed(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    server = fake_provider.serve([{"text": "Hello."}, {"text": "Still here."}], tmp_path / "requests.jsonl",
                                 "Fake title")
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
        with Session.open(Home.at(home), environ=environ, cwd=tmp_path) as session:
            session.run_turn("hi")
            sid = session.id
        db = open_state(home)
        try:
            ledger = Admissions(db)
            lost = [ledger.begin(sid, f"req-{n}", Intent.QUEUE, {"text": f"lost {n}"}, epoch=1, generation=1)[0]
                    for n in range(2)]
            assert len(ledger.abandon_started(epoch=2)) == 2   # a later process found them started by a dead one
        finally:
            db.close()
        # Here a lost turn does not block its session (main's `chat --resume -q` exits 3 until it is discarded).
        resumed = _hermes(home, "chat", "-Q", "--resume", sid, "-q", "are you there?")
        assert resumed.returncode == 0 and "Still here." in resumed.stdout, resumed.stderr
    finally:
        server.shutdown()
        server.server_close()
    with closing(sqlite3.connect(home / "state.db")) as conn:
        messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        conn.execute("UPDATE sessions SET title = 'greeting' WHERE id = ?", (sid,))
        conn.commit()

    refused = _hermes(home, "sessions", "discard", sid)
    assert refused.returncode == 2
    assert refused.stderr.strip() == "Refusing to discard without confirmation on a non-interactive stdin; pass --yes."
    wrong = _hermes(home, "sessions", "discard", "greeting", "--admission", "nope", "--yes")
    assert wrong.returncode == 1 and wrong.stderr.strip() == \
        "Error: Not an unknown (lost) admission of this session: nope"
    one = _hermes(home, "sessions", "discard", "greeting", "--admission", lost[0].id, "--yes")
    assert (one.returncode, one.stdout) == (0, f"Discarded {lost[0].id}\n")
    rest = _hermes(home, "sessions", "discard", sid, "--yes")
    assert (rest.returncode, rest.stdout) == (0, f"Discarded {lost[1].id}\n")
    assert [row[1:] for row in _rows(home)] == [("terminal", "discarded")] * 2
    again = _hermes(home, "sessions", "discard", sid, "--yes")
    assert (again.returncode, again.stdout) == (0, f"Nothing to discard: session {sid} has no unknown admission.\n")
    missing = _hermes(home, "sessions", "discard", "no-such-chat", "--yes")
    assert missing.returncode == 1 and "No session found matching 'no-such-chat'" in missing.stderr
    with closing(sqlite3.connect(home / "state.db")) as conn:
        assert conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == messages   # nothing replayed

    before = (home / "state.db").read_bytes()
    adopted = _hermes(home, "sessions", "adopt", "--dry-run")
    assert adopted.returncode == 0 and "Nothing to adopt" in adopted.stdout and "1 chat(s) found" in adopted.stdout
    assert (home / "state.db").read_bytes() == before
