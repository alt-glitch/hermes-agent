#!/usr/bin/env python3
"""Build a `kanban.db` at each stored shape `main` ever created, written by that commit's own code.

    scripts/store/main_kanban_fixtures.py OUT_DIR [LABEL ...]

The shapes are the first-parent commits of `main` whose freshly created `kanban.db` differs from the
one before it (`sqlite_master` text plus `PRAGMA table_info` of every table), found by creating a db at
every commit of `git log --first-parent -G'ALTER TABLE|CREATE TABLE|_add_column_if_missing|_TASK_COLUMNS'
-- hermes_cli/kanban_db.py hermes_cli/kanban_db_connect.py`. For each, the commit's Python files are
extracted with `git archive` from the frozen `main` checkout (`HERMES_MAIN`, default
`_refs/hermes-baseline`) into a scratch tree, and `main`'s interpreter (`MAIN_PYTHON`) runs that tree's
own kanban code to create `OUT_DIR/<label>/kanban.db` and fill it: tasks through `create_task`,
`link_tasks`, `claim_task`, `complete_task`, `block_task`, `archive_task`, `add_comment`,
`add_attachment` and `add_notify_sub` where they exist (arguments chosen with `inspect.signature`), then
with plain SQL, only on columns that exist at that commit: a `running` task holding a claim on the task
row with no `current_run_id` (what HEAD's in-flight backfill reads), legacy event kinds (`ready`,
`priority`, `spawn_auto_blocked`), a historical crashed run, notify subscriptions and attachments where
the API is missing. `OUT_DIR/<label>/fixture.json` records the label, commit and counts. Nothing is
written outside OUT_DIR; HERMES_HOME is a scratch directory.

Labels: `k01`..`k23` in first-parent order, `head`. Default: all.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REFS = Path("/home/dev/workspaces/_refs")
MAIN = Path(os.environ.get("HERMES_MAIN", REFS / "hermes-baseline"))
MAIN_PYTHON = os.environ.get("MAIN_PYTHON", str(
    REFS / "baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin/python"))

# label -> commit; the comment is what the shape adds over the label before it.
VERSIONS: dict[str, str] = {
    "k01": "15937a6b46",  # 2026-04-26 first board (reverted the same day): tasks, links, comments, events
    "k02": "c868425467",  # 2026-04-30 re-land: task_runs, kanban_notify_subs, events.run_id, spawn_failures...
    "k03": "1fc8733a69",  # 2026-05-05 consecutive_failures / last_failure_error replace the spawn_* columns
    "k04": "ac51c4c1ad",  # 2026-05-07 tasks.max_retries
    "k05": "ba5640fa11",  # 2026-05-11 kanban_notify_subs.notifier_profile
    "k06": "f01ee0b575",  # 2026-05-18 tasks.model_override
    "k07": "31fe229039",  # 2026-05-18 tasks.session_id + idx_tasks_session_id
    "k08": "1733cb3a13",  # 2026-05-18 tasks.branch_name
    "k09": "7c622b6c74",  # 2026-05-19 text only: idx_tasks_tenant / idx_tasks_idempotency re-spaced
    "k10": "7552e0f3c0",  # 2026-05-19 text only: idx_events_run re-spaced
    "k11": "b47cb1bbf2",  # 2026-05-30 task_attachments
    "k12": "0cd7d54b00",  # 2026-05-31 tasks.goal_mode, goal_max_turns
    "k13": "ffa3d3c811",  # 2026-06-25 tasks.project_id
    "k14": "5b5c79a8ef",  # 2026-06-25 tasks.block_kind, block_recurrences
    "k15": "c1b0f6f3c1",  # 2026-07-22 tasks.provider_override (author date; lands before k16 on main)
    "k16": "a417c6e08d",  # 2026-07-05 kanban_notify_subs.chat_type (committed 2026-07-26)
    "k17": "1bdec6f065",  # 2026-07-08 kanban_notify_subs.delivery_metadata
    "k18": "97971643ab",  # 2026-08-01 tasks.reasoning_effort
    "k19": "6e81ce273c",  # 2026-08-13 kanban_notify_subs.user_id_alt, delivery_mode
    "k20": "576accd92b",  # 2026-09-12 tasks.completion_contract, kanban_notify_subs.last_ping_event_id
    "k21": "aa5817d9be",  # 2026-09-15 tasks.worker_started_at, task_runs.worker_started_at
    "k22": "41f9489cf6",  # 2026-09-16 text only: the worker_started_at comment in CREATE TABLE tasks
    "k23": "8bca5c1a4d",  # 2026-12-07 tasks.scheduled_until + idx_events_non_heartbeat
    "head": "770108ef16",  # 2026-12-10 same shape as k23
}

# Run by `main`'s interpreter inside the extracted tree: argv = tree, db path.
INNER = r'''
import importlib, inspect, io, json, sqlite3, sys, time, types
from pathlib import Path

tree, db_path = sys.argv[1], Path(sys.argv[2])
sys.path.insert(0, tree)


def _no_installed_main():
    """The interpreter's venv has `main` HEAD installed editable; its finder would serve any module the
    commit lacks from HEAD. Drop it so every import comes from the extracted tree or third-party packages."""
    roots = set()
    for finder in list(sys.meta_path):
        mod = getattr(finder, "__module__", "") or ""
        if mod.startswith("__editable__"):
            roots |= {str(Path(p).parent) for p in getattr(sys.modules.get(mod), "MAPPING", {}).values()}
            sys.meta_path.remove(finder)
    sys.path_hooks[:] = [h for h in sys.path_hooks if "__editable__" not in repr(h)]
    sys.path[:] = [p for p in sys.path if "__editable__" not in p]
    sys.path_importer_cache.clear()
    return roots


EDITABLE_ROOTS = _no_installed_main()


def _yaml_stand_in():
    """Later commits import hermes_cli.config, which imports PyYAML; main's environment has ruamel only."""
    try:
        import yaml  # noqa: F401
        return
    except ImportError:
        pass
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    mod = types.ModuleType("yaml")
    def safe_load(stream):
        return YAML(typ="safe", pure=True).load(stream)
    def safe_dump(data, stream=None, **kw):
        y = YAML(typ="safe", pure=True)
        y.default_flow_style = kw.get("default_flow_style", False)
        if stream is None:
            buf = io.StringIO(); y.dump(data, buf); return buf.getvalue()
        y.dump(data, stream)
    for name in ("SafeLoader", "Loader", "FullLoader", "SafeDumper", "Dumper"):
        setattr(mod, name, type(name, (), {}))
    mod.safe_load, mod.load, mod.full_load = safe_load, (lambda s, Loader=None: safe_load(s)), safe_load
    mod.safe_dump, mod.dump, mod.YAMLError = safe_dump, (lambda d, s=None, Dumper=None, **kw: safe_dump(d, s, **kw)), YAMLError
    sys.modules["yaml"] = mod


_yaml_stand_in()

import hermes_cli.kanban_db as kb

MODULES = [kb] + [importlib.import_module(f"hermes_cli.{p.stem}")
                  for p in sorted((Path(tree) / "hermes_cli").glob("kanban_db_*.py"))]


def api(name):
    for mod in MODULES:
        fn = getattr(mod, name, None)
        if callable(fn):
            return fn
    return None


def call(name, /, *args, **kwargs):
    """Call `name` with the keyword arguments its signature at this commit accepts."""
    fn = api(name)
    params = inspect.signature(fn).parameters
    return fn(*args, **{k: v for k, v in kwargs.items() if k in params})


def cols(conn, table):
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def insert(conn, table, row):
    have = cols(conn, table)
    row = {k: v for k, v in row.items() if k in have}
    conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


call("init_db", db_path)
conn = call("connect", db_path)
now = int(time.time())

TASKS = {  # key -> (title, body, assignee)
    "ready": ("Research café options ☕", "Compare three cafés — prix, qualité.", "researcher"),
    "todo": ("Draft the summary 日本語", "Waits on the research.", "writer"),
    "running": ("Run the nightly import", "Claimed through the API.", "worker"),
    "inflight": ("Legacy in-flight worker — Ünïcode", "Claimed on the task row, no run.", "worker"),
    "blocked": ("Blocked on credentials", "Needs the API key.", "worker"),
    "done": ("Ship the release 🚀", "Tag and publish.", "worker"),
    "archived": ("Old idea, shelved", None, "writer"),
}
ids = {}
for key, (title, body, assignee) in TASKS.items():
    parents = [ids["ready"]] if key == "todo" else []
    ids[key] = call("create_task", conn, title=title, body=body, assignee=assignee, created_by="fixture",
                    priority=2 if key == "done" else 0, parents=parents)

call("link_tasks", conn, ids["done"], ids["archived"])
done_kwargs = {"result": "shipped ✓ — v1.2", "summary": "Released to everyone; notes in 中文.",
               "metadata": {"tag": "v1.2"}, "fire_lifecycle_hook": False}
for key in ("done", "running", "blocked"):
    claimed = call("claim_task", conn, ids[key], claimer="fixture-host:4242")
    if claimed is None:
        raise SystemExit(f"claim_task refused {key}")
call("complete_task", conn, ids["done"], **done_kwargs)
call("archive_task", conn, ids["archived"])
# Blocked last among the transitions: k07..k10's archive_task re-promotes blocked tasks to ready.
call("block_task", conn, ids["blocked"], reason="need the API key — clé manquante")

call("add_comment", conn, ids["ready"], "ada", "Looks good — 👍 señor")
call("add_comment", conn, ids["blocked"], "worker", "Waiting on the key; 待機中")
call("add_comment", conn, ids["todo"], "writer", "Will start once research is done.")

# A task main left `running` before task_runs carried the claim: claim on the task row, no current_run_id.
inflight = {"status": "running", "claim_lock": "legacy-host:999", "claim_expires": now + 3600,
            "worker_pid": 999999, "started_at": now - 60, "last_heartbeat_at": now - 30,
            "max_runtime_seconds": 1800}
task_cols = cols(conn, "tasks")
sets = {k: v for k, v in inflight.items() if k in task_cols}
conn.execute(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), ids["inflight"]))
if "current_run_id" in task_cols:
    conn.execute("UPDATE tasks SET current_run_id = NULL WHERE id = ?", (ids["inflight"],))
if "worker_pid" in task_cols:
    conn.execute("UPDATE tasks SET worker_pid = 999998 WHERE id = ?", (ids["running"],))

# Legacy event kinds HEAD renames on open (ready -> promoted, priority -> reprioritized,
# spawn_auto_blocked -> gave_up).
for key, kind, payload in (("ready", "ready", None), ("ready", "priority", {"priority": 3}),
                           ("blocked", "spawn_auto_blocked", {"failures": 3, "error": "spawn failed — échec"})):
    insert(conn, "task_events", {"task_id": ids[key], "kind": kind, "created_at": now - 10,
                                 "payload": None if payload is None else json.dumps(payload, ensure_ascii=False)})

tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
if "task_runs" in tables:
    insert(conn, "task_runs", {"task_id": ids["blocked"], "profile": "worker", "status": "crashed",
                               "claim_lock": "old-host:77", "claim_expires": now - 400, "worker_pid": 77,
                               "started_at": now - 500, "ended_at": now - 400, "outcome": "crashed",
                               "summary": None, "error": "worker exited — ошибка 137"})

notify_api = []
if "kanban_notify_subs" in tables:
    subs = [dict(task_id=ids["blocked"], platform="telegram", chat_id="42", thread_id="7", user_id="42",
                 chat_type="dm", notifier_profile="default"),
            dict(task_id=ids["blocked"], platform="tui", chat_id="tui-local", user_id=None),
            dict(task_id=ids["done"], platform="telegram", chat_id="-100123", thread_id=None, user_id="42",
                 chat_type="group")]
    for sub in subs:
        if api("add_notify_sub") is not None:
            call("add_notify_sub", conn, **sub)
            notify_api.append(sub["platform"])
        else:
            insert(conn, "kanban_notify_subs", {**sub, "thread_id": sub.get("thread_id") or "",
                                                "created_at": now - 5, "last_event_id": 0})

if "task_attachments" in tables:
    att = dict(filename="spécification.pdf", stored_path=f"/home/ada/.hermes/kanban/attachments/{ids['ready']}/spécification.pdf",
               content_type="application/pdf", size=2048, uploaded_by="ada")
    if api("add_attachment") is not None:
        call("add_attachment", conn, ids["ready"], **att)
    else:
        insert(conn, "task_attachments", {"task_id": ids["ready"], "created_at": now, **att})

conn.commit()
conn.close()

loaded_from_main = [m.__file__ for m in list(sys.modules.values())
                    if getattr(m, "__file__", None) and any(m.__file__.startswith(r) for r in EDITABLE_ROOTS)]
if loaded_from_main:
    raise SystemExit(f"modules served by the installed main HEAD: {loaded_from_main}")

conn = sqlite3.connect(db_path)
conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
count = lambda t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if t in tables else None
statuses = {key: conn.execute("SELECT status FROM tasks WHERE id = ?", (tid,)).fetchone()[0] for key, tid in ids.items()}
result = {"tasks": count("tasks"), "statuses": statuses, "links": count("task_links"),
          "comments": count("task_comments"), "events": count("task_events"), "runs": count("task_runs"),
          "notify_subs": count("kanban_notify_subs"), "attachments": count("task_attachments"),
          "notify_via_api": bool(notify_api)}
conn.close()
print(json.dumps(result, ensure_ascii=False))
'''


def build(label: str, out: Path) -> dict:
    commit = VERSIONS[label]
    target = out / label
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix=f"mainkanban-{label}-") as scratch:
        tree, home = Path(scratch) / "tree", Path(scratch) / "home"
        tree.mkdir()
        home.mkdir()
        archive = subprocess.run(["git", "-C", str(MAIN), "archive", commit, "--", "*.py"],
                                 check=True, capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", str(tree)], input=archive, check=True)
        inner = Path(scratch) / "fill.py"
        inner.write_text(INNER)
        env = {"HERMES_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        done = subprocess.run([MAIN_PYTHON, "-I", str(inner), str(tree), str(target / "kanban.db")],
                              cwd=home, env=env, capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"{label} ({commit}): {done.stderr[-2000:]}")
    for leftover in target.iterdir():
        if leftover.name not in ("kanban.db", "fixture.json"):
            leftover.unlink()  # init locks, empty -wal / -shm after the checkpoint
    result = json.loads(done.stdout.strip().splitlines()[-1])
    (target / "fixture.json").write_text(json.dumps({"label": label, "commit": commit, **result}, ensure_ascii=False))
    return result


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[0]).resolve()
    labels = argv[1:] or list(VERSIONS)
    out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for label in labels:
        try:
            print(label, build(label, out), flush=True)
        except Exception as error:  # report every label, then fail
            failed += 1
            print(label, "FAILED", error, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
