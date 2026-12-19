"""Cron results that go to a target that is not a chat, end to end through `hermes gateway run`.

What a user observes, as with `main` (captured by `tests/differential/main_bots.py`):
- `deliver: bot-chat` / `bot-chat:<profile>`: the run's result is a message in that profile's Bot Chat
  (the conversation titled `Bot Chat`, created when missing), which its agent answers;
- `deliver: inbox`: the run's own conversation is filed into the Inbox, unread;
- `deliver: room:<id>`: one message in the group chat's log, labelled with the job's name;
- each lands once: a restarted gateway does not deliver any of them again;
- a profile the gateway does not serve, or one that does not exist, is a failed delivery saying why.
"""
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_bots", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")

ROOM = "room-e2e-1"
INSTALL = "0123456789abcdef0123456789abcdef"
ANSWER = "Report: all quiet."
JOBS = {"job0bc000001": "bot-chat", "job0bc000002": "bot-chat:work", "job0ib000003": "inbox",
        "job0rm000004": f"room:{ROOM}", "job0bc000005": "bot-chat:idle", "job0bc000006": "bot-chat:ghost"}
FAILED = {"job0bc000005", "job0bc000006"}


def _record(job_id: str, deliver: str, due: datetime) -> dict[str, Any]:
    """A record in the shape `main`'s `create_job` writes."""
    return {"id": job_id, "name": f"routine {deliver}", "prompt": "Check the queue", "skills": [], "skill": None,
            "model": None, "provider": None, "base_url": None, "script": None, "no_agent": False,
            "monitor_script": None, "monitor_url": None, "monitor_state": None, "context_from": None,
            "schedule": {"kind": "interval", "minutes": 600, "display": "every 600m"},
            "schedule_display": "every 600m", "repeat": {"times": None, "completed": 0}, "enabled": True,
            "state": "scheduled", "paused_at": None, "paused_reason": None,
            "created_at": (due - timedelta(hours=1)).isoformat(), "next_run_at": due.isoformat(),
            "last_run_at": None, "last_status": None, "last_error": None, "last_delivery_error": None,
            "last_delivery_unverified": None, "last_failure": None, "failure_streak": 0, "deliver": deliver,
            "origin": None, "enabled_toolsets": None, "workdir": None}


def _room(home: Path) -> None:
    """A group chat this install's gateway hosts, stored as `main`'s `groups.create` stores it."""
    from hermes.store.sessions import open_state

    open_state(home).close()
    (home / "install_id").write_text(INSTALL + "\n")
    with sqlite3.connect(home / "state.db") as db:
        db.execute("INSERT INTO hosted_rooms (room_id, name, members_json, authority_gateway_id, authority_epoch,"
                   " next_seq, event_bytes, revision, created_at, updated_at) VALUES (?, 'Ops', ?, ?, 1, 1, 0, 1,"
                   " 1.0, 1.0)", (ROOM, json.dumps([{"handle": "hermes", "member_id": "host", "profile": "default"}]),
                                  f"install:{INSTALL}"))
        db.execute("INSERT INTO state_meta (key, value) VALUES (?, 'uid:1000')", (f"gateway.hosted.owner.v1:{ROOM}",))


@pytest.fixture
def world(tmp_path: Path) -> Iterator[dict[str, Any]]:
    home, log = tmp_path / "home", tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": ANSWER}] * 20, log)
    model = (f"model:\n  provider: custom\n  default: fake-model\n"
             f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    for where, extra in ((home, "loopback:\n  port: 0\n  home_channel: home\n"), (home / "profiles" / "work", ""),
                         (home / "profiles" / "idle", "gateway:\n  standalone: true\n")):
        (where / "cron").mkdir(parents=True)
        (where / "config.yaml").write_text(model + extra)
        (where / ".env").write_text("OPENAI_API_KEY=sk-fake\nLOOPBACK_ALLOW_ALL_USERS=true\n")
    _room(home)
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    (home / "cron" / "jobs.json").write_text(json.dumps(
        {"jobs": [_record(job, deliver, due) for job, deliver in JOBS.items()], "updated_at": due.isoformat()}))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
            "HOME": str(tmp_path)}
    procs: list[subprocess.Popen[bytes]] = []

    def launch() -> None:
        record = home / "gateway" / "loopback.json"
        record.unlink(missing_ok=True)
        procs.append(subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
        deadline = time.monotonic() + 30
        while not record.exists():
            assert time.monotonic() < deadline and procs[-1].poll() is None, "the gateway did not start"
            time.sleep(0.02)

    def stop() -> None:
        procs[-1].terminate()
        procs[-1].wait(timeout=30)

    yield {"home": home, "log": log, "launch": launch, "stop": stop, "cwd": str(tmp_path), "pid": lambda: procs[-1].pid}
    for proc in procs:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=30)
    server.shutdown()
    server.server_close()


def _query(db: Path, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    if not db.exists():
        return []
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        try:
            return conn.execute(sql, args).fetchall()
        except sqlite3.OperationalError:   # created by the gateway, its tables a moment later
            return []


def _wait(check: Callable[[], bool], what: str, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.2)


def _passed(home: Path, pid: int) -> bool:
    """The scheduler in process *pid* finished a pass on *home* (`cron/ticker_heartbeat`: `<epoch> <pid>`)."""
    beat = home / "cron" / "ticker_heartbeat"
    return beat.exists() and beat.read_text().split()[-1:] == [str(pid)]


def _bot_chat(home: Path) -> list[tuple[Any, ...]]:
    """(role, content, display_kind, message_uid) of the Bot Chat's rows, with its source and cwd."""
    return _query(home / "state.db", "SELECT s.source, s.cwd, s.title_source, m.role, m.content, m.display_kind,"
                  " m.message_uid FROM sessions s JOIN messages m ON m.session_id = s.id"
                  " WHERE s.title = 'Bot Chat' ORDER BY m.id")


def _server_stream_replay(home: Path) -> list[dict[str, Any]]:
    """Every event the gateway's server stream still holds, as a desktop that follows it from the start reads them."""
    from websockets.sync.client import connect

    from tests.integration.test_gateway_profiles import hermes

    address = json.loads(hermes(home, "gateway", "attach", "--json").stdout.strip().splitlines()[-1])
    events = []
    with connect(address["url"], subprotocols=address["protocols"], open_timeout=5) as websocket:
        websocket.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "hello",
                                   "params": {"client": "desktop", "protocol": 1}}))
        epoch = json.loads(websocket.recv(timeout=5))["result"]["epoch"]
        websocket.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "session.follow",
                                   "params": {"session": None, "epoch": epoch, "after": 0}}))
        while True:
            frame = json.loads(websocket.recv(timeout=10))
            if frame.get("id") == 2:
                return events
            if frame.get("method") == "event":
                events.append(frame["params"]["event"])


def _model_calls(log: Path) -> int:
    lines = log.read_text().splitlines() if log.exists() else []
    return sum(1 for line in lines if json.loads(line)["body"].get("tools"))


def test_each_target_that_is_not_a_chat_gets_the_run_once(world: dict[str, Any]) -> None:
    home: Path = world["home"]
    work = home / "profiles" / "work"
    executions = home / "cron" / "executions.db"

    def settled() -> bool:
        rows = _query(executions, "SELECT delivery_outcome FROM executions")
        jobs = json.loads((home / "cron" / "jobs.json").read_text())["jobs"]
        return (len(rows) == len(JOBS) and all(r[0] in ("delivered", "failed") for r in rows)
                and all(j.get("last_status") for j in jobs))

    world["launch"]()
    _wait(settled, "every run to be delivered")

    outcome = dict(_query(executions, "SELECT job_id, delivery_outcome FROM executions"))
    assert outcome == {job: "failed" if job in FAILED else "delivered" for job in JOBS}
    run_of = dict(_query(executions, "SELECT job_id, id FROM executions"))
    chats = ((home, "job0bc000001", "default"), (work, "job0bc000002", "work"))
    requests = {job: "bot:" + hashlib.sha256(json.dumps([job, run_of[job], profile]).encode()).hexdigest()
                for _, job, profile in chats}

    def answered() -> bool:
        # The assistant row commits during engine.run. Sessions._finish writes the
        # request's receipt in a separate transaction after the turn returns.
        for where, job, _ in chats:
            if len(_bot_chat(where)) != 2:
                return False
            receipt = _query(where / "state.db", "SELECT status FROM session_admissions WHERE request_id = ?",
                             requests[job])
            if not receipt or receipt[0][0] in ("queued", "started"):
                return False
        return True

    _wait(answered, "both Bot Chats to answer and finish their requests")
    stored = {j["id"]: j for j in json.loads((home / "cron" / "jobs.json").read_text())["jobs"]}
    assert stored["job0bc000005"]["last_status"] == "delivery_failed"
    assert "profile 'idle' is not served by this gateway" in stored["job0bc000005"]["last_delivery_error"]
    assert "no profile named 'ghost' on this machine" in stored["job0bc000006"]["last_delivery_error"]
    assert all(stored[job]["last_status"] == "ok" and not stored[job]["last_delivery_error"]
               for job in JOBS if job not in FAILED)

    for where, job, _ in chats:
        rows = _bot_chat(where)
        request = requests[job]
        assert [(r[0], r[1], r[2], r[3], r[5]) for r in rows] == [
            ("cli", world["cwd"], "user", "user", "internal_notification"),
            ("cli", world["cwd"], "user", "assistant", None)]
        assert rows[0][4] == (f'[Cronjob "routine {JOBS[job]}" output — scheduled job, not the user. Review it, act '
                              f"on anything that needs action, and summarize for the chat.]\n\n{ANSWER}")
        assert rows[1][4] == ANSWER
        assert _query(where / "state.db", "SELECT status, outcome FROM session_admissions WHERE request_id = ?",
                      request) == [("terminal", "answered")]

    filed = _query(home / "state.db", "SELECT source, last_read_at, json_extract(model_config, '$.cron_inbox')"
                   " FROM sessions WHERE json_extract(model_config, '$.cron_inbox') IS NOT NULL")
    assert len(filed) == 1 and filed[0][:2] == ("cron", 0.0)
    marker = json.loads(filed[0][2])
    assert {k: marker[k] for k in ("job_id", "job_name", "preview")} == {
        "job_id": "job0ib000003", "job_name": "routine inbox", "preview": ANSWER}

    digest = hashlib.sha256("\0".join((ROOM, "job0rm000004", run_of["job0rm000004"], "False")).encode()).hexdigest()
    events = _query(home / "state.db", "SELECT seq, event_id, kind, actor_json, authority_epoch, payload_json"
                    " FROM hosted_room_events WHERE room_id = ?", ROOM)
    assert events == [(1, f"cron-post:{digest[:40]}", "message.user",
                       f'{{"display_name":"routine room:{ROOM}","id":"cron:job0rm000004","kind":"user"}}', 1,
                       f'{{"text":"{ANSWER}","thread_id":"cron-{digest[:24]}"}}')]
    assert _query(home / "state.db", "SELECT next_seq FROM hosted_rooms WHERE room_id = ?", ROOM) == [(2,)]
    # An open page of the group heard of the post by push (main's groups.changed): the server stream's replay.
    assert {"kind": "groups.changed", "room_ids": [ROOM]} in _server_stream_replay(home)
    calls = _model_calls(world["log"])
    assert calls == len(JOBS) + 2   # each run, then each Bot Chat's answer

    world["stop"]()
    world["launch"]()
    # Each profile's scheduler has made its first pass in the new process (tick, then redelivery): anything it
    # would run or send again is claimed by then.
    _wait(lambda: all(_passed(h, world["pid"]()) for h in (home, work)), "the restarted gateway's first passes")
    assert len(_bot_chat(home)) == 2 and len(_bot_chat(work)) == 2
    assert len(_query(home / "state.db", "SELECT 1 FROM hosted_room_events")) == 1
    assert len(_query(executions, "SELECT 1 FROM executions")) == len(JOBS)
    assert _model_calls(world["log"]) == calls


def test_a_result_for_a_desktop_chat_is_filed_there_as_a_note_not_a_turn(world: dict[str, Any]) -> None:
    """A job made in the desktop or the terminal UI (`origin` platform `local`) delivered to `origin`: its result
    is one note in that chat's history (`main` 65cac9a4c8, `gateway/session_cron.py`), no model call answers it;
    a chat that does not exist is a failed delivery in `main`'s words."""
    from hermes.core.ids import new_local_session_id
    from hermes.core.units import epoch_seconds
    from hermes.store.session_rows import Reservation, reserve
    from hermes.store.sessions import open_state

    home: Path = world["home"]
    db = open_state(home)
    session = new_local_session_id()
    reserve(db, Reservation(id=session, source="desktop", title="", system_prompt=None, lock=None,
                            at=epoch_seconds(time.time())))
    db.close()
    due = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=5)
    jobs = [_record("job0lc000007", "origin", due) | {"origin": {"platform": "local", "chat_id": session}},
            _record("job0lc000008", "origin", due) | {"origin": {"platform": "local", "chat_id": "local-gone"}}]
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs, "updated_at": due.isoformat()}))
    executions = home / "cron" / "executions.db"

    world["launch"]()
    _wait(lambda: sorted(str(r[0]) for r in _query(executions, "SELECT delivery_outcome FROM executions")) == [
        "delivered", "failed"], "both runs to be delivered")
    rows = _query(home / "state.db", "SELECT role, content, display_kind FROM messages WHERE session_id = ?", session)
    assert len(rows) == 1 and rows[0][0] == "user" and rows[0][2] == "internal_notification"
    assert ANSWER in rows[0][1]
    stored = {j["id"]: j for j in json.loads((home / "cron" / "jobs.json").read_text())["jobs"]}
    assert "local chat local-gone: delivery refused" in stored["job0lc000008"]["last_delivery_error"]
    assert _model_calls(world["log"]) == 2   # the two runs; nothing answered the note
