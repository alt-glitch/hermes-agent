"""A resumed session replays its stored system prompt only while it still describes the runtime, as `main` does.

`main` (`agent/conversation_loop._stored_prompt_matches_runtime`) reuses a continuing session's stored prompt byte
for byte unless its trailer names another model or provider, its runtime block another working directory, or the
row holds no prompt at all; then it rebuilds the prompt for today's runtime and stores it, so the next turn replays
the new bytes. A prompt with no trailer (an old build's) keeps being reused. Here `main` writes a conversation
against the scripted provider; each tree continues it on its own copy, unchanged, under another model, from another
directory, with the stored prompt cleared, and with an old trailer-less prompt: both rebuild in the same cases and
replay in the others. Skipped without `HERMES_MAIN`.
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
from tests.e2e import fake_provider

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
LEGACY = "You are a helpful assistant from an older build."
_PROMPT = ("SELECT COALESCE(p.prompt, s.system_prompt) FROM sessions s LEFT JOIN system_prompts p "
           "ON p.hash = s.system_prompt_hash WHERE s.id = ?")


def _run(side: str, home: Path, work: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    work.mkdir(exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "NO_COLOR": "1",
           "TERM": "dumb", "HERMES_NO_UPDATE_CHECK": "1"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(work))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home), PATH=f"{NEW.parent}:/usr/bin:/bin")
    try:
        return subprocess.run(command, capture_output=True, text=True, env=env, cwd=work,
                              stdin=subprocess.DEVNULL, timeout=300)
    finally:
        if side == "main":
            stop_daemons(home)


def _turns(log: Path) -> list[dict]:
    """The agent turns the provider was sent (titles and model probes carry no tools)."""
    return [r["body"] for r in fake_provider.requests(log) if r["body"].get("tools")]


def _stored(home: Path, session: str) -> str | None:
    with closing(sqlite3.connect(home / "state.db")) as conn:
        return conn.execute(_PROMPT, (session,)).fetchone()[0]


def _set_prompt(home: Path, session: str, prompt: str | None) -> None:
    with closing(sqlite3.connect(home / "state.db")) as conn, conn:
        conn.execute("UPDATE sessions SET system_prompt = ?, system_prompt_hash = NULL WHERE id = ?",
                     (prompt, session))


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory):
    base = tmp_path_factory.mktemp("stored-prompt")
    log = base / "requests.jsonl"
    server = fake_provider.serve([], log, "Fake title")  # every turn answers "done"
    try:
        yield base, log, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def written(served: tuple[Path, Path, int]) -> tuple[Path, str]:
    base, _log, port = served
    home = base / "written" / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n", encoding="utf-8")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n", encoding="utf-8")
    done = _run("main", home, base / "written" / "work", ["chat", "-Q", "-q", "hello"])
    assert done.returncode == 0, done.stdout + done.stderr
    with closing(sqlite3.connect(home / "state.db")) as conn:
        (session,), = conn.execute("SELECT id FROM sessions").fetchall()
    assert _stored(home, session)
    return home, session


def _moved(label: str, value: str):
    """The stored prompt with its `label:` line saying *value*: a session whose runtime moved since it was built."""
    def edit(prompt: str) -> str:
        lines = prompt.split("\n")
        hits = [n for n, line in enumerate(lines) if line.startswith(f"{label}: ")]
        assert hits, label
        lines[hits[-1]] = f"{label}: {value}"
        return "\n".join(lines)
    return edit


# case -> (run from another directory, how the stored prompt is replaced, rebuilt?)
CASES = {
    "unchanged": (False, None, False),
    "run from another directory": (True, None, False),  # both resume in the session's own directory
    "another model": (False, _moved("Model", "older-model"), True),
    "another provider": (False, _moved("Provider", "openrouter"), True),
    "another working directory": (False, _moved("Current working directory", "/nonexistent/old"), True),   # left
    "no stored prompt": (False, lambda prompt: None, True),
    "an old prompt without a trailer": (False, lambda prompt: LEGACY, False),
}


def _copy(source: Path, home: Path, session: str, edit) -> str | None:
    shutil.copytree(source, home, ignore=shutil.ignore_patterns("*.sock"))
    if edit is not None:
        _set_prompt(home, session, edit(_stored(home, session)))
    return _stored(home, session)


# main compares the prompt's directory line with its process-level directory (`resolve_agent_cwd`); this tree has
# no such directory and does not compare it yet (`prompt.stored.stale`): the one case main rebuilds on that line.
_LEFT = {"another working directory"}


@pytest.mark.parametrize("case", [pytest.param(c, marks=pytest.mark.xfail(strict=True, reason="the directory line is "
                                                                          "not compared yet")) if c in _LEFT else c
                                  for c in CASES])
def test_resume_rebuilds_a_stale_prompt_as_main_does(served: tuple[Path, Path, int], written: tuple[Path, str],
                                                     tmp_path: Path, case: str) -> None:
    _base, log, _port = served
    source, session = written
    moved, edit, rebuilt = CASES[case]
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        before = _copy(source, home, session, edit)
        sent = len(_turns(log))
        work = source.parent / ("elsewhere" if moved else "work")
        done = _run(side, home, work, ["chat", "-Q", "--resume", session, "-q", "again"])
        assert done.returncode == 0, (side, done.stdout, done.stderr)
        turns = _turns(log)[sent:]
        assert len(turns) == 1, (side, len(turns))
        system = turns[0]["messages"][0]
        assert system["role"] == "system", side
        if not rebuilt:
            assert system["content"] == before, side  # replayed byte for byte
            continue
        assert system["content"] != before and "\nModel: fake-model\nProvider: custom" in system["content"], side
        assert _stored(home, session) == system["content"], side  # stored: the next turn replays it


def test_a_chat_moved_to_another_directory_keeps_its_prompt_as_main(served: tuple[Path, Path, int],
                                                                   written: tuple[Path, str], tmp_path: Path) -> None:
    """The row's directory moved (the desktop's move, `--in`) while the prompt names the old one: main replays the
    stored prompt, and so does this tree."""
    _base, log, _port = served
    source, session = written
    moved = source.parent / "moved"
    moved.mkdir(exist_ok=True)
    for side in ("main", "new"):
        home = tmp_path / side / "home"
        before = _copy(source, home, session, None)
        with closing(sqlite3.connect(home / "state.db")) as conn, conn:
            conn.execute("UPDATE sessions SET cwd = ? WHERE id = ?", (str(moved), session))
        sent = len(_turns(log))
        done = _run(side, home, source.parent / "work", ["chat", "-Q", "--resume", session, "-q", "again"])
        assert done.returncode == 0, (side, done.stdout, done.stderr)
        (turn,) = _turns(log)[sent:]
        assert turn["messages"][0]["content"] == before, side


def test_the_turn_after_a_rebuild_replays_its_bytes(served: tuple[Path, Path, int], written: tuple[Path, str],
                                                    tmp_path: Path) -> None:
    _base, log, _port = served
    source, session = written
    home = tmp_path / "home"
    before = _copy(source, home, session, _moved("Model", "older-model"))
    sent = len(_turns(log))
    for text in ("again", "and again"):
        done = _run("new", home, source.parent / "work", ["chat", "-Q", "--resume", session, "-q", text])
        assert done.returncode == 0, done.stdout + done.stderr
    first, second = (turn["messages"][0]["content"] for turn in _turns(log)[sent:])
    assert first != before and first == second
