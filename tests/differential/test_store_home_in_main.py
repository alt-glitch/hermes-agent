"""`main` opens, lists, searches, resumes and continues a home this tree wrote (the operator's rule: a user who
goes back to `main` keeps their history).

This tree writes, through its own sessions on the scripted provider: a chat that delegated a task to a child
and received the result, a chat compacted after five turns, and a scheduled job's run. Then `main` (through
`b.sh`, on the same home): `sessions list --all` prints what this tree prints; `sessions export` reads every
conversation; its full-text search finds the compacted chat's words; `chat --resume` continues the compacted
chat (sending its summary) and the delegating chat (sending the child's result); `chat --continue` continues
the newest chat; the job's run stays read-only (exit 1, nothing sent). Skipped without `HERMES_MAIN`.
"""

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from tests.differential import oneshot, routed_provider
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.agent import EndReason, Session, SessionOptions, local_chat
from hermes.core.home import Home
from hermes.core.ids import new_local_session_id

pytestmark = [requires_main, requires_baseline,
              pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")]

SUMMARY = "## Goal\nRead the zanzibar notes."
DELEGATE = {"tool_calls": [{"name": "delegate_task", "arguments": {
    "tasks": [{"goal": "Count the lines of notes.txt", "context": "notes.txt is in the cwd"}]}}]}
QUEUES = {
    "": [DELEGATE, {"text": "Dispatched."}, {"text": "The child says 3 lines."},
         *({"text": f"zanzibar answer {n} " + "word " * 300} for n in range(5)), {"text": "The job ran."},
         *({"text": f"Main continued {n}."} for n in range(3))],
    "Count the lines": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "wc -l notes.txt"}}]},
                        {"text": "notes.txt has 3 lines."}],
}
MAIN_SEARCH = (
    "import json, sys\nfrom pathlib import Path\nfrom hermes_state import SessionDB\n"
    "args = json.load(sys.stdin)\ndb = SessionDB(Path(args['db']), read_only=True)\n"
    "print(json.dumps(sorted({hit['session_id'] for hit in db.search_messages(args['query'])})))")
_AGO = re.compile(r"just now|\d+[smhd] ago")


def _write(home: Path, work: Path, environ: dict[str, str]) -> dict[str, str]:
    """The three conversations, as this tree's surfaces store them."""
    ready = threading.Event()
    chat = local_chat(SessionOptions(source="cli"))
    written = {}
    with Session.open(Home.at(home), environ=environ, cwd=work, options=chat,
                      session_id=new_local_session_id()) as session:
        session.on_completion(lambda _event: ready.set())
        assert session.run_turn("Please delegate.").reason is EndReason.ANSWER
        assert ready.wait(60), "the child never finished"
        for notice in session.notices():
            assert session.deliver(notice) is not None
        written["delegated"] = session.id
    with Session.open(Home.at(home), environ=environ, cwd=work, options=chat,
                      session_id=new_local_session_id()) as session:
        for n in range(5):
            assert session.run_turn(f"tell me about zanzibar {n}").reason is EndReason.ANSWER
        assert session.compact().outcome == "compacted"
        written["compacted"] = session.id
    job = SessionOptions(source="cron", platform="cron", oneshot=True, detached_results=False)
    with Session.open(Home.at(home), environ=environ, cwd=work, options=job) as session:
        assert session.run_turn("scheduled work").reason is EndReason.ANSWER
        session.end("cron_complete")
        written["job"] = session.id
    return written


def _hermes(main: bool, home: Path, work: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
               NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if main else [str(Path(sys.executable).parent / "hermes")]
    return subprocess.run([*argv, *args], env=env, cwd=work, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=300)


def _requests(log: Path) -> list[dict[str, Any]]:
    """The turn requests the provider was sent (a title or summary request carries no tools)."""
    return [body for line in log.read_text().splitlines() if (body := json.loads(line)["body"]).get("tools")]


def _said(request: dict[str, Any]) -> str:
    return "\n".join(str(message.get("content") or "") for message in request["messages"])


def test_main_reads_and_continues_a_home_this_tree_wrote(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    (work / "notes.txt").write_text("one\ntwo\nthree\n")
    server = routed_provider.serve(QUEUES, log, aux_text=SUMMARY)
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home), "TZ": "UTC"}
        ids = _write(home, work, environ)

        listed = {side: _hermes(side == "main", home, work, "sessions", "list", "--all") for side in ("main", "new")}
        assert listed["main"].returncode == 0, listed["main"].stderr
        assert _AGO.sub("<ago>", listed["main"].stdout) == _AGO.sub("<ago>", listed["new"].stdout)
        for sid in ids.values():
            assert sid in listed["main"].stdout
            exported = _hermes(True, home, work, "sessions", "export", "-", "--session-id", sid)
            assert exported.returncode == 0, exported.stderr
            assert {json.loads(line)["id"] for line in exported.stdout.splitlines()} == {sid}

        found = run_baseline(MAIN_SEARCH, {"db": str(home / "state.db"), "query": "zanzibar"}, home=str(home))
        assert ids["compacted"] in found

        before = len(_requests(log))
        resumed = _hermes(True, home, work, "chat", "-Q", "--resume", ids["compacted"], "-q", "Where were we?")
        assert resumed.returncode == 0, resumed.stderr
        sent = _requests(log)[before:]
        assert sent and "Read the zanzibar notes." in _said(sent[-1]) and "Where were we?" in _said(sent[-1])

        before = len(_requests(log))
        resumed = _hermes(True, home, work, "chat", "-Q", "--resume", ids["delegated"], "-q", "And the child?")
        assert resumed.returncode == 0, resumed.stderr
        assert "notes.txt has 3 lines." in _said(_requests(log)[before:][-1])

        continued = _hermes(True, home, work, "chat", "-Q", "--continue", "-q", "Once more.")
        assert continued.returncode == 0, continued.stderr

        before = len(_requests(log))
        refused = _hermes(True, home, work, "chat", "-Q", "--resume", ids["job"], "-q", "Run it again.")
        assert refused.returncode == 1 and len(_requests(log)) == before, refused.stdout + refused.stderr
    finally:
        server.shutdown()
        server.server_close()
