"""`hermes sessions export --format jsonl`, differential: generated `state.db` files through the original
code and through new code.

Each seed builds one home as the `sessions` differential does (sources, compression chains, forks,
resets, subagent runs, archived, hidden and pinned rows, garbage timestamps) and then gives its rows
what a backup must carry byte for byte: tool calls (valid, an object, broken JSON), reasoning
fields, structured content behind the JSON marker (valid and broken), display metadata (an object,
double-encoded, an array, broken), NULL content, every visibility (live, compaction-archived,
rewound), summary rows, prompts and tools[] stored by hash, fork markers in `model_config`, and the
columns the selection flags read (model, provider, branch, chat, user, tokens, cost, tool calls).

One command runs per seed: a bare export, one session by id or prefix (unknown and ambiguous
too), a selection with or without `--dry-run`, to stdout, a file, an existing directory or a new
one, and with `sessions.max_export_messages` set. New code runs first, its output files are read
and removed, then main runs with the same paths. stdout, stderr, exit code and the files written
must be identical, and neither tree may change `state.db`.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from main_tree import environment, hermes, requires_main
from test_cli_sessions_vs_main import CAPTURE, NEW, build

pytestmark = requires_main

CALLS = [None, None, '[{"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]',
         '[{"id": "a"}, {"id": "b"}, {"id": "c"}]', '{"id": "solo"}', "not json", "[]", '"text"']
CONTENTS = [None, "plain reply", "Ünïcode — 中文 ✓ \U0001f600", "\x00json:[{\"type\": \"text\", \"text\": \"hi\"}]",
            "\x00json:{broken", "\x00json:\"just text\"", "tab\tand\nnewline \\ backslash \"quote\"", "",
            "\x00json:[{\"type\": \"image_url\", \"image_url\": {\"url\": \"data:x\"}}]"]
METADATA = [None, None, '{"task_count": 2}', json.dumps(json.dumps({"double": True})), "[1, 2]", "{broken", '"s"']
STAMPS = ["yesterday", 1e300, -1.0, "1700000000.5", 0.0, 4_200_000_001.0]
PROMPTS = [("hash-p", "You are Hermes.\nBe brief."), ("hash-t", '[{"name": "read"}]')]
CONFIGS = [None, '{"_reset_from": " parent-x "}', '{"_branched_from": "b-1", "_reset_from": ""}', "[1]",
           '{"_reset_from": 5}', "{not json"]


def enrich(rng: random.Random, home: Path) -> list[str]:
    """Give the built rows the shapes a backup carries; the ids, oldest first."""
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    conn.execute("BEGIN")
    conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)", PROMPTS)
    ids = [r[0] for r in conn.execute("SELECT id FROM sessions ORDER BY rowid")]
    for sid in ids:
        conn.execute(
            "UPDATE sessions SET model = ?, billing_provider = ?, git_branch = ?, user_id = ?, chat_id = ?,"
            " chat_type = ?, input_tokens = ?, output_tokens = ?, actual_cost_usd = ?, estimated_cost_usd = ?,"
            " tool_call_count = ?, system_prompt_hash = ?, system_prompt = ?, tool_names = ?,"
            " model_config = COALESCE(?, model_config), end_reason = COALESCE(?, end_reason) WHERE id = ?",
            (rng.choice([None, "anthropic/claude-sonnet-4", "gpt-5-mini", "Hermes-4"]),
             rng.choice([None, "OpenRouter", "anthropic", "nous"]), rng.choice([None, "main", "feat/Export_x"]),
             rng.choice([None, "u1", "u2"]), rng.choice([None, "c-9", "-100"]), rng.choice([None, "dm", "group"]),
             rng.choice([0, 10, 5000]), rng.choice([0, 7, 90000]), rng.choice([None, 0.25, 3.0]),
             rng.choice([None, 0.01, 1.5]), rng.choice([0, 1, 12]), rng.choice([None, "hash-p", "gone"]),
             rng.choice([None, "inline prompt"]), rng.choice([None, "hash-t", "stored-not-a-hash"]),
             rng.choice([None, None, *CONFIGS]), rng.choice([None, None, "user_exit", "startup_orphan_reap"]), sid))
        for _ in range(rng.choice([0, 0, 1, 2, 4])):
            stamp = rng.choice(STAMPS) if rng.random() < 0.15 else time.time() - rng.randint(5, 9_000_000)
            role = rng.choice(["user", "assistant", "assistant", "tool", "system", "weird"])
            conn.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp,"
                " token_count, finish_reason, reasoning, reasoning_content, reasoning_details, codex_reasoning_items,"
                " platform_message_id, observed, active, compacted, _compressed_summary, api_content, display_kind,"
                " display_metadata) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, role, rng.choice(CONTENTS), "call-1" if role == "tool" else None,
                 rng.choice(CALLS) if role == "assistant" else None, "read" if role == "tool" else None, stamp,
                 rng.choice([None, 42]), rng.choice([None, "stop", "tool_calls"]),
                 rng.choice([None, "thinking…"]), rng.choice([None, "chain"]),
                 rng.choice([None, '[{"type": "reasoning.text", "text": "x"}]', "{bad"]),
                 rng.choice([None, '[{"id": "rs_1"}]']), rng.choice([None, "m-77"]), rng.choice([0, 1]),
                 rng.choice([1, 1, 1, 0]), rng.choice([0, 0, 1]), rng.choice([0, 0, 1]),
                 rng.choice([None, "api text"]), rng.choice([None, "hidden", "note"]), rng.choice(METADATA)))
    conn.execute("COMMIT")
    conn.close()
    return ids


ISO = ["2026-12-01", "2026-12-09 14:30", "2026-12-09T00:00:00+05:00", "1999-01-01", "not-a-time", "2026-13-01"]
DURATIONS = ["5h", "2d", "30", "1w", "90m", "2 days", "0.5d", "-3", "1.5wk"]


def selection(rng: random.Random, dry: bool) -> list[str]:
    """Selection flags; a dry run prints its time bounds to the minute, so it gets fixed timestamps."""
    times = ISO if dry else ISO + DURATIONS
    picks = rng.sample([
        ["--older-than", rng.choice(times)], ["--newer-than", rng.choice(times)], ["--before", rng.choice(times)],
        ["--after", rng.choice(times)], ["--source", rng.choice(["cli", "telegram", "local", "", "nope"])],
        ["--title", rng.choice(["fix", "ÜNÏ", "a_", "%"])], ["--end-reason", rng.choice(["compression", "cli_close"])],
        ["--cwd", rng.choice(["/home/u/proj", "/home/u/proj/", "/srv", "C:\\Users"])],
        ["--min-messages", rng.choice(["0", "2"])], ["--max-messages", "1"],
        ["--model", rng.choice(["sonnet", "HERMES", ""])], ["--provider", rng.choice(["openrouter", "Nous"])],
        ["--user", "u1"], ["--chat-id", "c-9"], ["--chat-type", "dm"], ["--branch", rng.choice(["export_", "MAIN"])],
        ["--min-tokens", "100"], ["--max-tokens", "5010"], ["--min-cost", rng.choice(["0", "0.5"])],
        ["--max-cost", "1.5"], ["--min-tool-calls", "1"], ["--max-tool-calls", "0"],
    ], rng.choice([1, 1, 2, 3]))
    return [arg for pick in picks for arg in pick]


def argv_for(rng: random.Random, ids: list[str], out: Path) -> list[str]:
    target = rng.choice(["-", "-", str(out / "backup.jsonl"), str(out / "fresh") + "/", str(out),
                         "x.jsonl", "rel-dir/"])

    def pick() -> str:
        if not ids or rng.random() < 0.2:
            return rng.choice(["nope", "2026", "2026120", ""])
        sid = rng.choice(ids)
        return sid if rng.random() < 0.6 else sid[:rng.randint(8, len(sid) - 1)]

    form = rng.choice(["bare", "bare", "id", "id", "id", "select", "select", "dry", "no-output", "bare-dry",
                       "upload", "id-select"])
    argv = ["sessions", "export"]
    if form != "no-output":
        argv.append(target)
    if form in ("id", "no-output", "id-select"):
        argv += ["--session-id", pick()]
    if form in ("select", "dry", "id-select"):
        argv += selection(rng, dry=form == "dry")
    if form in ("dry", "bare-dry"):
        argv.append("--dry-run")
    if form == "upload":  # a trace-only flag: a JSONL export ignores it
        argv += ["--upload", "--lineage", "logical"]
    return argv


def run(argv: list[str], env: dict[str, str], cwd: Path, new: bool) -> tuple[str, str, int]:
    if new:
        command, env = [str(NEW), *argv], dict(env)
    else:
        base = environment()
        command = [str(hermes()), *argv]
        env = dict(env, **{k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    return done.stdout, done.stderr, done.returncode


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def take(*roots: Path) -> list[dict[str, bytes]]:
    """The files under each root, which are then removed so the other tree starts from the same place."""
    found = [files(r) for r in roots]
    for root in roots:
        for child in root.iterdir():
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    return found


def configure(rng: random.Random, home: Path) -> None:
    value = rng.choice(["1", "2", "0", "-4", "abc", "3"])
    if rng.random() < 0.2:
        (home / "config.yaml").write_text(f"sessions:\n  max_export_messages: {value}\n", encoding="utf-8")


@pytest.mark.parametrize("seed", range(int(os.environ.get("SESSIONS_EXPORT_DIFF_CASES", "60"))))
def test_export_matches_original(seed: int, tmp_path: Path) -> None:
    rng = random.Random(70_000 + seed)
    home, out, work = tmp_path / "h", tmp_path / "out", tmp_path / "work"
    for d in (home, out, work, tmp_path / "u"):
        d.mkdir()
    ids: list[str] = []
    if rng.random() < 0.93:
        build(rng, home, time.time())
        ids = enrich(rng, home)
    configure(rng, home)
    argv = argv_for(rng, ids, out)
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(home))
    db_before = (home / "state.db").read_bytes() if (home / "state.db").exists() else None
    home_before = files(home)
    new = run(argv, env, work, new=True)
    # Left out: SQLite's sidecars, and the kernel's copy of the last config.yaml that parsed (`main` keeps it
    # too on every read of a new content, de2d6a1b93).
    assert {k: v for k, v in files(home).items() if not k.endswith(("-wal", "-shm"))
            and not k.startswith("backups/config/config.yaml.good.")} == home_before, "new code wrote into the home"
    new_files = take(out, work)
    if new[2] == 69:  # a form this build does not have says so and writes nothing
        assert new_files == [{}, {}]
        pytest.skip(new[1].strip())
    old = run(argv, env, work, new=False)
    old_files = take(out, work)
    assert new == old, argv
    if os.environ.get("EXPORT_DIFF_SHOW"):
        print("\nCASE", seed, argv[2:], new[2], new[0][:60].replace("\n", " "),
              [len(v.splitlines()) for f in new_files for v in f.values()])
    assert new_files == old_files, argv
    if db_before is not None:
        assert (home / "state.db").read_bytes() == db_before, "main changed state.db"


@pytest.mark.parametrize("argv", [
    ["sessions", "export", "-"], ["sessions", "export"], ["sessions", "export", "-", "--session-id", "x"],
    ["sessions", "export", "-", "--older-than", "bad"],
])
def test_no_state_db_matches_original(argv: list[str], tmp_path: Path) -> None:
    """A profile that never chatted: both say so, and neither creates `state.db`."""
    (tmp_path / "h").mkdir()
    (tmp_path / "u").mkdir()
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(tmp_path / "h"))
    new = run(argv, env, tmp_path, new=True)
    assert not (tmp_path / "h" / "state.db").exists()
    assert new == run(argv, env, tmp_path, new=False)
    assert not (tmp_path / "h" / "state.db").exists()


def test_dry_run_past_one_hundred_matches_original(tmp_path: Path) -> None:
    """A dry run lists 100 rows and counts the rest."""
    home = tmp_path / "h"
    home.mkdir()
    (tmp_path / "u").mkdir()
    from hermes.store.sessions import open_state

    open_state(home).close()
    conn = sqlite3.connect(home / "state.db", isolation_level=None)
    now = time.time()
    conn.executemany("INSERT INTO sessions (id, source, started_at, ended_at) VALUES (?, ?, ?, ?)",
                     [(f"s{i:03d}", ["cli", "", "telegram"][i % 3], now - 9000 + i, now - 100) for i in range(130)])
    conn.close()
    argv = ["sessions", "export", "-", "--after", "2000-01-01", "--dry-run"]
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(home))
    assert run(argv, env, tmp_path, new=True) == run(argv, env, tmp_path, new=False)



FIXED = [
    ["--after", "2026-12-09", "--before", "2026-12-01"], ["--newer-than", "2026-12-09", "--older-than", "2026-12-01"],
    ["--after", "2026-12-01", "--before", "2026-12-01"], ["--older-than", "1999-01-01"], ["--title", "ünï"],
    ["--title", "Ünï"], ["--source", ""], ["--source", "cli", "--dry-run"], ["--cwd", "/home/u/proj", "--dry-run"],
    ["--min-cost", "0", "--max-cost", "0", "--dry-run"], ["--min-messages", "0", "--session-id", "nope"],
    ["--before", "2026-12-09T23:59:59+14:00", "--after", "1970-01-01"], ["--after", "1969-12-31", "--dry-run"],
    ["--older-than", "0"], ["--provider", "OPENROUTER"], ["--branch", "_"], ["--title", "%"],
]


@pytest.mark.parametrize("flags", FIXED, ids=[" ".join(f) for f in FIXED])
def test_selection_forms_match_original(flags: list[str], tmp_path: Path) -> None:
    rng = random.Random(4242)
    home, out = tmp_path / "h", tmp_path / "out"
    for d in (home, out, tmp_path / "u"):
        d.mkdir()
    build(rng, home, time.time())
    enrich(rng, home)
    argv = ["sessions", "export", str(out / "sel.jsonl"), *flags]
    env = dict(CAPTURE, HOME=str(tmp_path / "u"), HERMES_HOME=str(home))
    before = (home / "state.db").read_bytes()
    new = run(argv, env, tmp_path, new=True)
    new_files = take(out)
    assert new == run(argv, env, tmp_path, new=False)
    assert new_files == take(out)
    assert (home / "state.db").read_bytes() == before
