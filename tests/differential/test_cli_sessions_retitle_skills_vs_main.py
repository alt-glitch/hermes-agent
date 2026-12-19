"""`hermes sessions retitle-skills` titles `/skill` sessions again from what the user typed, as `main` does.

`main` (`hermes_cli/sessions_cmd._cmd_retitle_skills`) finds titled sessions whose first user row is a `/skill`
invocation or a channel's auto-loaded skill (their title came from the skill's body), asks the title model again
with the request as typed (`/work — fix the title leak`), reports each change (a dry run unless `--apply`), never
replaces a title with an answer that is not one, and numbers a title another session holds. `main` writes the
history; both trees, on their own copies and against the same scripted provider, run the dry run, `--apply` and
`--limit 1`: the same lines and exit code, and the same titles afterwards. Skipped without `HERMES_MAIN`.
"""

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
from tests.e2e import fake_provider

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
INVOKED = '[IMPORTANT: The user has invoked the "work" skill, indicating they want you to follow its instructions. ' \
          "The full skill content is loaded below.]\n\n# Work\nAlways write tests first.\n\n"
ROWS = {   # session -> (title, first user row, started_at)
    "s1-instruction": ("Always Write Tests First", INVOKED + "The user has provided the following instruction "
                       "alongside the skill invocation: fix the title leak", 100.0),
    "s2-bare": ("Work Skill Body", INVOKED.rstrip(), 200.0),
    "s3-plain": ("A plain chat", "hello there", 300.0),
    "s4-already": ("Fake title", INVOKED + "The user has provided the following instruction alongside the skill "
                   "invocation: anything", 400.0),
}
WRITE = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
db = SessionDB(Path(json.load(sys.stdin)) / "state.db")
for name, (title, content, started) in ROWS.items():
    db.create_session(name, "cli", model="m")
    db.append_message(name, "user", content)
db.close()
print("{}")
""".replace("ROWS", repr(ROWS))
CASES = {"dry run": [], "apply": ["--apply"], "limit": ["--limit", "1", "--apply"]}


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
    with closing(sqlite3.connect(base / "state.db")) as conn, conn:
        for name, (title, _content, started) in ROWS.items():
            conn.execute("UPDATE sessions SET title = ?, started_at = ? WHERE id = ?", (title, started, name))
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


def _titles(home: Path) -> dict[str, str]:
    with closing(sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)) as conn:
        return dict(conn.execute("SELECT id, title FROM sessions").fetchall())


@pytest.mark.parametrize("case", CASES)
def test_retitle_skills_as_main(written: Path, tmp_path: Path, case: str) -> None:
    server = fake_provider.serve([], tmp_path / "requests.jsonl", "Fake title")
    try:
        homes = {side: tmp_path / side / "home" for side in ("main", "new")}
        for home in homes.values():
            home.parent.mkdir(parents=True)
            shutil.copytree(written, home, ignore=shutil.ignore_patterns("*.sock"))
            (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                              f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
            (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        said = {side: _run(side, home, ["sessions", "retitle-skills", *CASES[case]]) for side, home in homes.items()}
    finally:
        server.shutdown()
        server.server_close()
    assert said["new"] == said["main"], said
    assert _titles(homes["new"]) == _titles(homes["main"])
