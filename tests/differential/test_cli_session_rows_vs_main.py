"""What a conversation at this terminal leaves in `state.db`, differential: the same scripted chats through
main and through new code in one home each (main's REPL and this build's terminal UI, bare `hermes`, each in a pty;
`chat -q`; resume and `--continue` across the two kinds), then every `sessions` row compared column by column. The
terminal UI files a conversation at this terminal as main's REPL did (source `cli`, main's prompt's end stamps), so
main's REPL stays the comparison.

A row is compared after normalization: ids become their order of first appearance (`S1`, `S2`, ...), times
become `<time>` (or stay None), the run directory and the fake provider's port are replaced. Columns that
depend on the install rather than on the chat (`tool_names`: the hash of the tool surface each build
offers) are left out; columns the rewrite does not write yet are named in `OWED` with their owner, and are
reported, not compared, so the comparison of everything else stays strict.

Not covered: rows a gateway, main's Ink TUI or the desktop make; `messages` rows (test_cli_tui_vs_main compares
what the model received); compression continuations.
"""

import hashlib
import json
import re
import shutil
import sqlite3
from pathlib import Path

import pytest
from main_tree import requires_main
from tests.differential.intended import translate
from tests.differential.pty_pair import (
    NEEDS_UI,
    Scenario,
    Side,
    cleaner,
    drive,
    prepare_home,
    run_plain,
    stop_daemons,
)
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("linux"), NEEDS_UI]

TURN = (("ready", None), ("type", "hello"), ("keys", ("enter",)), ("wait", "Hello there, friend."),
        ("requests", 1), ("idle", 800))
EXIT = (("keys", ("ctrl-d",)), ("exit", None))
NO_CONFIRM = "approvals:\n  destructive_slash_confirm: false\n"
SECOND = (("type", "and again"), ("keys", ("enter",)), ("wait", "Second answer."), ("idle", 800))
NEW = (("type", "/new"), ("keys", ("enter",)), ("idle", 1000))
SCRIPT = ({"text": "Hello there, friend."}, {"text": "Second answer."}, {"text": "Third answer."},
          {"text": "Fourth answer."})

# Each case: runs in one home, in order. ("repl", argv, steps) in a pty (main's REPL, this build's terminal UI);
# ("plain", argv) without one.
CASES: dict[str, tuple[tuple, ...]] = {
    "repl-turn-exit": (("repl", (), (*TURN, *EXIT)),),
    "chat-q": (("plain", ("chat", "-q", "hello")),),
    "repl-new": (("repl", (), (*TURN, *NEW, *SECOND, *EXIT)),),
    "continue-a-chat-q-in-the-repl": (("plain", ("chat", "-q", "hello")), ("repl", ("--continue",), (
        ("ready", None), *SECOND, *EXIT))),
    "continue-a-repl-chat-with-chat-q": (("repl", (), (*TURN, *EXIT)), ("plain", ("chat", "-q", "and again", "-c"))),
    "resume-a-repl-chat-in-the-repl": (("repl", (), (*TURN, *EXIT)), ("repl", ("--resume", "latest"), (
        ("ready", None), *SECOND, *EXIT))),
}

LEFT_OUT = {"tool_names": "the hash of the tool surface each build offers (tools lead's table, not the chat)"}
# Columns main writes that the rewrite does not yet; reported by `test_owed_columns_are_still_owed`.
OWED = {
    "runtime_revision": "main's gateway session authority counts its runtime claims (agent/store)",
    "runtime_generation": "the same",
    "cost_status": "main stamps `unknown` with the first usage of an unpriced route (agent: usage report)",
    "cost_source": "main stamps `none` with it (agent)",
    "last_activity_provenance": "main's activity bookkeeping (`unknown` for a local chat) (store)",
    "model_config": "main keeps `_usage_anchor` (the last prompt's token counts) there (agent)",
    "estimated_cost_usd": "main stamps 0.0 with cost_status (agent)",
    "last_activity_description": "main stamps '' with its activity bookkeeping (store)",
    "lineage_root_id": "the rewrite's lineage overlay, being removed (core lead, R3 item 1)",
    "lineage_activity_at": "the same",
}
TIMES = ("started_at", "ended_at", "last_activity_at", "lineage_activity_at")
# The intended difference (`contracts/intended/REASONS.md`, "a chat at this terminal"): `main` routes a chat
# at this terminal through its gateway, beside a creation receipt only that gateway writes; this build files
# it with no route under its surface label, the old local history `main` adopts on its first resume (a
# routed row without the receipt it refuses: `hermes.agent.oneshot.local_chat`,
# `test_agent_main_resumes_ours.py`). `main`'s row is compared as this build files it.
ROUTE = ("chat_id", "chat_type", "origin_json", "session_key")
# Intended differences (`contracts/intended/REASONS.md`, "a conversation `/new` starts at this terminal"), by case and
# row: the value main leaves empty that this build files, compared as filed here only where main's is empty.
INTENDED: dict[tuple[str, int], dict[str, object]] = {("repl-new", 2): {"cwd": "$RUN/work"}}


def as_filed_here(row: dict[str, object]) -> dict[str, object]:
    if not str(row.get("session_key") or "").startswith("agent:main:local:dm:"):
        return row
    source = row["created_source"] if row.get("source") == "local" else row.get("source")
    return {**row, **dict.fromkeys(ROUTE), "source": source}


def run_case(main: bool, name: str, root: Path) -> list[dict[str, object]]:
    run = root / name / "run"
    run.mkdir(parents=True)
    server = fake_provider.serve([dict(s) for s in SCRIPT], run / "requests.jsonl")
    side = Side(main=main, run=run, port=server.server_address[1])
    clean = cleaner(run)
    try:
        # Decide the startup prompt explicitly on both sides. On a nearly full disk
        # the resumed terminal otherwise waits for a pruning choice instead of a turn.
        config = NO_CONFIRM + "sessions:\n  auto_prune: false\n"
        prepare_home(side, Scenario((), config=config))
        for step in CASES[name]:
            if step[0] == "plain":
                run_plain(side, list(step[1]), clean)
            else:
                drive(side, step[2], list(step[1]), clean)
                stop_daemons(run)
                assert side.frames[-1].startswith("=== exit status 0"), side.frames[-1]
    finally:
        server.shutdown()
        server.server_close()
        stop_daemons(run)
    rows = session_rows(run / "home" / "state.db", run, main=main)
    run.rename(run.with_name("main" if main else "new"))
    return rows


def session_rows(db: Path, run: Path, *, main: bool) -> list[dict[str, object]]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        found = [dict(row) for row in conn.execute("SELECT * FROM sessions ORDER BY started_at")]
        for row in found:
            # Compare the stored prompt, including its digest, after the documented notice translation.
            digest = row["system_prompt_hash"]
            if digest is None:
                continue
            prompt, = conn.execute("SELECT prompt FROM system_prompts WHERE hash = ?", (digest,)).fetchone()
            assert hashlib.sha256(prompt.encode()).hexdigest() == digest
            if main:
                row["system_prompt_hash"] = hashlib.sha256(translate(prompt).encode()).hexdigest()
    finally:
        conn.close()
    names: dict[str, str] = {}

    def ids(text: str) -> str:
        def label(match: re.Match[str]) -> str:
            return names.setdefault(match.group(0), f"S{len(names) + 1}")
        return re.sub(r"local-[0-9a-f]{64}|\d{8}_\d{6}_[0-9a-f]{6}", label, text)

    def value(column: str, raw: object) -> object:
        if raw is None or column not in TIMES:
            text = raw if not isinstance(raw, str) else ids(raw.replace(str(run), "$RUN"))
            return re.sub(r"127\.0\.0\.1:\d+", "127.0.0.1:$PORT", text) if isinstance(text, str) else text
        return "<time>"

    return [{column: value(column, raw) for column, raw in row.items() if column not in LEFT_OUT} for row in found]


def split(rows: list[dict[str, object]]) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    compared = [{k: v for k, v in row.items() if k not in OWED} for row in rows]
    owed = [{k: v for k, v in row.items() if k in OWED} for row in rows]
    return compared, owed


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[list, list]]:
    return {}


@pytest.mark.parametrize("name", list(CASES))
def test_session_rows_match_main(name: str, tmp_path: Path, results: dict[str, tuple[list, list]]) -> None:
    root = tmp_path
    stop_daemons(root / name)
    if (root / name).exists():
        shutil.rmtree(root / name)
    theirs, ours = run_case(True, name, root), run_case(False, name, root)
    results[name] = (theirs, ours)
    (root / name / "rows.json").write_text(json.dumps({"main": theirs, "new": ours}, indent=1, default=str))
    (main_rows, _), (new_rows, _) = split([as_filed_here(row) for row in theirs]), split(ours)
    assert len(new_rows) == len(main_rows), f"{name}: {len(main_rows)} rows in main, {len(new_rows)} here"
    for n, (a, b) in enumerate(zip(main_rows, new_rows, strict=True), start=1):
        a = {**a, **{k: v for k, v in INTENDED.get((name, n), {}).items() if a.get(k) is None}}
        differ = {k: (a.get(k), b.get(k)) for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}
        assert not differ, f"{name}, row {n}: (main, new) per column: {differ}"
