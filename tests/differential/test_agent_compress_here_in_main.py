"""`/compress here [N]` commits: the rows before the last N exchanges become the summary, those exchanges stay
verbatim after it, a resumed conversation reads the same rows, and `main` opens the home and reads them too.

A real `Session` against the scripted provider (its summary short, the questions short and the answers long, so the
compaction shrinks the chat), on a conversation of 24 exchanges stored as `main` stores them.
"""

import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.test_agent_compaction_vs_main import MAIN_PYTHON
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home
from hermes.store.sessions import open_state

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

KEY = "20260101_090000_c0ffee"
SUMMARY = "## Goal\nKeep the release notes current.\n\n## Active Task\nAnswer the latest question."
WORDS = ["release", "notes", "deploy", "sqlite", "window", "summary", "parser", "cache", "branch", "review"]

READ = """
import json, sys
from hermes_state import SessionDB
db = SessionDB()
print(json.dumps([[m["role"], m["content"]] for m in db.get_messages(sys.argv[1])]))
"""


def _stored(home: Path, exchanges: int) -> list[tuple[str, str]]:
    open_state(home).close()
    rows = []
    for n in range(exchanges):
        rows.append(("user", f"Question {n}: what changed in {WORDS[n % 10]}?"))
        rows.append(("assistant", f"Answer {n}: " + " ".join(WORDS[(n + k + 3) % 10] for k in range(400))))
    now = time.time() - 3600
    conn = sqlite3.connect(home / "state.db")
    with conn:
        conn.execute("INSERT INTO sessions (id, source, model, started_at, message_count) VALUES (?, 'cli', "
                     "'fake-model', ?, ?)", (KEY, now, len(rows)))
        conn.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                         [(KEY, role, text, now + i) for i, (role, text) in enumerate(rows)])
    conn.close()
    return rows


def test_compress_here_keeps_the_last_exchanges_verbatim_and_main_reads_the_result(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    server = fake_provider.serve([], tmp_path / "requests.jsonl", SUMMARY)
    # a 20,000-token window keeps the verbatim tail the compaction protects inside the head short
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n  context_length: 20000\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                      "auxiliary:\n  background_review:\n    enabled: false\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    rows = _stored(home, 24)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
    try:
        with Session.resume(Home.at(home), KEY, environ=environ, options=SessionOptions()) as session:
            report = session.compact(keep=10)
            after = session.transcript.messages
        with Session.resume(Home.at(home), KEY, environ=environ, options=SessionOptions()) as again:
            resumed = again.transcript.messages
    finally:
        server.shutdown()
        server.server_close()
    assert report.outcome == "compacted" and report.rows_before == 48 and report.rows_after < 48
    # the last ten exchanges verbatim: more than the compaction alone keeps in this window
    assert [(r["role"], r["content"]) for r in after[-20:]] == rows[-20:]
    assert not any(row[1] in str(r.get("content")) for r in after[:-20] for row in rows[-20:])
    assert resumed == after
    env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(tmp_path), HERMES_HOME=str(home), TZ="UTC")
    env.pop("PYTHONPATH", None)
    script = tmp_path / "read_main.py"
    script.write_text(READ)
    done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(script), KEY], env=env, capture_output=True,
                          text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert [tuple(r) for r in seen[-20:]] == rows[-20:] and len(seen) == len(after)
