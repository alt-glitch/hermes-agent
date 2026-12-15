"""`hermes sessions repair-prompts` reports and clears degraded stored prompts as `main` does.

`main` (`hermes_cli/sessions_cmd._cmd_repair_prompts`, #122822) finds stored prompts built without the skill_manage
guidance (and without the Skill Safety Rule an older prompt carried) and clears them only where the session's
tools[] pin proves skill_manage was sent; a missing pin or a memory-only pin is reported as unverifiable; a named
session is cleared regardless. `main` writes a history with each kind of row (pins stored by hash and inline, as
its writers store them); each tree, on its own copy, runs the report, `--json`, `--apply --json`, `--apply` with
nobody to answer, and the named forms: the same output, exit code and the same prompts left afterwards. A cleared
prompt is rebuilt on the next turn (`test_agent_stored_prompt_vs_main.py`, "no stored prompt"). Skipped without
`HERMES_MAIN`.
"""

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.differential.baseline import requires_baseline, run_baseline

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
GUIDANCE = "When you work out a non-trivial workflow, record it with skill_manage for future reuse."
SKILLS = json.dumps({"tools": [{"type": "function", "function": {"name": "terminal"}},
                               {"type": "function", "function": {"name": "skill_manage"}}]})
# session -> (stored prompt, tools[] pin, how the pin is stored)
ROWS = {
    "s1-healthy": (f"You are healthy.\n\n{GUIDANCE}", SKILLS, "hash"),
    "s2-degraded": ("You are degraded.", SKILLS, "hash"),
    "s3-inline-pin": ("You are degraded too.", json.dumps(["terminal", "skill_manage"]), "inline"),
    "s4-no-pin": ("You have no pin.", None, ""),
    "s5-memory-only": ("You remember.", json.dumps({"tools": ["memory"]}), "hash"),
    "s6-old-rule": ("You are old.\n\n## Skill Safety Rule\nReload a pruned skill.", SKILLS, "hash"),
    "s7-bad-pin": ("You are broken.", "{not json", "hash"),
    "s8-no-prompt": (None, SKILLS, "hash"),
}
WRITE = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
db = SessionDB(Path(json.load(sys.stdin)) / "state.db")
for name in NAMES:
    db.create_session(name, "cli", model="m")
    db.append_message(name, "user", "hello " + name)
db.close()
print("{}")
""".replace("NAMES", repr(list(ROWS)))
CASES = {
    "report": [],
    "json": ["--json"],
    "apply json": ["--apply", "--json"],
    "apply nobody to answer": ["--apply"],
    "named healthy": ["s1-healthy"],
    "named healthy apply": ["s1-healthy", "--apply", "--json"],
    "named prefix": ["s6", "--json"],
    "named without prompt": ["s8-no-prompt"],
    "unknown": ["nope"],
}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
    with closing(sqlite3.connect(base / "state.db")) as conn, conn:
        for n, (name, (prompt, pin, how)) in enumerate(ROWS.items()):
            for text in (prompt, pin if how == "hash" else None):
                if text is not None:
                    conn.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                                 (_hash(text), text))
            conn.execute("UPDATE sessions SET system_prompt = NULL, system_prompt_hash = ?, tool_names = ?, "
                         "last_activity_at = ? WHERE id = ?",
                         (prompt and _hash(prompt), pin if how == "inline" else pin and _hash(pin), 1000.0 + n, name))
    return base


def _run(side: str, home: Path, argv: list[str]) -> tuple[int, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=home, stdin=subprocess.DEVNULL,
                          timeout=300)
    if side == "main":
        stop_daemons(home)
    return done.returncode, done.stdout


def _prompts(home: Path) -> dict[str, str | None]:
    with closing(sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)) as conn:
        return dict(conn.execute("SELECT s.id, COALESCE(p.prompt, s.system_prompt) FROM sessions s "
                                 "LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash").fetchall())


@pytest.mark.parametrize("case", CASES)
def test_repair_prompts_as_main(written: Path, tmp_path: Path, case: str) -> None:
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.parent.mkdir(parents=True)
        shutil.copytree(written, home, ignore=shutil.ignore_patterns("*.sock"))
    said = {side: _run(side, home, ["sessions", "repair-prompts", *CASES[case]]) for side, home in homes.items()}
    assert said["new"] == said["main"], said
    assert _prompts(homes["new"]) == _prompts(homes["main"])
