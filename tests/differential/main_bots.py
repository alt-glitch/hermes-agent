"""Run `main`'s real gateway over a home with Bot Mode cron jobs, and dump what it stored.

    python tests/differential/main_bots.py OUT_DIR [--jobs bot-chat,bot-chat:work,inbox,room]

OUT_DIR is rebuilt: `OUT_DIR/home` is the HERMES_HOME (the root, with a named profile `work`), `OUT_DIR/dump.json`
what `main` stored: every session row of each profile (title, source, hidden, model_config, last_read_at), its
messages, the jobs' records after the runs, the execution rows, and the rooms' events. `main` runs from its frozen
checkout in its own environment (`baseline.env`, as `b.sh` uses it), its model `tests/e2e/fake_provider.py`.

Used by `test_gateway_bots_vs_main.py` (skipped unless `HERMES_BASELINE` is set) and by hand to capture `main`'s
behavior before building (`_refs/tmp/gateway-bots/capture/`).
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "tests" / "e2e")]

import fake_provider  # noqa: E402

# `main`'s checkout (HERMES_MAIN) and the directory holding it, its `baseline.env` and `b.sh`: this machine's
# reference tree, or the directory scripts/audit/main-setup.sh prepared on another one.
MAIN = Path(os.environ.get("HERMES_MAIN") or "/home/dev/workspaces/_refs/hermes-baseline")
REFS = MAIN.parent
BASELINE_ENV = REFS / "baseline.env"
ROOM_ID = "room-capture-1"


def baseline_env() -> dict[str, str]:
    lines = BASELINE_ENV.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def main_bin() -> Path:
    site = next(p for p in baseline_env()["PYTHONPATH"].split(":") if p.endswith("site-packages"))
    return Path(site).parents[2] / "bin"


def job_record(job_id: str, name: str, deliver: str, due: datetime) -> dict[str, Any]:
    """A record in the shape `main`'s `create_job` writes (as `tests/e2e/test_cron_gateway.py`)."""
    created = due - timedelta(minutes=60)
    return {"id": job_id, "name": name, "prompt": f"Run {name}", "skills": [], "skill": None, "model": None,
            "provider": None, "base_url": None, "script": None, "no_agent": False, "monitor_script": None,
            "monitor_url": None, "monitor_state": None, "context_from": None,
            "schedule": {"kind": "interval", "minutes": 600, "display": "every 600m"}, "schedule_display": "every 600m",
            "repeat": {"times": None, "completed": 0}, "enabled": True, "state": "scheduled", "paused_at": None,
            "paused_reason": None, "created_at": created.isoformat(), "next_run_at": due.isoformat(),
            "last_run_at": None, "last_status": None, "last_error": None, "last_delivery_error": None,
            "last_delivery_unverified": None, "last_failure": None, "failure_streak": 0, "deliver": deliver,
            "origin": None, "enabled_toolsets": None, "workdir": None}


def write_home(home: Path, port: int, delivers: list[str]) -> None:
    config = {"model": {"provider": "custom", "default": "fake-model", "base_url": f"http://127.0.0.1:{port}/v1",
                        "context_length": 256000}}
    for where in (home, home / "profiles" / "work"):
        (where / "cron").mkdir(parents=True, exist_ok=True)
        (where / "config.yaml").write_text(json.dumps(config, indent=2) + "\n")
        (where / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
    due = datetime.now(UTC) - timedelta(minutes=1)
    jobs = [job_record(f"job{n:04d}aaaa", f"capture {deliver}", deliver, due) for n, deliver in enumerate(delivers)]
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": jobs, "updated_at": due.isoformat()}, indent=2))


def env_for(home: Path, sandbox: Path) -> dict[str, str]:
    for name in ("home", "xdg-config", "xdg-state", "xdg-cache", "xdg-data", "xdg-runtime", "locks", "bin"):
        (sandbox / name).mkdir(parents=True, exist_ok=True)
    (sandbox / "xdg-runtime").chmod(0o700)
    fake = sandbox / "bin" / "systemctl"
    fake.write_text("#!/bin/sh\necho offline\nexit 1\n")
    fake.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in (
        "PYTHONPATH", "VIRTUAL_ENV", "HERMES_HOME", "DBUS_SESSION_BUS_ADDRESS", "NOTIFY_SOCKET", "INVOCATION_ID")}
    env.update(baseline_env())
    env.update({"HERMES_HOME": str(home), "BENCH_HOME": str(home), "HOME": str(sandbox / "home"),
                "XDG_CONFIG_HOME": str(sandbox / "xdg-config"), "XDG_STATE_HOME": str(sandbox / "xdg-state"),
                "XDG_CACHE_HOME": str(sandbox / "xdg-cache"), "XDG_DATA_HOME": str(sandbox / "xdg-data"),
                "XDG_RUNTIME_DIR": str(sandbox / "xdg-runtime"), "HERMES_GATEWAY_LOCK_DIR": str(sandbox / "locks"),
                "PATH": f"{sandbox / 'bin'}:{env['PATH']}", "TZ": "UTC", "NO_COLOR": "1",
                "HERMES_NO_UPDATE_CHECK": "1", "PYTHONUNBUFFERED": "1"})
    return env


def rewrite_env(home: Path, sandbox: Path) -> dict[str, str]:
    """The same sandbox for this tree's `hermes`: its own interpreter's environment, not `main`'s."""
    env = env_for(home, sandbox)
    for key in baseline_env():
        env.pop(key, None)
        if key in os.environ and key not in ("PYTHONPATH", "VIRTUAL_ENV", "HERMES_HOME"):
            env[key] = os.environ[key]
    env.update({"HERMES_HOME": str(home), "PATH": f"{sandbox / 'bin'}:{os.environ['PATH']}"})
    env.pop("BENCH_HOME", None)
    return env


def rewrite_room(home: Path) -> None:
    """The room `_CREATE_ROOM` makes, written into the rewrite's store as rows (the same on-disk format): the
    room, its owner key, and the install id that is its authority."""
    from hermes.store.sessions import open_state

    open_state(home).close()
    install = "0123456789abcdef0123456789abcdef"
    (home / "install_id").write_text(install + "\n")
    members = [{"handle": "hermes", "member_id": "host", "profile": "default"},
               {"handle": "work", "member_id": "work", "profile": "work"}]
    with sqlite3.connect(home / "state.db") as db:
        db.execute("INSERT INTO hosted_rooms (room_id, name, members_json, authority_gateway_id, authority_epoch,"
                   " next_seq, event_bytes, revision, created_at, updated_at) VALUES (?, 'Capture room', ?, ?, 1, 1,"
                   " 0, 1, 1.0, 1.0)", (ROOM_ID, json.dumps(members, sort_keys=True, separators=(",", ":")),
                                         f"install:{install}"))
        db.execute("INSERT INTO state_meta (key, value) VALUES (?, 'uid:1000')",
                   (f"gateway.hosted.owner.v1:{ROOM_ID}",))


def main_python(env: dict[str, str], code: str, payload: object) -> Any:
    proc = subprocess.run([str(main_bin() / "python"), "-c", code], env=env, cwd=MAIN, input=json.dumps(payload),
                          capture_output=True, text=True, timeout=300, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"main's interpreter exited {proc.returncode}:\n{proc.stderr[-4000:]}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


# Creates a gateway-owned room the way `groups.create` stores it (`CanonicalHostedRoomService.insert_room`: the
# owner claim and the room in one write, fenced by the epoch the gateway last wrote; no driver needed).
_CREATE_ROOM = r"""
import json, os, sqlite3, sys
from persistence_assembly import open_persistence, profile_scope
from gateway.hosted_rooms import local_authority_gateway_id
from gateway.owner_identity import host_owner_subject
from gateway.session_persistence import owner_rule
from persistence.gateway.hosted_rooms import HostedOwnerClaim
args = json.load(sys.stdin)
db = sqlite3.connect(os.path.join(os.environ["HERMES_HOME"], "state.db"))
epoch = db.execute("SELECT epoch FROM runtime_epoch WHERE singleton=1").fetchone()[0]
db.close()
with open_persistence(profile_scope()) as store:
    room = store.hosted_rooms.create_room(placement="profile", room_id=args["room"], name="Capture room",
        members=[{"member_id": "host", "profile": "default", "handle": "hermes"},
                 {"member_id": "work", "profile": "work", "handle": "work"}],
        authority_gateway_id=local_authority_gateway_id(),
        owner=HostedOwnerClaim(epoch=epoch, actor=host_owner_subject(), rule=owner_rule()))
print(json.dumps(room, default=str))
"""


def dump(home: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, where in (("default", home), ("work", home / "profiles" / "work")):
        db = where / "state.db"
        if not db.exists():
            out[name] = None
            continue
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        if not _has(conn, "sessions"):
            conn.close()
            out[name] = None
            continue
        sessions = [dict(r) for r in conn.execute(
            "SELECT id, source, created_source, title, title_source, hidden, pinned, archived, model_config,"
            " last_read_at, ended_at, end_reason, cwd, parent_session_id, session_key, message_count FROM sessions"
            " ORDER BY started_at")]
        for s in sessions:
            s["messages"] = [dict(r) for r in conn.execute(
                "SELECT role, content, display_kind, message_uid FROM messages WHERE session_id = ? ORDER BY id",
                (s["id"],))]
        admissions = [dict(r) for r in conn.execute("SELECT * FROM session_admissions")] \
            if _has(conn, "session_admissions") else []
        rooms = [dict(r) for r in conn.execute("SELECT * FROM hosted_rooms")] if _has(conn, "hosted_rooms") else []
        events = [dict(r) for r in conn.execute("SELECT * FROM hosted_room_events ORDER BY room_id, seq")] \
            if _has(conn, "hosted_room_events") else []
        out[name] = {"sessions": sessions, "admissions": admissions, "rooms": rooms, "room_events": events}
        conn.close()
    jobs = home / "cron" / "jobs.json"
    out["jobs"] = json.loads(jobs.read_text())["jobs"] if jobs.exists() else None
    ex = home / "cron" / "executions.db"
    if ex.exists():
        conn = sqlite3.connect(f"file:{ex}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        out["executions"] = []
        if _has(conn, "executions"):
            out["executions"] = [dict(r) for r in conn.execute("SELECT * FROM executions")]
        conn.close()
    receipts = home / "runtime" / "bot_live_delivery"
    out["receipts"] = sorted(p.name for p in receipts.iterdir()) if receipts.is_dir() else []
    return out


def _has(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


def wait(check: Callable[[], bool], timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise TimeoutError(f"timed out waiting for {what}")
        time.sleep(0.5)


def run(out: Path, delivers: list[str], replies: list[str], settle: Callable[[dict[str, Any]], bool],
        timeout: float = 240, *, rewrite: bool = False) -> dict[str, Any]:
    """`main`'s gateway over a fresh home with these jobs, or with *rewrite* this tree's (`hermes` beside
    the running interpreter), until *settle*; then what it stored."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    home, sandbox = out / "home", out / "sandbox"
    server = fake_provider.serve([{"text": r} for r in replies], out / "provider.jsonl")
    try:
        env = rewrite_env(home, sandbox) if rewrite else env_for(home, sandbox)
        command = [str(Path(sys.executable).parent / "hermes") if rewrite else str(main_bin() / "hermes"),
                   "gateway", "run"]
        if any(d.startswith("room:") for d in delivers) and rewrite:
            write_home(home, server.server_address[1], [])
            rewrite_room(home)
        elif any(d.startswith("room:") for d in delivers):
            # The owner claim is fenced by the gateway's epoch: start it once with no jobs to write one.
            write_home(home, server.server_address[1], [])
            _gateway(out, env, command, lambda: _epoch_written(home), timeout)
            main_python(env, _CREATE_ROOM, {"room": ROOM_ID})
        write_home(home, server.server_address[1], delivers)
        _gateway(out, env, command, lambda: settle(dump(home)), timeout)
        result = dump(home)
        (out / "dump.json").write_text(json.dumps(result, indent=2, default=str))
        return result
    finally:
        server.shutdown()
        server.server_close()


def _epoch_written(home: Path) -> bool:
    try:
        conn = sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        return _has(conn, "runtime_epoch") and conn.execute("SELECT 1 FROM runtime_epoch").fetchone() is not None
    finally:
        conn.close()


def _gateway(out: Path, env: dict[str, str], command: list[str], settled: Callable[[], bool], timeout: float) -> None:
    """`hermes gateway run` until *settled*, then stopped."""
    log = (out / "gateway.stdout").open("ab")
    proc = subprocess.Popen(command, env=env, cwd=env["HOME"], stdout=log,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        wait(lambda: (proc.poll() is None and settled()) or proc.poll() is not None, timeout,
             "main's gateway to settle")
        time.sleep(2)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()


def _all_ran(data: dict[str, Any]) -> bool:
    return bool(data.get("executions")) and all(e.get("delivery_outcome") for e in data["executions"])


if __name__ == "__main__":
    target = Path(sys.argv[1])
    wanted = sys.argv[3].split(",") if len(sys.argv) > 3 and sys.argv[2] == "--jobs" else ["bot-chat"]
    wanted = [f"room:{ROOM_ID}" if w == "room" else w for w in wanted]
    done = run(target, wanted, ["Report: all quiet."] * 8, _all_ran, rewrite="--rewrite" in sys.argv)
    print(json.dumps(done, indent=2, default=str)[:4000])
