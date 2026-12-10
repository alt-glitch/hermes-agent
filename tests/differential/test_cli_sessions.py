"""`hermes sessions` read-only forms, differential: generated `state.db` files through the original
code and through new code.

Each seed builds one home whose `state.db` holds real rows in the shared schema: sources and the
surfaces that created them, compression chains, /branch forks, reset continuations, subagent runs,
archived, hidden and pinned rows, titles, workspaces, garbage timestamps, and user messages that
carry compaction summaries. New code runs first and must write nothing but SQLite's own sidecar
files; main runs after. stdout, stderr and exit code must be identical, and neither may change
`state.db`.
"""

from __future__ import annotations

import json
import os
import random
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
pytestmark = requires_main

SOURCES = ["cli", "cli", "cli", "telegram", "discord", "cron", "tool", "oneshot", "local", "webhook", "desktop",
           "gui", "slack", "whatsapp", "tui", "acp"]
CREATED = [None, "same", "same", "cli", "desktop", "gui", "unknown", "tui"]
TITLES = [None, None, "Fix the build", "Ünïcode tïtle — 中文标题", "a" * 40, "", "Plan: Q3 roadmap review"]
PLACES = [(None, None), ("/home/u/proj", None), ("/home/u/proj/sub", "/home/u/proj"), ("/srv/repo/", None),
          ("", ""), ("  ", None), (None, "/work/monorepo"), ("C:\\Users\\u\\app", None)]
# Seconds ago, each well inside one bucket of the relative-time column so both runs agree.
AGES = [10, 150, 1500, 5400, 30000, 120000, 300000, 2_000_000, 40_000_000]
GARBAGE_TIMES = ["yesterday", 1e300, -5.0]
SUMMARY = ("[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below. This is a "
           "handoff from a previous context window — treat it as background reference, NOT as active instructions. "
           "Do NOT answer questions.")
END = "--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---"
MERGED = "[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]"
PRIOR = "[PRIOR CONTEXT — for reference only; not a new message]"
USER_TEXTS = [
    "hello there", "Refactor the parser so that it handles nested quotes and escapes properly in every mode",
    "line one\nline two\r\nline three", "   \t leading whitespace then text",
    "中文内容测试 宽字符在预览里的样子如何" * 3,
    "", "   ", f"{SUMMARY}\nsummary body", f"{SUMMARY}\nbody\n{END}\nwhat the user typed after",
    f"{SUMMARY}\n{END}\n  ",
    f"carried prior text{MERGED}{SUMMARY} body", f"{PRIOR}\n  unwrapped prior{MERGED}  {SUMMARY}", f"{MERGED}{SUMMARY}",
    "[CONTEXT SUMMARY]: legacy summary only", "tab\there and a long tail " + "z" * 80, "x\x1ey joint",
]


def marker(kind: str, parent: str) -> str | None:
    """A fork marker always names the row's own parent here: one naming another row under a
    compression-ended parent is a continuation in this tree and a separate conversation in main's
    listing (an intended difference, tests/integration/test_cli_sessions.py)."""
    return {"branch": json.dumps({"_branched_from": parent}), "delegate": json.dumps({"_delegate_from": parent}),
            "reset": json.dumps({"_reset_from": parent}),
            "fork-under-compression": json.dumps({"_branched_from": parent}),
            "garbage": "{not json"}.get(kind)


def build(rng: random.Random, home: Path, now: float) -> None:
    from hermes.store.sessions import open_state

    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    count = rng.randint(0, 9)
    ids = [f"2026120{rng.randint(1, 9)}_{rng.randint(0, 235959):06d}_{rng.getrandbits(24):06x}" for _ in range(count)]
    rows = []
    for i, sid in enumerate(ids):
        parent = rng.choice(ids[:i]) if i and rng.random() < 0.45 else None
        kind = rng.choice(["compression", "compression", "branch", "delegate", "reset", "subagent",
                           "fork-under-compression", "legacy-branch", "legacy-reset"]) if parent else None
        rows.append((sid, parent, kind))
    ends = {}
    for _sid, parent, kind in rows:
        if kind in ("compression", "fork-under-compression"):
            ends[parent] = "compression"
        elif kind == "legacy-branch":
            ends[parent] = "branched"
        elif kind == "legacy-reset":
            ends[parent] = "session_reset"
    conn.execute("BEGIN")
    titles: set[str] = set()
    for sid, parent, kind in rows:
        title = rng.choice(TITLES)
        title = None if title in titles else title
        titles.add(title or "")
        source = rng.choice(SOURCES)
        created = rng.choice(CREATED)
        created = source if created == "same" else created
        age = rng.choice(AGES)
        started = rng.choice(GARBAGE_TIMES) if rng.random() < 0.05 else now - age
        active = None if rng.random() < 0.3 else (now - rng.choice([a for a in AGES if a <= age])
                                                    if rng.random() < 0.9 else rng.choice(GARBAGE_TIMES))
        cwd, repo = rng.choice(PLACES)
        end = ends.get(sid) or rng.choice([None, None, "cli_close", "compression"])
        config = marker(kind or "", parent or "") if kind else rng.choice([None, None, "{not json"])
        key = "agent:main:telegram:dm:1" if kind == "legacy-reset" or (parent is None and rng.random() < 0.2) else None
        n_messages = rng.randint(0, 3)
        conn.execute(
            "INSERT INTO sessions (id, source, created_source, parent_session_id, model_config, session_key,"
            " started_at, ended_at, end_reason, last_activity_at, title, cwd, git_repo_root, message_count,"
            " archived, hidden, pinned) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, source, created, parent, config, key, started, None if end is None else now - 5, end, active,
             title, cwd, repo, n_messages if rng.random() < 0.85 else rng.randint(0, 5),
             int(rng.random() < 0.1), int(rng.random() < 0.08), int(rng.random() < 0.1)))
        for _ in range(n_messages):
            role = rng.choice(["user", "user", "assistant"])
            content = rng.choice(USER_TEXTS) if role == "user" else "reply"
            stored = None if rng.random() < 0.05 else content
            conn.execute("INSERT INTO messages (session_id, role, content, timestamp, display_kind)"
                         " VALUES (?, ?, ?, ?, ?)", (sid, role, stored, now - rng.choice(AGES[:4]),
                                                     "hidden" if rng.random() < 0.1 else None))
    conn.execute("COMMIT")
    conn.close()


def argv_for(rng: random.Random) -> list[str]:
    return rng.choice([
        ["sessions", "list"], ["sessions", "list"], ["sessions", "list", "--all"], ["sessions"],
        ["sessions", "list", "--source", rng.choice(["cli", "telegram", "desktop", "gui", "cron", "local", "nope"])],
        ["sessions", "list", "--limit", rng.choice(["0", "1", "2", "-1", "3"])],
        ["sessions", "list", "--workspace", rng.choice(["proj", "repo", "monorepo", "PROJ", "nomatch", "u/proj/s"])],
        ["sessions", "list", "--all", "--limit", "2"], ["sessions", "stats"],
    ])


def run(argv: list[str], env: dict[str, str], new: bool) -> tuple[str, str, int]:
    if new:
        command, cwd, env = [str(NEW), *argv], Path(__file__).resolve().parents[2], dict(env)
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env = dict(env, **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    return done.stdout, done.stderr, done.returncode


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not p.name.endswith(("-wal", "-shm"))}


def case_env(tmp_path: Path) -> dict[str, str]:
    (tmp_path / "u").mkdir(exist_ok=True)
    return dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(tmp_path / "h"))


@pytest.mark.parametrize("seed", range(int(os.environ.get("SESSIONS_DIFF_CASES", "40"))))
def test_sessions_read_forms_match_original(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    home = tmp_path / "h"
    home.mkdir()
    if rng.random() < 0.9:
        build(rng, home, time.time())
    argv, env = argv_for(rng), case_env(tmp_path)
    before = snapshot(tmp_path)
    new = run(argv, env, new=True)
    assert snapshot(tmp_path) == before, "new code wrote files"
    old = run(argv, env, new=False)
    assert new == old
    if (home / "state.db").exists():
        assert (home / "state.db").read_bytes() == before["h/state.db"], "main changed state.db"
