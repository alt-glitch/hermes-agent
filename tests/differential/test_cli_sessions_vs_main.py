"""`hermes sessions` read forms and changes, differential: generated `state.db` files through the original
code and through new code.

Each seed builds one home whose `state.db` holds real rows in the shared schema: sources and the
surfaces that created them, compression chains, /branch forks, reset continuations, subagent runs,
archived, hidden and pinned rows, titles, workspaces, garbage timestamps, and user messages that
carry compaction summaries. New code runs first and must write nothing but SQLite's own sidecar
files; main runs after. stdout, stderr and exit code must be identical, and neither may change
`state.db`. A change (rename, pin, unpin, delete) runs on two copies of one home, one per tree:
the output and what each leaves in `state.db` and `sessions/` must be the same.
"""

import json
import os
import random
import shutil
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
# A first user row that is a `/skill` invocation or a channel's auto-loaded skill (main's scaffolds): the list
# shows it as typed. Found on a real home, where `sessions list` refused the whole listing over one such row.
INVOKED = ('[IMPORTANT: The user has invoked the "{name}" skill, indicating they want you to follow its '
           "instructions. The full skill content is loaded below.]\n\n{body}")
INSTRUCTION = "\n\nThe user has provided the following instruction alongside the skill invocation: {text}"
AUTO = ('[IMPORTANT: The "{name}" skill is auto-loaded. Follow its instructions for this session.]\n\n{body}\n\n'
        "[Skill directory: /s] then run them with the terminal tool using the absolute path.\n\n{text}")
USER_TEXTS += [
    INVOKED.format(name="work", body="# Work\nDo the work.") + INSTRUCTION.format(text="fix the title leak"),
    INVOKED.format(name="work", body="# Work\nDo the work."),
    INVOKED.format(name="long", body="lorem ipsum " * 120) + INSTRUCTION.format(text="after a long body")
    + "\n\n[Runtime note: x]",
    INVOKED.format(name="/clean /work", body="").replace(" skill,", " skill bundle,")
    + "\nUser instruction: tidy up\n\n[Loaded as part of the stacked skill invocation \"clean\".]",
    AUTO.format(name="triage", body="Triage body.", text="please triage this"),
    AUTO.format(name="triage", body="Triage body.", text=""),
    INVOKED.format(name="x", body="y").lower(),
]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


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
    for sid in ids:
        if rng.random() < 0.3:
            for name in rng.sample([f"{sid}.json", f"{sid}.jsonl", f"session_{sid}.json", f"request_dump_{sid}_1.json",
                                    f"request_dump_{sid}_.json", f"{sid}.txt"], 3):
                write(home / "sessions" / name, "{}")


def argv_for(rng: random.Random) -> list[str]:
    return rng.choice([
        ["sessions", "list"], ["sessions", "list"], ["sessions", "list", "--all"], ["sessions"],
        ["sessions", "list", "--source", rng.choice(["cli", "telegram", "desktop", "gui", "cron", "local", "nope"])],
        ["sessions", "list", "--limit", rng.choice(["0", "1", "2", "-1", "3"])],
        ["sessions", "list", "--workspace", rng.choice(["proj", "repo", "monorepo", "PROJ", "nomatch", "u/proj/s"])],
        ["sessions", "list", "--all", "--limit", "2"], ["sessions", "stats"], ["sessions", "pinned"],
        ["sessions", "pinned", "--json"],
    ])


def run(argv: list[str], env: dict[str, str], new: bool, stdin: str | None = None) -> tuple[str, str, int]:
    if new:
        command, cwd, env = [str(NEW), *argv], Path(__file__).resolve().parents[2], dict(env)
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env = dict(env, **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, input=stdin, stdin=subprocess.DEVNULL if stdin is None else None,
                          capture_output=True, text=True, timeout=120, check=False)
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


TITLES_TYPED = [["Fresh", "title"], ["Fix the build"], ["a" * 101], ["   "], ["\u200b"], ["two\nlines"], ["Bot Chat"],
                ["  spaced   out  "], ["Ünïcode", "tïtle", "—", "中文标题"], ["tab\there"]]


def change_argv(rng: random.Random, ids: list[str]) -> list[str]:
    def pick() -> str:
        if not ids or rng.random() < 0.15:
            return rng.choice(["nope", "2026", "2026120"])
        sid = rng.choice(ids)
        return sid if rng.random() < 0.7 else sid[:rng.randint(4, len(sid) - 1)]

    return rng.choice([
        ["sessions", "rename", pick(), *rng.choice(TITLES_TYPED)],
        ["sessions", "rename", pick(), *rng.choice(TITLES_TYPED)],
        ["sessions", "pin", *[pick() for _ in range(rng.randint(1, 3))]],
        ["sessions", "unpin", pick()],
        ["sessions", "delete", pick(), "--yes"], ["sessions", "delete", pick(), "--yes"],
        ["sessions", "delete", pick()],
    ])


def store_state(home: Path) -> tuple[list[tuple], list[tuple], list[str], list[str]]:
    """What a change may touch, without what either tree stamps on open (profile, revisions)."""
    if not (home / "state.db").exists():
        return [], [], [], sorted(os.listdir(home / "sessions")) if (home / "sessions").is_dir() else []
    conn = sqlite3.connect(home / "state.db")
    try:
        sessions = conn.execute("SELECT id, title, title_source, pinned, hidden, archived, parent_session_id"
                                " FROM sessions ORDER BY id").fetchall()
        messages = conn.execute("SELECT id, session_id FROM messages ORDER BY id").fetchall()
        meta = [k for (k,) in conn.execute("SELECT key FROM state_meta WHERE key GLOB 'gateway.*' ORDER BY key")]
    finally:
        conn.close()
    files = sorted(os.listdir(home / "sessions")) if (home / "sessions").is_dir() else []
    return sessions, messages, meta, files


@pytest.mark.parametrize("seed", range(int(os.environ.get("SESSIONS_DIFF_CASES", "40"))))
def test_sessions_changes_match_original(seed: int, tmp_path: Path) -> None:
    rng = random.Random(10_000 + seed)
    base = tmp_path / "base" / "h"
    base.mkdir(parents=True)
    if rng.random() < 0.95:
        build(rng, base, time.time())
    ids = [r[0] for r in store_state(base)[0]]
    argv = change_argv(rng, ids)
    results = []
    for new in (True, False):
        case = tmp_path / ("new" if new else "old")
        shutil.copytree(base, case / "h")
        results.append((run(argv, case_env(case), new), store_state(case / "h")))
    if results[0][0][2] == 69:  # a form this build does not have says so and changes nothing
        assert results[0][1] == store_state(base)
        pytest.skip(results[0][0][1].strip())
    assert results[0] == results[1]


# What a person (or a script) types at browse's prompt away from a terminal; never a valid number, which would
# resume a conversation (a REPL against no model).
ANSWERS = [None, "", "q\n", "quit\n", "abc\n", "0\n", "99\n", "-1\n", "abc\n0\n\n", " 1_000 \nexit\n"]


@pytest.mark.parametrize("seed", range(int(os.environ.get("SESSIONS_DIFF_CASES", "40"))))
def test_sessions_browse_matches_original(seed: int, tmp_path: Path) -> None:
    """`sessions browse` with no terminal: `main`'s curses picker cannot start, so it prints its numbered list
    and reads the choice from stdin. Rows, status tags, counts, the prompt and every refusal must match."""
    rng = random.Random(20_000 + seed)
    home = tmp_path / "h"
    home.mkdir()
    if rng.random() < 0.9:
        build(rng, home, time.time())
    scope = rng.choice([[], [], ["--all"], ["--source", rng.choice(["cli", "telegram", "local"])],
                        ["--limit", rng.choice(["0", "1", "2", "-1"])], ["--all", "--limit", "3"]])
    argv = ["sessions", "browse", *scope]
    stdin, env = rng.choice(ANSWERS), case_env(tmp_path)
    before = snapshot(tmp_path)
    new = run(argv, env, new=True, stdin=stdin)
    assert snapshot(tmp_path) == before, "new code wrote files"
    assert new == run(argv, env, new=False, stdin=stdin)


def archive_argv(rng: random.Random) -> list[str]:
    broad = [["--newer-than", "400d"], ["--min-messages", "1"], ["--older-than", "1m"], ["--max-tokens", "0"]]
    picks = rng.choice([
        *broad, *broad, [], ["--source", rng.choice(SOURCES)], ["--title", rng.choice(["build", "a", "Q3", "nomatch"])],
        ["--older-than", rng.choice(["1h", "2d", "1", "30m"])], ["--newer-than", rng.choice(["1h", "30d", "1w"])],
        ["--min-messages", rng.choice(["0", "1", "2"])], ["--max-messages", "1"], ["--end-reason", "cli_close"],
        ["--cwd", rng.choice(["/home/u/proj", "/srv/repo", "C:\\Users"])], ["--older-than", "nope"],
        ["--after", "1h", "--before", "2h"], ["--source", "cli", "--older-than", "1h"],
    ])
    flags = rng.choice([["--yes"], ["--yes"], ["--dry-run"], [], ["-y", "--include-open"],
                        ["--dry-run", "--include-open"]])
    return ["sessions", "archive", *picks, *flags]


def archive_state(home: Path) -> tuple[list[tuple], list[str], list[str]]:
    if not (home / "state.db").exists():
        return [], [], []
    conn = sqlite3.connect(home / "state.db")
    try:
        sessions = conn.execute("SELECT id, archived, auto_archived, pinned, hidden, title, runtime_revision"
                                " FROM sessions ORDER BY id").fetchall()
        meta = [k for (k,) in conn.execute("SELECT key FROM state_meta WHERE key GLOB 'gateway.*' ORDER BY key")]
    finally:
        conn.close()
    files = sorted(os.listdir(home / "sessions")) if (home / "sessions").is_dir() else []
    return sessions, meta, files


@pytest.mark.parametrize("seed", range(int(os.environ.get("SESSIONS_DIFF_CASES", "40"))))
def test_sessions_archive_matches_original(seed: int, tmp_path: Path) -> None:
    """`sessions archive`: the same selection, notes, listing, refusals and rows hidden, on two copies of one
    home (no answer on stdin: an unconfirmed run changes nothing and exits 1)."""
    rng = random.Random(30_000 + seed)
    base = tmp_path / "base" / "h"
    base.mkdir(parents=True)
    if rng.random() < 0.95:
        build(rng, base, time.time())
    argv = archive_argv(rng)
    results = []
    for new in (True, False):
        case = tmp_path / ("new" if new else "old")
        shutil.copytree(base, case / "h")
        results.append((run(argv, case_env(case), new), archive_state(case / "h")))
    assert results[0] == results[1]
