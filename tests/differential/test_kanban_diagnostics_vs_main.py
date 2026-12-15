"""`hermes kanban diagnostics --json` against `main` on the same generated boards.

`main` creates the cards (its schema, its ids); each card is then given a generated history the way workers,
the dispatcher and people leave it in the database: a status, an assignee, failure counts and the last error,
events (blocks with and without a review-required reason, unblocks, a terminal give-up, completions, edits,
blocked completions naming phantom cards, summaries naming unknown ids, claims, promotions), runs with their
outcomes, a parent, a running claim whose worker is gone. Both sides read a copy of that board; the findings
(kind, severity, title, detail, actions, counts, data) must be equal, times masked.

Diagnostics are what a person sees on a card that needs attention (the desktop's board, `hermes kanban show`),
so every rule `main` has must fire, and stay quiet, exactly where `main`'s does (5829fe1378: a finished card is
never flagged for its old failures).
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
HOUR = 3600
STATUSES = ("ready", "todo", "blocked", "running", "done", "archived", "triage", "review")
EVENTS = ("blocked", "blocked_review", "unblocked", "gave_up_terminal", "completed", "edited", "claimed",
          "promoted", "commented", "phantom_cards", "phantom_refs")
OUTCOMES = ("crashed", "spawn_failed", "timed_out", "completed", "reclaimed")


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


def _stop_mains_helpers(root: Path) -> None:
    """`main` leaves helpers running on a home it ran in (its package worker, its gateway launcher) and lets them
    idle out later; stop the ones under this example's homes, as `tests/differential/conftest.py` stops its
    daemons. Only `main`'s own processes: anything of the rewrite left there still fails the run's check."""
    found = []
    for process in psutil.process_iter():
        try:
            home = process.environ().get("HERMES_HOME") if process.uids().real == os.getuid() else None
            command = " ".join(process.cmdline())
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        if home and Path(home).is_relative_to(root) and ("hermes-baseline" in command or "baseline-home" in command):
            found.append(process)
            process.terminate()
    _, alive = psutil.wait_procs(found, timeout=10)
    for process in alive:
        process.kill()


card = st.fixed_dictionaries({
    "status": st.sampled_from(STATUSES),
    "assignee": st.sampled_from((None, "team")),
    "priority": st.sampled_from((0, 0, 5)),
    "failures": st.sampled_from((0, 0, 1, 2, 3, 5)),
    "error": st.sampled_from((None, "worker crashed\nTraceback follows")),
    "hours": st.sampled_from((0, 1, 30)),          # how long ago its last event happened (plus half an hour)
    "events": st.lists(st.sampled_from(EVENTS), max_size=5),
    "runs": st.lists(st.sampled_from(OUTCOMES), max_size=4),
    "parent": st.booleans(),
    "stale_claim": st.booleans(),
})


def _history(db: sqlite3.Connection, index: int, task: str, other: str | None, facts: dict, now: int) -> None:
    at = now - facts["hours"] * HOUR - HOUR // 2
    created = now - 40 * HOUR + index    # cards keep the order they were added in
    db.execute("UPDATE tasks SET status = ?, assignee = ?, priority = ?, consecutive_failures = ?,"
               " last_failure_error = ?, created_at = ? WHERE id = ?",
               (facts["status"], facts["assignee"], facts["priority"], facts["failures"], facts["error"], created,
                task))
    db.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (created, task))
    payloads = {
        "blocked": ("blocked", {"reason": "waiting on the vendor"}),
        "blocked_review": ("blocked", {"reason": "review-required: check the migration"}),
        "unblocked": ("unblocked", {}),
        "gave_up_terminal": ("gave_up", {"terminal_provider": True, "error": "401 invalid api key"}),
        "completed": ("completed", {"summary": "done"}),
        "edited": ("edited", {"fields": ["title"]}),
        "claimed": ("claimed", {}),
        "promoted": ("promoted", {}),
        "commented": ("commented", {"author": "me"}),
        "phantom_cards": ("completion_blocked_hallucination", {"phantom_cards": ["t_deadbeef"]}),
        "phantom_refs": ("suspected_hallucinated_references", {"phantom_refs": ["t_cafebabe"]}),
    }
    for step, name in enumerate(facts["events"]):
        kind, payload = payloads[name]
        db.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, ?, ?, ?)",
                   (task, kind, json.dumps(payload), at - (len(facts["events"]) - step) * 60))
    for step, outcome in enumerate(facts["runs"]):
        started = at - (len(facts["runs"]) - step) * 600
        db.execute("INSERT INTO task_runs (task_id, profile, status, started_at, ended_at, outcome, error)"
                   " VALUES (?, 'team', ?, ?, ?, ?, ?)",
                   (task, "done" if outcome == "completed" else "failed", started, started + 300, outcome,
                    None if outcome == "completed" else "it fell over"))
    if facts["parent"] and other is not None:
        db.execute("INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)", (other, task))
    if facts["status"] == "running" and facts["stale_claim"]:
        host = os.uname().nodename
        db.execute("UPDATE tasks SET claim_lock = ?, claim_expires = ?, worker_pid = 2147480000,"
                   " last_heartbeat_at = ? WHERE id = ?", (f"{host}:2147480000:abc", at - 2 * HOUR, at - 2 * HOUR,
                                                           task))


STAMPS = re.compile(r'("(?:first_seen_at|last_seen_at|blocked_at|ready_since|since|expired_at|heartbeat_at|'
                    r'claim_expires|last_heartbeat_at)": )\d+')


def _findings(out: str) -> object:
    data = json.loads(out)
    text = json.dumps(data, sort_keys=True)
    return json.loads(re.sub(r'("(?:age_seconds|expired_seconds)": )\d+', r"\1 0", STAMPS.sub(r"\1 0", text)))


@pytest.fixture(scope="module")
def homes(tmp_path_factory):  # type: ignore[no-untyped-def]
    """One `main` home that builds the boards and one home per side, kept for the module: `main` sets up its
    runtime once per home (and leaves a worker doing it), so every example reuses the same three homes."""
    root = tmp_path_factory.mktemp("board")
    for name in ("built", "main", "new"):
        (root / name).mkdir()
    yield root
    _stop_mains_helpers(root)


def _fresh(home: Path) -> None:
    for path in home.glob("kanban.db*"):
        path.unlink()
    shutil.rmtree(home / "kanban", ignore_errors=True)


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(card, min_size=1, max_size=4))
def test_diagnostics_as_main(homes, cards: list[dict]) -> None:  # type: ignore[no-untyped-def]
    root = homes
    built = root / "built"
    _fresh(built)
    ids = []
    for index in range(len(cards)):
        code, out, err = _run("main", built, ["kanban", "create", f"card {index}", "--json"])
        assert code == 0, err
        ids.append(json.loads(out)["id"])
    now = int(time.time())
    with sqlite3.connect(built / "kanban.db") as db:
        for index, facts in enumerate(cards):
            _history(db, index, ids[index], ids[index - 1] if index else None, facts, now)
    seen = []
    for side in ("main", "new"):
        home = root / side
        _fresh(home)
        for path in built.glob("kanban.db*"):
            shutil.copy2(path, home / path.name)
        code, out, err = _run(side, home, ["kanban", "diagnostics", "--json"])
        seen.append((code, _findings(out) if code == 0 else out, err if code else ""))
    assert seen[0] == seen[1], (cards, seen)
