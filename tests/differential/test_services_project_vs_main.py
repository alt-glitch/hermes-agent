"""`hermes project` against `main`: `hermes project` (bare: its help page), `hermes project list`, `hermes project
create`, `hermes project show`, `hermes project use`, `hermes project add-folder`, `hermes project remove-folder`,
`hermes project set-primary`, `hermes project rename`, `hermes project archive`, `hermes project restore` and
`hermes project bind-board` run as the same steps on two empty homes; stdout, stderr and the exit code must be
equal at every step (the project ids each side mints and the scratch paths masked), and `projects.db` after
(projects, folders, the active pointer) must hold the same rows. Needs `HERMES_MAIN`.
"""

import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
PID = re.compile(r"p_[0-9a-f]{8}")


def _run(side: str, root: Path, argv: list[str]) -> tuple[int, str, str]:
    home, cwd = root / "home", root / "work"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "TZ": "UTC", "NO_COLOR": "1", "COLUMNS": "100"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), "project", *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(cwd))
    else:
        command = [str(NEW), "project", *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(
        command, capture_output=True, text=True, env=env, cwd=cwd, stdin=subprocess.DEVNULL, timeout=120
    )
    return done.returncode, done.stdout, done.stderr


def _masked(text: str, root: Path, minted: dict[str, str]) -> str:
    text = text.replace(str(root), "ROOT")
    return PID.sub(lambda m: minted.setdefault(m[0], f"<p{len(minted)}>"), text)


def _rows(root: Path, minted: dict[str, str]) -> dict[str, list[str]]:
    """Each table's rows with ids and paths masked, sorted after masking (each side mints its own ids)."""
    queries = {
        "projects": "SELECT id, slug, name, description, icon, color, board_slug, primary_path, archived FROM projects",
        "folders": "SELECT project_id, path, label, is_primary FROM project_folders",
        "meta": "SELECT key, value FROM project_meta",
    }
    conn = sqlite3.connect(f"file:{root / 'home' / 'projects.db'}?mode=ro", uri=True)
    try:
        return {
            name: sorted(_masked(json.dumps(row), root, minted) for row in conn.execute(sql))
            for name, sql in queries.items()
        }
    finally:
        conn.close()


STEPS: tuple[list[str], ...] = (
    [],
    ["list"],
    ["create", "  "],
    ["create", "x", "--slug", "Bad/Slug"],
    ["show", "nope"],
    ["rename", "nope", "x"],
    ["use", "nope"],
    ["create", "Hermes Agent", "a", "b/", "a", "--description", "the agent", "--board", "MyB", "--use"],
    ["create", "Hermes Agent", "c"],
    ["list"],
    ["show", "HERMES-AGENT"],
    ["use"],
    ["use", "hermes-agent-2"],
    ["create", "Two", "--primary", "a/"],
    ["create", "P"],
    ["add-folder", "p", "~/x", "--label", "home"],
    ["add-folder", "p", "y", "--primary"],
    ["set-primary", "p", "zz"],
    ["set-primary", "p", "~/x"],
    ["remove-folder", "p", "~/x"],
    ["remove-folder", "p", "y"],
    ["remove-folder", "p", "y"],
    ["show", "p"],
    ["rename", "p", "New Name "],
    ["archive", "p"],
    ["list"],
    ["ls", "--all"],
    ["restore", "p"],
    ["bind-board", "p", "Ops"],
    ["bind-board", "p", "a b"],
    ["bind-board", "p"],
    ["archive", "hermes-agent"],
    ["create", "Again", "a"],
    ["list", "--all"],
)


def test_project_verbs_as_main(tmp_path: Path) -> None:
    roots = {side: tmp_path / side for side in ("main", "new")}
    for root in roots.values():
        for part in ("home", "work", "user"):
            (root / part).mkdir(parents=True)
    minted = {side: {} for side in roots}
    differences = []
    for argv in STEPS:
        got = {side: _run(side, root, argv) for side, root in roots.items()}
        shown = {side: tuple(_masked(str(x), roots[side], minted[side]) for x in got[side]) for side in roots}
        if shown["main"] != shown["new"]:
            differences.append((argv, shown["main"], shown["new"]))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:6000]
    assert _rows(roots["new"], minted["new"]) == _rows(roots["main"], minted["main"])
