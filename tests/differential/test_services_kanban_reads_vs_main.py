"""The kanban verbs that read a board (`show`, `diagnostics`, `stats`, `assignees`, `log`) against `main`: `main`
creates a board, rows are written into it that trip every diagnostics rule (failures, crashes, a review deadlock,
a running card with an open parent, a stale block, block/unblock cycling, stranded and stale-running cards, phantom
references), each side reads its own copy, and stdout, stderr and the exit code must be equal (the clock's own
seconds masked: each side reads `now` when it runs).

The same commands on copies of the real homes: `_refs/tmp/services/r3/judge/judge_show.sh`. Needs `HERMES_MAIN`.
"""

import json
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
H = 3600
# Values computed from the reader's clock: equal up to the second the command ran in.
CLOCK = re.compile(r'("(?:first_seen_at|last_seen_at|now|age_seconds|expired_seconds|oldest_ready_age_seconds)": )\d+')
AGE = re.compile(r"(age_seconds=|expired_seconds=|Oldest ready task age: )\d+")


def _run(side: str, home: Path, argv: list[str]) -> tuple[int, str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "HERMES_PROFILE": "judge"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home.parent))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=120)
    return done.returncode, done.stdout, done.stderr


def _clean(text: str, home: Path) -> str:
    lines = [line for line in text.splitlines() if not line.startswith(("Upgraded kanban.db", "⚠ A previous"))]
    return AGE.sub(r"\1N", CLOCK.sub(r"\1N", "\n".join(lines).replace(str(home), "HOME")))


def _fill(db: Path) -> list[str]:
    """Rows that trip each rule; times relative to now so both sides read the same ages."""
    conn = sqlite3.connect(db)
    now, host = int(time.time()), socket.gethostname()

    def task(tid: str, status: str, assignee: str | None = "worker", created: int = now - 10, **cols: object) -> None:
        row = {"id": tid, "title": f"task {tid}", "status": status, "assignee": assignee, "created_at": created,
               "priority": 0, "workspace_kind": "scratch", **cols}
        conn.execute(f"INSERT INTO tasks ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))

    def event(tid: str, kind: str, payload: object = None, at: int = now - 5, run: int | None = None) -> None:
        conn.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?,?,?,?,?)",
                     (tid, run, kind, json.dumps(payload) if payload else None, at))

    def run(tid: str, outcome: str, error: str | None = None, summary: str | None = None) -> None:
        conn.execute("INSERT INTO task_runs (task_id, profile, status, outcome, error, summary, started_at, ended_at)"
                     " VALUES (?,?,?,?,?,?,?,?)",
                     (tid, "worker", outcome, outcome, error, summary, now - 100, now - 90))

    task("t_000000a1", "blocked", consecutive_failures=3, last_failure_error="pid 41 exited with code 1\nTraceback")
    run("t_000000a1", "crashed", "pid 40 exited with code 1")
    run("t_000000a1", "spawn_failed", "no hermes")
    event("t_000000a1", "gave_up", {"failures": 3})
    task("t_000000a2", "ready", consecutive_failures=1, last_failure_error="boom")
    run("t_000000a2", "crashed", "pid 9 killed by signal 9")
    run("t_000000a2", "crashed")
    event("t_000000a2", "promoted")
    task("t_000000a3", "blocked")
    event("t_000000a3", "blocked", {"reason": "review-required: please look"}, at=now - 30 * H)
    task("t_000000a4", "todo")
    conn.execute("INSERT INTO task_links VALUES ('t_000000a3', 't_000000a4')")
    task("t_000000a6", "running", started_at=now - 200, claim_lock=f"{host}:1", claim_expires=now + 600)
    conn.execute("INSERT INTO task_links VALUES ('t_000000a2', 't_000000a6')")
    task("t_000000a7", "blocked")
    for k in range(4):
        event("t_000000a7", "blocked", {"reason": "same wall"}, at=now - 4 * H + k * 600)
        event("t_000000a7", "unblocked", None, at=now - 4 * H + k * 600 + 60)
    event("t_000000a7", "blocked", {"reason": "same wall"}, at=now - 60)
    task("t_000000a8", "ready", created=now - 3 * H)
    task("t_000000b1", "running", started_at=now - 5 * H, claim_lock=f"{host}:99999", claim_expires=now - 2 * H,
         worker_pid=999999)
    open_run = conn.execute("INSERT INTO task_runs (task_id, profile, status, claim_lock, started_at) VALUES "
                            "('t_000000b1', 'worker', 'running', ?, ?)", (f"{host}:99999", now - 5 * H)).lastrowid
    conn.execute("UPDATE tasks SET current_run_id = ? WHERE id = 't_000000b1'", (open_run,))
    event("t_000000b1", "spawned", {"pid": 999998, "started_at": "unverified"}, run=open_run)
    task("t_000000b2", "triage", assignee=None)
    task("t_000000b3", "review")
    event("t_000000b3", "completion_blocked_hallucination", {"phantom_cards": ["t_dead0001"]}, at=now - 20)
    event("t_000000b3", "suspected_hallucinated_references", {"phantom_refs": ["t_dead0003"]}, at=now - 10)
    task("t_000000b4", "blocked", consecutive_failures=1, last_failure_error="401 invalid api key")
    event("t_000000b4", "gave_up", {"terminal_provider": True})
    task("t_000000b5", "done", result="the result\nsecond line", completed_at=now - 3)
    run("t_000000b5", "completed", summary="summary line one\ntwo")
    conn.execute("INSERT INTO task_comments (task_id, author, body, created_at)"
                 " VALUES ('t_000000b5', 'me', 'a note', ?)",
                 (now - 4,))
    conn.commit()
    ids = [r[0] for r in conn.execute("SELECT id FROM tasks ORDER BY id")]
    conn.close()
    return ids


@pytest.fixture(scope="module")
def homes(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    base = tmp_path_factory.mktemp("reads")
    built = base / "built"
    built.mkdir()
    (base / "user").mkdir()
    assert _run("main", built, ["kanban", "init"])[0] == 0
    _fill(built / "kanban.db")
    logs = built / "kanban" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "t_000000b5.log").write_text("line one\nline two\nlast line without newline")
    out = {}
    for side in ("main", "new"):
        shutil.copytree(built, base / side, symlinks=True)
        out[side] = base / side
    return out


TASKS = ("t_000000a1", "t_000000a2", "t_000000a3", "t_000000a4", "t_000000a6", "t_000000a7", "t_000000a8",
         "t_000000b1", "t_000000b2", "t_000000b3", "t_000000b4", "t_000000b5", "t_nosuch")
COMMANDS = (
    ["kanban", "diagnostics"], ["kanban", "diagnostics", "--json"], ["kanban", "diagnostics", "--severity", "critical"],
    ["kanban", "stats"], ["kanban", "stats", "--json"], ["kanban", "assignees"], ["kanban", "assignees", "--json"],
    ["kanban", "log", "t_000000b5"], ["kanban", "log", "t_000000b5", "--tail", "12"], ["kanban", "log", "t_nosuch"],
    *(["kanban", "show", t] for t in TASKS), *(["kanban", "show", t, "--json"] for t in TASKS[:-1]),
    *(["kanban", "diagnostics", "--task", t] for t in TASKS),
)


@pytest.mark.parametrize("argv", COMMANDS, ids=[" ".join(c[1:]) for c in COMMANDS])
def test_read_verb_matches_main(homes: dict[str, Path], argv: list[str]) -> None:
    got = {side: _run(side, home, argv) for side, home in homes.items()}
    clean = {side: (code, _clean(out, homes[side]), _clean(err, homes[side])) for side, (code, out, err) in got.items()}
    assert clean["new"] == clean["main"]
