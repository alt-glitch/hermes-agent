"""`hermes sessions repair-routing` finds and re-stamps gateway sessions that lost their routing identity, as
`main` does.

`main` (`hermes_cli/sessions_cmd._cmd_repair_routing`, `GatewayRouting.orphaned_sessions`/`adopt_orphan`, #82616)
reports every keyless gateway session with messages, the keyed session it continues (by lineage, or by exactly one
keyed predecessor of the same source and user falling quiet within the window), and why one cannot be repaired
(no predecessor, two in the window, two orphans claiming one); with --apply and a yes it stamps each adoptable
orphan and retires its donor. `main` writes the history; both trees on their own copies: the report, a narrower
--max-gap-seconds, --apply with nobody to answer, a declined --apply, and an accepted one: the same lines, exit
code and rows afterwards. Skipped without `HERMES_MAIN`.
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

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
# id -> (source, user, session_key, parent, started_at, last_activity_at, ended)
ROWS = {
    "p1": ("telegram", "u1", "agent:main:telegram:dm:1", None, 1000.0, 1050.0, True),
    "o1-lineage": ("telegram", "u1", None, "p1", 1060.0, 1100.0, False),
    "k2": ("telegram", "u2", "agent:main:telegram:dm:2", None, 2000.0, 2050.0, True),
    "o2-contiguous": ("telegram", "u2", None, None, 2100.0, 2200.0, False),
    "k3a": ("discord", "u3", "agent:main:discord:dm:3a", None, 3000.0, 3040.0, True),
    "k3b": ("discord", "u3", "agent:main:discord:dm:3b", None, 3000.0, 3060.0, True),
    "o3-window": ("discord", "u3", None, None, 3100.0, 3200.0, False),
    "o4-alone": ("slack", "u4", None, None, 50000.0, 50100.0, False),
    "k5": ("signal", "u5", "agent:main:signal:dm:5", None, 6000.0, 6050.0, True),
    "o5a": ("signal", "u5", None, None, 6100.0, 6150.0, False),
    "o5b": ("signal", "u5", None, None, 6120.0, 6160.0, False),
    "t6-tool": ("tool", "u6", None, None, 7000.0, 7010.0, False),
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
    "report": ([], None),
    "narrow window": (["--max-gap-seconds", "30"], None),
    "apply unanswered": (["--apply"], None),
    "apply declined": (["--apply"], "n\n"),
    "apply": (["--apply"], "y\n"),
}


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
    with closing(sqlite3.connect(base / "state.db")) as conn, conn:
        for name, (source, user, key, parent, started, active, ended) in ROWS.items():
            conn.execute("UPDATE sessions SET source = ?, user_id = ?, session_key = ?, parent_session_id = ?, "
                         "started_at = ?, last_activity_at = ?, chat_id = ?, ended_at = ?, end_reason = ? WHERE id = ?",
                         (source, user, key, parent, started, active, key and key.rsplit(":", 1)[1],
                          active if ended else None, "session_reset" if ended else None, name))
            conn.execute("UPDATE messages SET timestamp = ? WHERE session_id = ?", (active, name))
    return base


def _run(side: str, home: Path, argv: list[str], answer: str | None) -> tuple[int, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1", "TERM": "dumb",
           "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=home, timeout=300, input=answer,
                          stdin=None if answer is not None else subprocess.DEVNULL)
    if side == "main":
        stop_daemons(home)
    return done.returncode, done.stdout


def _rows(home: Path) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT id, session_key, chat_id, parent_session_id, end_reason, ended_at IS NOT NULL "
                            "FROM sessions ORDER BY id").fetchall()


@pytest.mark.parametrize("case", CASES)
def test_repair_routing_as_main(written: Path, tmp_path: Path, case: str) -> None:
    argv, answer = CASES[case]
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.parent.mkdir(parents=True)
        shutil.copytree(written, home, ignore=shutil.ignore_patterns("*.sock"))
    said = {side: _run(side, home, ["sessions", "repair-routing", *argv], answer) for side, home in homes.items()}
    assert said["new"] == said["main"], said
    assert _rows(homes["new"]) == _rows(homes["main"])
