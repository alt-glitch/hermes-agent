"""`hermes kanban create` with generated options, against `main` on copies of the same board.

What a person types to put a card on the board (the CLI, the desktop's create form drives the same verb): its
workspace (`scratch`, `dir:<path>`, `worktree`, `worktree:<path>`, a branch), the skills forced on the worker, a
model pin with or without its provider, the completion contract (local-only, OWNER/REPO, a pull request URL),
the runtime cap and retry budget, priority, tenant, a parent, the initial status, the goal loop. Valid or not,
both sides must answer the same exit code, the same words (ids and paths masked) and, when a card was made, store
the same row.
"""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import psutil
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
ID = re.compile(r"t_[0-9a-f]{8}")
COLUMNS = ("title", "body", "assignee", "status", "priority", "tenant", "workspace_kind", "workspace_path",
           "branch_name", "created_by", "skills", "max_runtime_seconds", "max_retries", "model_override",
           "provider_override", "completion_contract", "goal_mode", "goal_max_turns")


def _run(side: str, home: Path, argv: list[str]) -> tuple[int, str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "HERMES_PROFILE": "judge"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home.parent))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=120,
                          cwd=home.parent)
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


def options(work: str) -> st.SearchStrategy[list[str]]:
    workspace = st.sampled_from([[], ["--workspace", "scratch"], ["--workspace", f"dir:{work}"],
                                 ["--workspace", "dir:relative/path"], ["--workspace", "worktree"],
                                 ["--workspace", f"worktree:{work}/wt"], ["--workspace", "sideways"],
                                 ["--workspace", "worktree", "--branch", "wt/feature-x"],
                                 ["--branch", "wt/no-worktree"]])
    skills = st.lists(st.sampled_from(["translation", "github-code-review", "bad name!", "../escape", ""]),
                      max_size=2).map(lambda names: [a for n in names for a in ("--skill", n)])
    pin = st.sampled_from([[], ["--model", "anthropic/claude-sonnet-4.6"], ["--provider", "openrouter"],
                           ["--model", "gpt-5.4", "--provider", "openai"], ["--model", " "]])
    contract = st.sampled_from([[], ["--completion-contract", "local-only"],
                                ["--completion-contract", "octo/repo"],
                                ["--completion-contract", "https://github.com/octo/repo/pull/12"],
                                ["--completion-contract", "not a contract"]])
    limits = st.sampled_from([[], ["--max-runtime", "90s"], ["--max-runtime", "2h"], ["--max-runtime", "soon"],
                              ["--max-retries", "1"], ["--max-retries", "0"], ["--max-retries", "-3"]])
    misc = st.sampled_from([[], ["--priority", "5"], ["--tenant", "qa"], ["--triage"],
                            ["--initial-status", "blocked"], ["--goal", "--goal-max-turns", "4"],
                            ["--goal-max-turns", "4"], ["--assignee", "builder"], ["--created-by", "ci"]])
    return st.tuples(workspace, skills, pin, contract, limits, misc).map(lambda parts: [a for p in parts for a in p])


def _row(home: Path, card: str) -> dict[str, object] | None:
    with sqlite3.connect(f"file:{home / 'kanban.db'}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM tasks WHERE id = ?", (card,)).fetchone()
    if row is None:
        return None
    names = set(row.keys())
    return {key: row[key] for key in COLUMNS if key in names}


@pytest.fixture(scope="module")
def homes(tmp_path_factory):  # type: ignore[no-untyped-def]
    """One `main` home that builds the boards and one home per side, kept for the module: `main` sets up its
    runtime once per home (and leaves a worker doing it), so every example reuses the same three homes."""
    root = tmp_path_factory.mktemp("create")
    for name in ("built", "main", "new", "work"):
        (root / name).mkdir()
    yield root
    _stop_mains_helpers(root)


def _fresh(home: Path) -> None:
    """The board files of the previous example gone; the home itself (and `main`'s runtime in it) kept."""
    for path in home.glob("kanban.db*"):
        path.unlink()
    shutil.rmtree(home / "kanban", ignore_errors=True)


def _compare(root: Path, extra: list[str]) -> None:
    """`kanban create` with *extra* under a fresh parent card, on copies of one board: same exit, words and row."""
    built = root / "built"
    _fresh(built)
    code, out, err = _run("main", built, ["kanban", "create", "parent card", "--json"])
    assert code == 0, err
    parent = json.loads(out)["id"]
    argv = ["kanban", "create", "the card", *extra, "--parent", parent, "--json"]
    seen = []
    for side in ("main", "new"):
        home = root / side
        _fresh(home)
        for path in built.glob("kanban.db*"):
            shutil.copy2(path, home / path.name)
        code, out, err = _run(side, home, argv)
        card = json.loads(out)["id"] if code == 0 else None
        stored = _row(home, card) if card else None

        def clean(text: str, home: Path = home) -> str:
            return ID.sub("<id>", text.replace(str(home), "HOME").replace(str(root), "ROOT"))

        if stored and isinstance(stored.get("workspace_path"), str):
            stored["workspace_path"] = clean(str(stored["workspace_path"]))
        shown = ({k: clean(v) if isinstance(v, str) else v for k, v in json.loads(out).items() if k in COLUMNS}
                 if code == 0 else clean(out))
        seen.append((code, shown, clean(err).strip().splitlines()[-1:] if code else [], stored))
    assert seen[0] == seen[1], (argv, seen)


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.data())
def test_create_as_main(homes, data) -> None:  # type: ignore[no-untyped-def]
    _compare(homes, data.draw(options(str(homes / "work"))))


# One option at a time on an otherwise plain card: most generated cards carry some invalid option, which refuses the
# card before the others are read, so each option's own acceptance or refusal is seldom reached in the examples
# (a coverage run of 2026-12-19: the provider-without-model and comma-joined-skill refusals never were).
SINGLE = [
    ["--skill", "translation"], ["--skill", "a,b"], ["--skill", " translation ", "--skill", "translation"],
    ["--skill", ""], ["--provider", "openrouter"], ["--model", "gpt-5.4", "--provider", " "],
    ["--model", "anthropic/claude-sonnet-4.6"], ["--priority", "-4"], ["--priority", str(2**63)],
    ["--completion-contract", "octo/repo"], ["--completion-contract", "https://github.com/octo/repo/pull/0"],
    ["--completion-contract", "https://github.com/octo/repo/pull/12"], ["--workspace", "scratch"],
    ["--workspace", "dir:relative/path"], ["--workspace", "dir:"], ["--workspace", "worktree"],
    ["--max-runtime", "90s"], ["--max-runtime", "0"], ["--max-retries", "0"], ["--initial-status", "running"],
    ["--initial-status", "blocked"], ["--tenant", " "], ["--assignee", "builder"], ["--assignee", "Bad Name"],
]


@pytest.mark.parametrize("extra", SINGLE, ids=[" ".join(extra) for extra in SINGLE])
def test_each_option_alone_as_main(homes, extra: list[str]) -> None:  # type: ignore[no-untyped-def]
    _compare(homes, extra)
