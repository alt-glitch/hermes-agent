"""`hermes kanban create` with generated options, against `main` on copies of the same board.

What a person types to put a card on the board (the CLI, the desktop's create form drives the same verb): its
workspace (`scratch`, `dir:<path>`, `worktree`, `worktree:<path>`, a branch), the skills forced on the worker, a
model pin with or without its provider, the completion contract (local-only, OWNER/REPO, a pull request URL),
the runtime cap and retry budget, priority, tenant, a parent, the initial status, the goal loop. Valid or not,
both sides must answer the same exit code, the same words (ids and paths masked) and, when a card was made, store
the same row.
"""

import json
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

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


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.data())
def test_create_as_main(tmp_path_factory, data) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path_factory.mktemp("create")
    work = root / "work"
    work.mkdir()
    built = root / "built"
    code, out, err = _run("main", built, ["kanban", "create", "parent card", "--json"])
    assert code == 0, err
    parent = json.loads(out)["id"]
    argv = ["kanban", "create", "the card", *data.draw(options(str(work))), "--parent", parent, "--json"]
    seen = []
    for side in ("main", "new"):
        home = root / side
        shutil.copytree(built, home)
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
