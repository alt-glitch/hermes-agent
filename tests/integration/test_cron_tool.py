"""cronjob_manage against real files, real locks, real SQLite and real processes: concurrent
writers, the lock `main`'s scheduler takes, file modes and links, odd but readable files, files it
must refuse, the scheduler's side files, a live scheduler for `run`, and the session context a
job's delivery is captured from."""

import fcntl
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hermes.core import proc
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.scheduling.tool.manage import cronjob_manage

pytestmark = pytest.mark.platforms("posix")


def _ctx(home: Path, **env: str) -> ToolContext:
    environ = {"HOME": str(home.parent), "HERMES_TIMEZONE": "Europe/Paris", **env}
    return ToolContext(home=Home.at(home), cwd=home, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="s", platform="cli", state=ConversationState(), async_delivery=True)


def _call(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(cronjob_manage(args, ctx))


def _jobs(home: Path) -> list[Any]:
    return json.loads((home / "cron" / "jobs.json").read_text())["jobs"]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


_WRITER = """
import json, sys
from pathlib import Path
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.scheduling.tool.manage import cronjob_manage
from hermes.tools.registry.types import ConversationState, ToolContext
home = Path(sys.argv[1])
ctx = ToolContext(home=Home.at(home), cwd=home, environ={}, config=ConfigStore(home).load(lookup={}.get),
                  session_id="s", platform="cli", state=ConversationState())
for n in range(8):
    assert json.loads(cronjob_manage({"action": "create", "schedule": "every 1h", "prompt": f"{sys.argv[2]}-{n}"},
                                     ctx))["success"]
"""


def test_concurrent_processes_lose_no_job(home: Path) -> None:
    writers = [subprocess.Popen([sys.executable, "-c", _WRITER, str(home), f"w{i}"]) for i in range(3)]
    assert [w.wait(timeout=120) for w in writers] == [0, 0, 0]
    assert sorted(j["prompt"] for j in _jobs(home)) == sorted(f"w{i}-{n}" for i in range(3) for n in range(8))


def test_a_write_waits_for_the_lock_main_takes(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`main` holds `flock` on `cron/.jobs.lock` across its read-modify-write; ours waits for it."""
    refused = threading.Event()   # the write has tried the lock and found it held
    real = fcntl.flock

    def flock(fd: Any, operation: int) -> None:
        try:
            real(fd, operation)
        except BlockingIOError:
            refused.set()
            raise

    monkeypatch.setattr(fcntl, "flock", flock)
    (home / "cron").mkdir()
    lock = open(home / "cron" / ".jobs.lock", "a+")  # noqa: SIM115
    fcntl.flock(lock, fcntl.LOCK_EX)
    answers: list[dict[str, Any]] = []
    worker = threading.Thread(target=lambda: answers.append(_call(_ctx(home), action="create", schedule="1h",
                                                                  prompt="x")))
    worker.start()
    assert refused.wait(10), "the write never tried the lock"
    assert not (home / "cron" / "jobs.json").exists() and not answers
    fcntl.flock(lock, fcntl.LOCK_UN)
    lock.close()
    worker.join(timeout=10)
    assert answers[0]["success"] is True and len(_jobs(home)) == 1


def test_modes_links_and_main_format(home: Path, tmp_path: Path) -> None:
    ctx = _ctx(home)
    assert _call(ctx, action="create", schedule="every 2h", prompt="x")["success"]
    path = home / "cron" / "jobs.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE((home / "cron").stat().st_mode) == 0o700
    assert stat.S_IMODE((home / "cron" / "output").stat().st_mode) == 0o700
    text = path.read_text()
    assert list(json.loads(text)) == ["jobs", "updated_at"] and text.startswith('{\n  "jobs": [\n') and \
        not text.endswith("\n")
    real = tmp_path / "shared-jobs.json"
    real.write_text(text)
    path.unlink()
    path.symlink_to(real)
    assert _call(ctx, action="create", schedule="every 3h", prompt="y")["success"]
    assert path.is_symlink() and len(json.loads(real.read_text())["jobs"]) == 2


def test_odd_but_readable_files(home: Path) -> None:
    (home / "cron").mkdir()
    path = home / "cron" / "jobs.json"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"jobs": [{"id": "abc", "name": "tab\there", "prompt": "p"}]}')
    listed = _call(_ctx(home), action="list")
    assert listed["count"] == 1 and listed["jobs"][0]["name"] == "tab\there"
    path.write_text(json.dumps({"jobs": {"k1": {"name": "keyed", "prompt": "p"}, "k2": 7}}))
    assert _call(_ctx(home), action="pause", job_id="k1")["success"]
    assert [j["id"] for j in _jobs(home)] == ["k1"]  # the id-keyed map is written as main's list


@pytest.mark.parametrize("content", [b'{"jobs": 5}', b'{"jobs": "x"}', b"[1, 2", b'"text"', b"\xff\xfe\x00"])
def test_files_it_must_not_write_over(home: Path, content: bytes) -> None:
    (home / "cron").mkdir()
    path = home / "cron" / "jobs.json"
    path.write_bytes(content)
    ctx = _ctx(home)
    for args in ({"action": "create", "schedule": "1h", "prompt": "x"}, {"action": "list"},
                 {"action": "pause", "job_id": "x"}):
        answer = _call(ctx, **args)
        assert answer["success"] is False and "Cron database" in answer["error"]
    assert path.read_bytes() == content


def _ledger(home: Path, job_id: str, pid: int, ticks: int | None) -> None:
    with sqlite3.connect(home / "cron" / "executions.db") as conn:
        conn.execute("CREATE TABLE executions (id TEXT PRIMARY KEY, job_id TEXT NOT NULL, source TEXT NOT NULL, "
                     "process_id TEXT NOT NULL, pid INTEGER NOT NULL, process_started_at INTEGER, "
                     "status TEXT NOT NULL, claimed_at TEXT NOT NULL)")
        conn.execute("INSERT INTO executions VALUES ('dead1', ?, 'tick', 'p', 999999, 1, 'running', '2026-01-02')",
                     (job_id,))
        conn.execute("INSERT INTO executions VALUES ('live1', ?, 'tick', 'p', ?, ?, 'running', '2026-01-01')",
                     (job_id, pid, ticks))


def test_remove_clears_output_notepad_and_cancels_the_live_run(home: Path) -> None:
    ctx = _ctx(home)
    job_id = _call(ctx, action="create", schedule="every 1h", prompt="x")["job_id"]
    output = home / "cron" / "output" / job_id
    output.mkdir(parents=True)
    (output / "2026-01-01_09-00-00.md").write_text("result")
    with sqlite3.connect(home / "cron" / "notepad.db") as conn:
        conn.execute("CREATE TABLE cron_notepad (job_id TEXT, key TEXT, value TEXT)")
        conn.executemany("INSERT INTO cron_notepad VALUES (?, 'k', 'v')", [(job_id,), ("other",)])
    me = proc.ProcessId.current()
    _ledger(home, job_id, me.pid, me.start_ticks)
    cancelled = _call(ctx, action="cancel", job_id=job_id)
    assert (cancelled["cancelled"], cancelled["execution_id"], cancelled["pid"]) == (True, "live1", me.pid)
    (home / "cron" / "cancels" / "live1.cancel").unlink()
    removed = _call(ctx, action="remove", job_id=job_id)
    assert removed["success"] and removed["removed_job"]["id"] == job_id
    assert not output.exists() and _jobs(home) == []
    with sqlite3.connect(home / "cron" / "notepad.db") as conn:
        assert conn.execute("SELECT job_id FROM cron_notepad").fetchall() == [("other",)]
    assert (home / "cron" / "cancels" / "live1.cancel").read_text() == "job removed while running"
    assert not (home / "cron" / "cancels" / "dead1.cancel").exists()


_HOLDER = """
import fcntl, sys, time
handle = open(sys.argv[1], "a+")
fcntl.flock(handle, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(60)
"""


@pytest.mark.parametrize("action", ["run", "run_now", "trigger"])
def test_run_aliases_cannot_supply_operator_approval(home: Path, action: str) -> None:
    ctx = _ctx(home)
    job_id = _call(ctx, action="create", schedule="every 1h", prompt="x", paused=True)["job_id"]
    before = _jobs(home)
    result = _call(ctx, action=action, job_id=job_id, resume=True, resume_on_run=True)
    assert result["job"]["executed"] is False and result["job"]["execution_skipped"]
    assert _jobs(home) == before


def test_run_queues_only_for_a_live_scheduler(home: Path) -> None:
    ctx = _ctx(home)
    job_id = _call(ctx, action="create", schedule="every 1h", prompt="x")["job_id"]
    beat = home / "cron" / "ticker_heartbeat"
    for stamp in (f"{time.time() - 3600} {os.getpid()}", f"{time.time()} 999999", "garbage"):
        beat.write_text(stamp)
        refused = _call(ctx, action="run", job_id=job_id)
        assert refused["success"] is False and "no scheduler is running" in refused["error"]
    assert "manual_run_at" not in _jobs(home)[0]
    holder = subprocess.Popen([sys.executable, "-c", _HOLDER, str(home / "gateway.lock")], stdout=subprocess.PIPE,
                              text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        queued = _call(ctx, action="run", job_id=job_id, prompt="extra context")
        listed = _call(ctx, action="list")
    finally:
        holder.kill()
        holder.wait()
    assert queued["success"] is True and listed["gateway_running"] is True
    (record,) = _jobs(home)
    assert record["manual_run_at"] == record["next_run_at"] and record["manual_run_prompt"] == "extra context"
    assert record["manual_run_restore_at"] > record["next_run_at"]


def test_delivery_is_captured_from_the_session(home: Path) -> None:
    chat = _ctx(home, HERMES_SESSION_PLATFORM="telegram", HERMES_SESSION_CHAT_ID="42",
                HERMES_SESSION_THREAD_ID="7", HERMES_SESSION_CHAT_NAME="Ops")
    made = _call(chat, action="create", schedule="every 1h", prompt="x")
    assert made["deliver"] == "origin" and "local-only" not in made["message"]
    assert _jobs(home)[0]["origin"] == {"platform": "telegram", "chat_id": "42", "chat_name": "Ops", "thread_id": "7",
                                        "user_id": None, "scope_id": None}
    slack = {"HERMES_SESSION_PLATFORM": "slack", "HERMES_SESSION_CHAT_ID": "C1", "HERMES_SESSION_THREAD_ID": "171.5",
             "HERMES_SESSION_MESSAGE_ID": "171.5"}
    _call(_ctx(home, **slack), action="create", schedule="every 1h", prompt="recurring")
    _call(_ctx(home, **slack), action="create", schedule="in 10m", prompt="soon")
    assert [j["origin"]["thread_id"] for j in _jobs(home)[1:]] == [None, "171.5"]
    api = _ctx(home, HERMES_SESSION_PLATFORM="api_server", HERMES_SESSION_CHAT_ID="1")
    api = replace(api, async_delivery=False)
    assert _call(api, action="create", schedule="every 1h", prompt="x")["deliver"] == "local"


def test_jobs_created_inside_a_cron_run_deliver_to_the_run_target(home: Path) -> None:
    inside = _ctx(home, HERMES_CRON_SESSION="1", HERMES_CRON_AUTO_DELIVER_PLATFORM="telegram",
                  HERMES_CRON_AUTO_DELIVER_CHAT_ID="5", HERMES_CRON_AUTO_DELIVER_THREAD_ID="9")
    assert _call(inside, action="create", schedule="1h", prompt="x")["deliver"] == "telegram:5:9"
    assert _call(inside, action="create", schedule="1h", prompt="x", deliver="origin,local")["deliver"] == \
        "telegram:5:9,local"
    bare = _ctx(home, HERMES_CRON_SESSION="true")
    assert _call(bare, action="create", schedule="1h", prompt="x", deliver="origin,local")["deliver"] == "local"


def test_profiles_home_channels_and_pins_come_from_this_home(home: Path) -> None:
    (home / "profiles" / "work").mkdir(parents=True)
    (home / "profiles" / "work" / "config.yaml").write_text("{}\n")
    (home / "config.yaml").write_text("model:\n  default: openrouter/some-model\n  provider: OpenRouter\n")
    ctx = _ctx(home, TELEGRAM_HOME_CHANNEL="-100")
    made = _call(ctx, action="create", schedule="1h", prompt="x", deliver="bot-chat:Work", pinned=True)
    assert made["success"] is True and made["job"]["pinned"] is True
    assert (made["job"]["provider"], made["job"]["model"]) == ("openrouter", "openrouter/some-model")
    home_channel = _call(ctx, action="create", schedule="1h", prompt="x", deliver="telegram")
    assert "local-only" not in home_channel["message"]
    unpinned = _call(ctx, action="update", job_id=made["job_id"], pinned=False)
    assert (unpinned["job"]["model"], unpinned["job"]["provider"], unpinned["job"]["pinned"]) == (None, None, False)


@pytest.mark.parametrize("action", ["pause", "remove", "update"])
def test_reviewed_job_is_rechecked_after_waiting_for_the_lock(
    home: Path, action: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from hermes.tools.scheduling.jobs import ChangedJob, revision

    ctx = _ctx(home)
    _call(ctx, action="create", schedule="every 2h", prompt="original")
    old, = _jobs(home)
    args = {"action": action, "job_id": old["id"], "prompt": "stale"}
    waiting = threading.Event()
    real = fcntl.flock

    def flock(fd: int, operation: int) -> None:
        try:
            real(fd, operation)
        except BlockingIOError:
            waiting.set()
            raise

    monkeypatch.setattr(fcntl, "flock", flock)
    path = home / "cron/jobs.json"
    with (home / "cron/.jobs.lock").open("a+") as lock, ThreadPoolExecutor(1) as pool:
        real(lock, fcntl.LOCK_EX)
        request = pool.submit(cronjob_manage, args, ctx, expected=revision(old))
        try:
            assert waiting.wait(10), "the operator never reached the lock"
            newer = {**old, "prompt": "new instructions"}
            path.write_text(json.dumps({"jobs": [newer]}))
        finally:
            real(lock, fcntl.LOCK_UN)
        with pytest.raises(ChangedJob):
            request.result(timeout=10)
        assert _jobs(home) == [newer]

    # Losing an exact ID never turns it into a by-name match on a different job.
    replacement = {**newer, "id": "other", "name": old["id"]}
    path.write_text(json.dumps({"jobs": [replacement]}))
    with pytest.raises(ChangedJob):
        cronjob_manage(args, ctx, expected=revision(old))
    assert _jobs(home) == [replacement]
