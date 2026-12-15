"""The kanban verbs that change a board, against `main` on the same board: `main` builds a board (one task per
shape the verbs act on), each side gets a copy, every step runs on both, and stdout, stderr and the exit code
must be equal (ids a step mints and stored times masked); at the end the boards themselves (tasks, links,
comments, events with their payloads, runs) and `board.json` must be equal.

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
from datetime import UTC, datetime
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
ID = re.compile(r"t_[0-9a-f]{8}")
STAMP = re.compile(r'("(?:created|started|completed|ended|scheduled)_(?:at|until)": )\d{9,}')
# A time a step stores, as tables render it (both sides run with TZ=UTC). The two sides run their steps
# minutes apart, so only times from this run on are masked; the board's own older times stay compared.
WHEN = re.compile(r"\b\d{4}-\d{2}-\d{2} \d{2}:\d{2}\b")
SINCE = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")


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
    out = STAMP.sub(r"\1TS", "\n".join(lines).replace(str(home), "HOME"))
    out = WHEN.sub(lambda m: "<now>" if m[0] >= SINCE else m[0], out)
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


def test_board_lifecycle_as_main(tmp_path: Path) -> None:
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.mkdir(parents=True)
    for argv in (
        ["boards", "create", "../outside"],
        ["boards", "new", "Ops", "--name", "On call", "--description", "Backlog", "--icon", "★", "--switch"],
        ["boards", "create", "ops", "--color", "#aa4477"],
        ["boards", "show"],
        ["boards", "rm", "default"],
        ["boards", "rm", "missing"],
        ["boards", "remove", "ops"],
        ["boards", "show"],
        ["boards", "switch", "ops"],
        ["boards", "list", "--all"],
        ["boards", "create", "ops"],
        ["boards", "delete", "ops"],
        ["boards", "list", "--all"],
    ):
        results = {}
        for side, home in homes.items():
            rc, out, err = _run(side, home, ["kanban", *argv])
            archives = home / "kanban" / "boards" / "_archived"
            if archives.is_dir():
                (archived,) = archives.iterdir()
                assert (archived / "kanban.db").exists()
                assert archived.name.startswith("ops-") and archived.name[4:].isdigit()
                out = out.replace(archived.name, "ops-TIMESTAMP")
            folder = home / "kanban" / "boards" / "ops"
            metadata = json.loads((folder / "board.json").read_text()) if folder.is_dir() else {}
            metadata.pop("created_at", None)
            results[side] = (
                rc, _clean(out, home, set()), _clean(err, home, set()), metadata, (folder / "kanban.db").exists()
            )
        assert results["main"] == results["new"], (argv, results)


def test_card_lifecycle_as_main(tmp_path: Path) -> None:
    seed = tmp_path / "seed"
    seed.mkdir()
    code, out, error = _run("main", seed, ["kanban", "create", "design", "--assignee", "default"])
    assert code == 0, error
    tid = ID.findall(out)[0]
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        shutil.copytree(seed, home)
    differences = []
    for args in (
        ["assignees", "--json"],
        ["show", tid, "--json"],
        ["edit", tid, "--priority", "3", "--body", "Done when ready"],
        ["set-model", tid, "m1", "--provider", "p1"],
        ["set-model", tid, "none"],
        ["schedule", tid, "wait", "--until", "2040-01-02T03:00:00Z"],
        ["unblock", tid],
        ["block", tid, "paused"],
        ["promote", tid, "--json", "--dry-run"],
        ["promote", tid, "go"],
        ["attachments", tid, "--json"],
        ["request-review", tid, "--summary", "ready to inspect"],
        ["reopen-review", tid, "--reason", "needs validation"],
        ["complete", tid, "--summary", "Passed"],
        ["edit", tid, "--result", "verified", "--metadata", '{"test":"passed"}'],
        ["runs", tid, "--json"],
    ):
        outputs = {}
        for side, home in homes.items():
            rc, out, err = _run(side, home, ["kanban", *args])
            outputs[side] = (rc, _clean(out, home, {tid}), _clean(err, home, {tid}))
        if outputs["main"] != outputs["new"]:
            differences.append((args, outputs["main"], outputs["new"]))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:6000]
    assert _board(homes["main"]) == _board(homes["new"])


def test_board_archive_round_trip_with_main(tmp_path: Path) -> None:
    """A main export imported here and sent back to main keeps its comments, links and file bytes."""
    def kanban(side: str, *args: str) -> str:
        code, stdout, stderr = _run(side, tmp_path / side, ["kanban", *args])
        assert code == 0, (args, stdout, stderr)
        return stdout

    attachment = tmp_path / "brief.txt"
    attachment.write_text("file in transit")
    parent = json.loads(kanban("main", "create", "proposal", "--json"))["id"]
    child = json.loads(kanban("main", "create", "deliver", "--parent", parent, "--json"))["id"]
    kanban("main", "comment", child, "waiting on review")
    kanban("main", "attach", child, str(attachment))
    for source, destination in [("main", "new"), ("new", "main")]:
        archive = tmp_path / f"{source}.tar.gz"
        exported = json.loads(kanban(source, "boards", "export", "--json", "-o", str(archive)))
        assert exported["counts"]["tasks"] == 2
        assert exported["counts"]["task_links"] == exported["counts"]["task_comments"] == 1
        assert exported["counts"]["attachment_files"] == 1
        assert Path(exported["archive"]) == archive
        data = json.loads(kanban(destination, "boards", "import", str(archive), "--json", "--switch"))
        assert data["board"] == "default-2" and data["activated"]
        assert data["attachments_restored"] == 1 and not data["warnings"]
        rows = json.loads(kanban(destination, "attachments", child, "--json"))
        restored = Path(rows[0]["stored_path"])
        assert restored.is_relative_to(data["path"]) and restored.read_bytes() == attachment.read_bytes()


def test_diagnostics_as_main(tmp_path: Path) -> None:
    import time

    home = tmp_path / "home"
    code, out, err = _run("main", home, ["kanban", "create", "waiting", "--assignee", "team", "--json"])
    assert code == 0, err
    tid = json.loads(out)["id"]
    conn = sqlite3.connect(home / "kanban.db")
    conn.execute("UPDATE task_events SET created_at=? WHERE task_id=?", (int(time.time()) - 2440, tid))
    conn.commit()
    conn.close()

    for args in (["diagnostics"], ["diag", "--task", tid, "--json"], ["diagnostics", "--severity", "error"]):
        records = []
        for side in ("main", "new"):
            code, out, err = _run(side, home, ["kanban", *args])
            if "--json" in args:
                payload = json.loads(out)
                assert payload[0]["diagnostics"][0]["kind"] == "stranded_in_ready"
                payload[0]["diagnostics"][0]["data"].pop("age_seconds")
                out = json.dumps(payload, sort_keys=True)
            records.append((code, re.sub(r"age_seconds=\d+", "age_seconds=AGE", out), err))
        assert records[0] == records[1]


def test_swarm_topology_and_replay_as_main(tmp_path: Path) -> None:
    args = ["kanban", "swarm", "Draft the report", "--worker", "a:Sources:research,analysis",
            "--worker", "b:Market", "--verifier", "check", "--synthesizer", "write", "--tenant", "qa",
            "--created-by", "lead", "--priority", "7", "--idempotency-key", "example", "--json"]
    graphs = []
    for side in ("main", "new"):
        home = tmp_path / side
        code, out, err = _run(side, home, args)
        assert code == 0, err
        result = json.loads(out)
        assert json.loads(_run(side, home, args)[1]) == result
        assert set(result) == {"root_id", "worker_ids", "verifier_id", "synthesizer_id"}
        rows = json.dumps(_board(home), sort_keys=True, ensure_ascii=False)
        for name in ("root_id", "verifier_id", "synthesizer_id"):
            rows = rows.replace(result[name], name)
        for index, key in enumerate(result["worker_ids"]):
            rows = rows.replace(key, f"worker-{index}")
        graphs.append(json.loads(rows))
    assert graphs[0] == graphs[1]


def test_empty_and_invalid_triage_commands_as_main(tmp_path: Path) -> None:
    for verb in ["specify", "decompose"]:
        for args in [[], ["--all", "--json"], ["--all", "--tenant", "other"], ["t_00000000", "--json"],
                     ["t_00000000", "--all"]]:
            outputs = [_run(side, tmp_path / side, ["kanban", verb, *args]) for side in ("main", "new")]
            assert outputs[0] == outputs[1], (verb, args, outputs)
