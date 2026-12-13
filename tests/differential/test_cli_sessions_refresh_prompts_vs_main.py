"""`hermes sessions refresh-prompts` asks continuing sessions to rebuild their stored prompt, as `main` does.

`main` writes a history (three sessions with a stored prompt, one without); each tree, on its own copy: every
session, one by id, one by unique prefix, an unknown id, `--json`; the same output and exit code, and the same
request recorded in `state_meta` (main's keys, so either tree honours the other's request).

Then the rebuild itself, on this tree: a conversation stored, SOUL.md edited, a refresh requested; the resumed
turn sends a prompt carrying the new SOUL.md, keeps the history, and records the epoch, so the turn after replays
those bytes without rebuilding again. Skipped without `HERMES_MAIN`.
"""

import json
import os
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

from hermes.agent import Session
from hermes.core.home import Home

pytestmark = [requires_main, requires_baseline]

NEW = Path(sys.executable).with_name("hermes")
WRITE = """
import json, sys
from pathlib import Path
from hermes_state import SessionDB
db = SessionDB(Path(json.load(sys.stdin)) / "state.db")
for n, prompt in enumerate(["You are one.", "You are two.", "You are three.", None]):
    db.create_session(f"sess-{n}-abc", "cli", model="m", system_prompt=prompt)
    db.append_message(f"sess-{n}-abc", "user", "hello")
db.close()
print("{}")
"""
CASES = {
    "every session": [],
    "one by id": ["--session", "sess-1-abc"],
    "one by prefix": ["--session", "sess-2"],
    "unknown": ["--session", "nope"],
    "json": ["--json"],
    "json one": ["--session", "sess-0-abc", "--json"],
}


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("main-history")
    run_baseline(WRITE, str(base), home=str(base))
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


def _requests(home: Path) -> list[tuple[str, str]]:
    with closing(sqlite3.connect(f"file:{home / 'state.db'}?mode=ro", uri=True)) as conn:
        return conn.execute("SELECT key, value FROM state_meta WHERE key LIKE 'prompt_refresh.%' ORDER BY key"
                            ).fetchall()


@pytest.mark.parametrize("case", CASES)
def test_refresh_prompts_as_main(written: Path, tmp_path: Path, case: str) -> None:
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        home.parent.mkdir(parents=True)
        shutil.copytree(written, home, ignore=shutil.ignore_patterns("*.sock"))
    said = {side: _run(side, home, ["sessions", "refresh-prompts", *CASES[case]]) for side, home in homes.items()}
    assert said["new"] == said["main"], said
    assert _requests(homes["new"]) == _requests(homes["main"])


def test_a_resumed_conversation_rebuilds_its_prompt_once_after_a_request(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve([{"text": "First."}, {"text": "Second."}, {"text": "Third."}], log, "Fake title")
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
        with Session.open(Home.at(home), environ=environ, cwd=work) as session:
            session.run_turn("hi")
            sid = session.id
        (home / "SOUL.md").write_text("You are Zanzibar, a careful archivist.\n")
        assert _run("new", home, ["sessions", "refresh-prompts"])[0] == 0
        for text in ("again", "and again"):
            with Session.resume(Home.at(home), sid, environ=environ, cwd=work) as resumed:
                resumed.run_turn(text)
    finally:
        server.shutdown()
        server.server_close()
    sent = [json.loads(line)["body"]["messages"] for line in log.read_text().splitlines()
            if json.loads(line)["body"].get("tools")]
    assert "Zanzibar" not in sent[0][0]["content"]
    assert "Zanzibar" in sent[1][0]["content"] and sent[2][0] == sent[1][0]  # rebuilt once, then replayed
    assert [m["content"] for m in sent[1][1:3]] == ["hi", "First."]  # the history kept
    with closing(sqlite3.connect(home / "state.db")) as conn:
        config = json.loads(conn.execute("SELECT model_config FROM sessions WHERE id = ?", (sid,)).fetchone()[0])
    assert config["prompt_refresh_epoch"] == 1
