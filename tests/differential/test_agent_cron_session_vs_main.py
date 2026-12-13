"""A scheduled job's session runs only that job: a message typed into it is refused, as `main` refuses it.

`main` (`gateway/session_cron.refuses_input`, text `gateway.errors.cron_session_read_only`) resumes the job's
session, prints the refusal, exits 1, sends the model nothing and stores the refusal as a failed-turn row with its
error descriptor (`CRON_SESSION_READ_ONLY_SURFACE`). Here `main` runs a job against the scripted provider; each
tree then gets a copy of that home and is asked to continue the job's session. The run's own end mark stays.
This tree's own job sessions refuse the same way. Skipped without `HERMES_MAIN`.
"""

import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from tests.e2e import fake_provider

from hermes.agent import EndReason, Session, SessionOptions
from hermes.core.home import Home

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
REFUSAL = ("Error: ⚠️ This chat belongs to a scheduled job and only runs that job, so your message was not run. "
           "Start a new chat to send it.")


def _run(side: str, home: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    work = home.parent / "work"
    work.mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1",
           "TERM": "dumb", "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(work))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home), PATH=f"{NEW.parent}:/usr/bin:/bin")
    return subprocess.run(command, capture_output=True, text=True, env=env, cwd=work, stdin=subprocess.DEVNULL,
                          timeout=300)


def _chats(log: Path) -> int:
    """Chat requests the provider was sent (model-metadata probes left out: `main` asks before a resumed turn)."""
    return sum(1 for line in log.read_text().splitlines() if "messages" in json.loads(line)["body"])


def _job_session(side: str, home: Path, port: int) -> str:
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n", encoding="utf-8")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n", encoding="utf-8")
    created = _run(side, home, ["cron", "create", "every 1h", "say hi", "--name", "probe"])
    assert created.returncode == 0, created.stdout + created.stderr
    job = json.loads((home / "cron/jobs.json").read_text(encoding="utf-8"))["jobs"][0]
    if side == "main":  # `main` runs it from the command line, to completion
        ran = _run(side, home, ["cron", "run", job["id"]])
        assert ran.returncode == 0, ran.stdout + ran.stderr
    else:  # here an agent job runs in a gateway's scheduler: the session its run opens, as `cron.run` opens it
        options = SessionOptions(source="cron", platform="cron", oneshot=True, detached_results=False)
        work = home.parent / "work"
        work.mkdir(exist_ok=True)
        environ = {"HOME": str(home.parent / "user"), "PATH": "/usr/bin:/bin"}
        with Session.open(Home.at(home), environ=environ, cwd=work, options=options) as session:
            assert session.run_turn(job["prompt"]).reason is EndReason.ANSWER
            session.end("cron_complete")
    with closing(sqlite3.connect(home / "state.db")) as conn:
        found = conn.execute("SELECT id FROM sessions WHERE source = 'cron'").fetchall()
    assert len(found) == 1, found
    return found[0][0]


def _stored(home: Path, session: str) -> tuple[object, ...]:
    """The session's end mark, its newest row (metadata decoded) and its row count."""
    with closing(sqlite3.connect(home / "state.db")) as conn:
        ended = conn.execute("SELECT end_reason, ended_at IS NOT NULL FROM sessions WHERE id = ?",
                             (session,)).fetchone()
        role, content, kind, metadata = conn.execute(
            "SELECT role, content, display_kind, display_metadata FROM messages WHERE session_id = ? "
            "ORDER BY id DESC LIMIT 1", (session,)).fetchone()
        count = conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session,)).fetchone()[0]
    return tuple(ended), (role, content, kind, json.loads(metadata) if metadata else None), count


def test_a_message_into_mains_job_session_is_refused_as_main_refuses_it(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": "cron says hi"}, {"text": "never sent"}, {"text": "never"}], log)
    try:
        session = _job_session("main", tmp_path / "base" / "home", server.server_address[1])
        before = _stored(tmp_path / "base" / "home", session)
        sent = _chats(log)
        homes = {side: tmp_path / side / "home" for side in ("main", "new")}
        for home in homes.values():  # `main`'s gateway is still serving the home: its socket stays behind
            shutil.copytree(tmp_path / "base" / "home", home, ignore=shutil.ignore_patterns("*.sock"))
        answered = {side: _run(side, home, ["chat", "-Q", "--resume", session, "-q", "hello there"])
                    for side, home in homes.items()}
        assert _chats(log) == sent  # neither tree sent the model anything
    finally:
        server.shutdown()
        server.server_close()
    for side, done in answered.items():
        assert done.returncode == 1, (side, done.stdout, done.stderr)
        assert REFUSAL in done.stderr.splitlines(), (side, done.stderr)
        assert f"session_id: {session}" in done.stderr
    stored = {side: _stored(home, session) for side, home in homes.items()}
    assert stored["new"] == stored["main"]
    assert stored["new"][0] == before[0]  # the run's end mark stays
    assert stored["new"][1][2] == "failed_turn" and stored["new"][2] == before[2] + 1


def test_this_trees_own_job_session_refuses_too(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": "cron says hi"}, {"text": "never sent"}], log)
    try:
        home = tmp_path / "new" / "home"
        session = _job_session("new", home, server.server_address[1])
        sent = _chats(log)
        done = _run("new", home, ["chat", "-Q", "--resume", session, "-q", "hello there"])
        assert _chats(log) == sent
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 1 and REFUSAL in done.stderr.splitlines(), done.stdout + done.stderr
