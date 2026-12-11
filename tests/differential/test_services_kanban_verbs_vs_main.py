"""The kanban verbs that change a board, against `main` on the same board: `main` builds a board (one task per shape
the verbs act on), each side gets a copy, every step runs on both, and stdout, stderr and the exit code must be equal
(ids a step mints and stored times masked); at the end the boards themselves (tasks, links, comments, events with
their payloads, runs) and `board.json` must be equal. The verbs: `hermes kanban` (bare: its help page), `hermes kanban
boards` (bare: the boards list), `hermes kanban list`, `hermes kanban comment`, `hermes kanban assign`, `hermes kanban
link`, `hermes kanban unlink`, `hermes kanban unblock`, `hermes kanban archive`, `hermes kanban create`, `hermes
kanban complete`, `hermes kanban block`, `hermes kanban runs`, `hermes kanban reclaim`, `hermes kanban reassign`,
`hermes kanban boards show`, `hermes kanban boards switch`, `hermes kanban boards rename`, `hermes kanban boards
set-default-workdir`, `hermes kanban set-model`, `hermes kanban edit`, `hermes kanban promote`, `hermes kanban
heartbeat`, `hermes kanban claim`, `hermes kanban init`, `hermes kanban schedule`, `hermes kanban show`, `hermes
kanban daemon` (without `--force`: the deprecation `main` prints) and `hermes kanban dispatch` (`--dry-run`).

The same steps plus copies of the real homes: `_refs/tmp/services-kanban/judge/judge_verbs.py`. Needs
`HERMES_MAIN`. Intended differences (rows in `contracts/intended/REASONS.md`) are not exercised here.
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
ID = re.compile(r"t_[0-9a-f]{8}")
STAMP = re.compile(r'("(?:created|started|completed|ended|scheduled)_(?:at|until)": )\d{9,}')
MINUTE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}")  # a human time: each side prints its own minute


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


def _clean(text: str, home: Path, known: set[str]) -> str:
    minted: dict[str, str] = {}
    lines = [line for line in text.splitlines() if not line.startswith(("Upgraded kanban.db", "⚠ A previous"))]
    out = MINUTE.sub("TIME", STAMP.sub(r"\1TS", "\n".join(lines).replace(str(home), "HOME")))
    return ID.sub(lambda m: m[0] if m[0] in known else minted.setdefault(m[0], f"<new{len(minted)}>"), out)


def _board(home: Path) -> dict[str, object]:
    conn = sqlite3.connect(f"file:{home / 'kanban.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    title = {r["id"]: r["title"] for r in conn.execute("SELECT id, title FROM tasks")}
    times = {"created_at", "started_at", "completed_at", "ended_at", "claim_expires", "last_heartbeat_at", "deadline"}

    def named(value: object) -> object:
        return title.get(value, value) if isinstance(value, str) else value

    def payload(text: str | None) -> str:
        data = json.loads(text) if text else None
        if isinstance(data, dict):
            data = {k: named(v) for k, v in data.items() if k not in times}
        return json.dumps(data, sort_keys=True)

    columns = (
        "status",
        "title",
        "assignee",
        "body",
        "priority",
        "tenant",
        "workspace_kind",
        "workspace_path",
        "branch_name",
        "skills",
        "max_retries",
        "max_runtime_seconds",
        "model_override",
        "provider_override",
        "goal_mode",
        "goal_max_turns",
        "consecutive_failures",
        "block_kind",
        "block_recurrences",
        "created_by",
        "idempotency_key",
        "completion_contract",
        "result",
    )
    board = {
        "tasks": sorted(tuple(r[c] for c in columns) for r in conn.execute("SELECT * FROM tasks")),
        "links": sorted((named(r[0]), named(r[1])) for r in conn.execute("SELECT parent_id, child_id FROM task_links")),
        "comments": sorted(
            (named(r[0]), r[1], r[2]) for r in conn.execute("SELECT task_id, author, body FROM task_comments")
        ),
        "events": [
            (named(r[0]), r[1], payload(r[2]))
            for r in conn.execute("SELECT task_id, kind, payload FROM task_events ORDER BY id")
        ],
        "runs": sorted(
            (named(r[0]), r[1], r[2], r[3])
            for r in conn.execute("SELECT task_id, status, outcome, summary FROM task_runs")
        ),
    }
    conn.close()
    return board


def _steps(ids: dict[str, str]) -> list[list[str]]:
    a, b, c, d, e, f, g, h = (ids[k] for k in "ABCDEFGH")
    k = ["kanban"]
    return [
        k,
        [*k, "boards"],
        [*k, "list"],
        [*k, "comment", a, "hello", "there"],
        [*k, "comment", "t_00000000", "x"],
        [*k, "comment", a, "a long comment body", "--max-len", "5"],
        [*k, "assign", a, "Bob"],
        [*k, "assign", a, "none"],
        [*k, "assign", "t_00000000", "x"],
        [*k, "link", e, a],
        [*k, "link", a, e],
        [*k, "link", a, a],
        [*k, "unlink", e, a],
        [*k, "unlink", e, a],
        [*k, "unblock", d],
        [*k, "unblock", a, d],
        [*k, "list", "--json"],
        [*k, "archive", a],
        [*k, "list"],
        [*k, "archive", a],
        [*k, "archive", "--rm", a, b],
        [*k, "create", "ws", "--workspace", "dir:/tmp/x"],
        [*k, "create", "br", "--branch", "b1"],
        [*k, "create", "rt", "--max-runtime", "5m", "--max-retries", "3", "--priority", "2"],
        [*k, "create", "rt0", "--max-retries", "0"],
        [*k, "create", "sk", "--skill", "a", "--skill", "b", "--skill", "a"],
        [*k, "create", "md", "--model", "m1", "--provider", "p1"],
        [*k, "create", "pv", "--provider", "p1"],
        [*k, "create", "id1", "--idempotency-key", "k1"],
        [*k, "create", "id2", "--idempotency-key", "k1"],
        [*k, "create", "js", "--body", "text", "--json"],
        [*k, "create", "orphan", "--parent", "t_00000000"],
        [*k, "create", "kid", "--parent", e, "--parent", c],
        [*k, "create", "worker", "--assignee", "w9"],
        [*k, "complete", f],
        [*k, "complete", f, "--result", "did it", "--summary", "short"],
        [*k, "complete", f],
        [*k, "complete", g, h, "--summary", "x"],
        [*k, "complete", g, h, "--result", "bulk"],
        [*k, "block", e, "waiting"],
        [*k, "block", e, "--kind", "needs_input"],
        [*k, "unblock", e],
        [*k, "block", e, "again"],
        [*k, "unblock", e],
        [*k, "block", e, "third"],
        [*k, "block", c, "x"],
        [*k, "runs", f],
        [*k, "runs", f, "--json"],
        [*k, "reclaim", e],
        [*k, "reassign", c, "Zed"],
        [*k, "boards", "show"],
        [*k, "boards", "switch", "nope"],
        [*k, "boards", "rename", "default", "Main Board"],
        [*k, "boards", "set-default-workdir", "default", "/tmp/d"],
        [*k, "set-model", g, "m2", "--provider", "p2"],
        [*k, "set-model", g, "none"],
        [*k, "set-model", g, "m3"],
        [*k, "set-model", "t_00000000", "x"],
        [*k, "set-model", g, "", "--provider", "p9"],
        [*k, "edit", g, "--title", "gimel two", "--priority", "5"],
        [*k, "edit", g, "--body", "new body"],
        [*k, "edit", f, "--result", "late result", "--summary", "late summary", "--metadata", '{"k": 1}'],
        [*k, "edit", g, "--result", "x"],
        [*k, "edit", g],
        [*k, "edit", g, "--summary", "s"],
        [*k, "edit", f, "--result", "r", "--metadata", "[1]"],
        [*k, "edit", "t_00000000", "--title", "x"],
        [*k, "promote", c, "--dry-run"],
        [*k, "promote", c, "ready", "now", "--json"],
        [*k, "promote", h],
        [*k, "promote", d, "--ids", e, c],
        [*k, "heartbeat", g],
        [*k, "heartbeat", "t_00000000", "--note", "n"],
        [*k, "claim", "t_00000000"],
        [*k, "claim", h],
        [*k, "init"],
        [*k, "schedule", g, "waiting", "for", "x"],
        [*k, "schedule", g],
        [*k, "unblock", g],
        [*k, "schedule", g, "SCHEDULED_UNTIL=2099-01-01T00:00:00Z", "later"],
        [*k, "schedule", c, "--until", "2099-01-01T09:30"],
        [*k, "schedule", h, "--until", "nonsense"],
        [*k, "schedule", e, "SCHEDULED_UNTIL=bad"],
        [*k, "schedule", "t_00000000", "--ids", e],
        [*k, "show", g, "--json"],
        [*k, "daemon"],
        [*k, "dispatch", "--dry-run"],
        [*k, "dispatch", "--dry-run", "--json"],
        [*k, "list"],
    ]


def test_verbs_as_main(tmp_path: Path) -> None:
    base = tmp_path / "base"
    base.mkdir()
    ids: dict[str, str] = {}
    for key, argv in (
        ("A", ["create", "alpha", "--assignee", "worker1"]),
        ("E", ["create", "epsilon"]),
        ("C", ["create", "gamma", "--triage"]),
        ("D", ["create", "delta", "--initial-status", "blocked"]),
        ("F", ["create", "phi", "--assignee", "w2"]),
        ("G", ["create", "gimel"]),
        ("H", ["create", "eta"]),
    ):
        rc, out, err = _run("main", base, ["kanban", *argv])
        assert rc == 0, err
        ids[key] = ID.findall(out)[0]
    rc, out, _ = _run("main", base, ["kanban", "create", "beta", "--parent", ids["A"]])
    ids["B"] = ID.findall(out)[0]
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        shutil.copytree(base, home)
    known = set(ids.values())
    differences = []
    for argv in _steps(ids):
        got = {side: _run(side, home, argv) for side, home in homes.items()}
        cleaned = {
            side: (rc, _clean(out, homes[side], known), _clean(err, homes[side], known))
            for side, (rc, out, err) in got.items()
        }
        if cleaned["main"] != cleaned["new"]:
            differences.append((argv, cleaned["main"], cleaned["new"]))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:6000]
    assert _board(homes["main"]) == _board(homes["new"])
    meta = {
        side: json.loads((home / "kanban" / "boards" / "default" / "board.json").read_text())
        for side, home in homes.items()
    }
    for entry in meta.values():
        entry.pop("created_at", None)
    assert meta["main"] == meta["new"]
    assert os.path.exists(homes["new"] / "kanban.db")
