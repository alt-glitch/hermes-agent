"""`hermes sessions browse` on a terminal: the same full-screen picker as `main` (hermes_cli/sessions_cmd_browse.py).

`main` writes three conversations against the scripted provider; each tree browses its own copy in a pseudo-terminal
(100 x 30, read through a VT100 emulator) and the screens must be the same at each step: the list, a filter typed,
the filter cleared and the cursor moved, `d` asking about the row under it, `y` deleting it, and `q` leaving with
"Cancelled.". The deleted row is gone from both files, the others stay. Their times are pinned to fixed days, so
the Active column does not depend on when each tree runs. Skipped without `HERMES_MAIN`.
"""

import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_cli_repl_vs_main import stop_daemons
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal

pytestmark = [requires_main, pytest.mark.platforms("linux")]

NEW = Path(sys.executable).with_name("hermes")
ASKED = ("alpha one", "beta two", "gamma three")
DAY = 86400.0
FIRST = 1_767_225_600.0   # 2026-01-01 00:00 UTC


def _env(side: str, home: Path, work: Path) -> dict[str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "LANG": "C.UTF-8",
           "LC_ALL": "C.UTF-8", "TERM": "xterm-256color", "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(work))
    else:
        env.update(HERMES_HOME=str(home), PATH=f"{NEW.parent}:/usr/bin:/bin")
    return env


def _argv(side: str, *args: str) -> list[str]:
    return [str(launcher()), str(main_hermes()), *args] if side == "main" else [str(NEW), *args]


@pytest.fixture(scope="module")
def written(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    base = tmp_path_factory.mktemp("browse")
    server = fake_provider.serve([], base / "requests.jsonl", "Fake title")
    home, work = base / "home", base / "work"
    home.mkdir()
    work.mkdir()
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    try:
        for text in ASKED:
            done = subprocess.run(_argv("main", "chat", "-Q", "-q", text), env=_env("main", home, work), cwd=work,
                                  capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
            assert done.returncode == 0, done.stdout + done.stderr
    finally:
        stop_daemons(home)
        server.shutdown()
        server.server_close()
    with closing(sqlite3.connect(home / "state.db")) as db, db:
        ids = [row[0] for row in db.execute("SELECT id FROM sessions ORDER BY started_at")]
        assert len(ids) == len(ASKED)
        for n, ident in enumerate(ids):   # chats a person had (-q runs list only with --all), untitled, fixed days
            at = FIRST + n * DAY
            db.execute("UPDATE sessions SET title = NULL, source = 'cli', started_at = ?, ended_at = ?, "
                       "last_activity_at = ? WHERE id = ?", (at, at + 60, at + 60, ident))
            db.execute("UPDATE messages SET timestamp = ? WHERE session_id = ?", (at + 30, ident))
    yield home


def _screen(term: Terminal) -> list[str]:
    return [line.rstrip() for line in term.screen_lines()]


def _browse(side: str, source: Path, root: Path) -> tuple[list[list[str]], str, set[str]]:
    home, work = root / side / "home", root / side / "work"
    shutil.copytree(source, home, ignore=shutil.ignore_patterns("*.sock"))
    work.mkdir()
    frames: list[list[str]] = []
    with Terminal.spawn(_argv(side, "sessions", "browse"), env=_env(side, home, work), cwd=work,
                        columns=100, lines=30) as term:
        try:
            term.wait_text("Browse sessions — ↑↓ navigate", timeout=120)
            term.wait_text("1/3 sessions   d delete")
            frames.append(_screen(term))
            term.type("beta")
            term.wait_text("(filtered from 3)")
            frames.append(_screen(term))
            term.press("esc")
            term.wait_text("1/3 sessions")
            term.press("down")
            term.wait_text("2/3 sessions")
            frames.append(_screen(term))
            term.type("d")
            term.wait_text("? [y/N]")
            frames.append(_screen(term))
            term.type("y")
            term.wait_text("Deleted.")
            frames.append(_screen(term))
            term.type("q")
            code = term.wait_exit(60)
            tail = term.transcript().rstrip().splitlines()[-1].strip()
        finally:
            if side == "main":
                stop_daemons(home)
    assert code == 0, (side, term.transcript())
    with closing(sqlite3.connect(home / "state.db")) as db:
        left = {row[0] for row in db.execute("SELECT id FROM sessions")}
    return frames, tail, left


def test_the_picker_draws_filters_deletes_and_leaves_as_main(written: Path, tmp_path: Path) -> None:
    main_frames, main_tail, main_left = _browse("main", written, tmp_path)
    new_frames, new_tail, new_left = _browse("new", written, tmp_path)
    for n, (ours, theirs) in enumerate(zip(new_frames, main_frames, strict=True)):
        assert ours == theirs, f"frame {n}"
    assert new_tail == main_tail == "Cancelled."
    assert new_left == main_left and len(new_left) == len(ASKED) - 1
