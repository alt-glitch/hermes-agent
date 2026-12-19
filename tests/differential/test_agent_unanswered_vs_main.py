"""After a turn that ended unanswered, the next request is `main`'s (harness 18): the same two turns through `main`'s
`hermes -z`, the second with `--resume`, and through this tree twice: one open `Session` (as a terminal or chat keeps
it) and the same two `hermes -z` runs (the second rebuilt from the store). Each side's chat requests are compared after
the system message. `main` closes the failed turn with its boundary row and sends it (8f0322da5b), so the next message
is not joined to the failed one and the model is not asked to act on it again; what the tools did is kept.

`main`'s `AIAgent` driven in-process without a session store (`main_context.py`) writes no boundary and joins the two
messages: no user's path runs without one (main_context is kept for `/context`)."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

REFUSED = {"status": 400, "error": "Invalid request: the model refused the message format"}
TERMINAL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
CASES: dict[str, list[dict[str, Any]]] = {
    "nothing_ran": [REFUSED, {"text": "hello"}],
    "a_tool_ran": [TERMINAL, REFUSED, {"text": "hello"}],
}
PROMPTS = ("say hi", "again please")


def requests(side: str, root: Path, case: str, *, open_session: bool = False,
             codes: list[int] | None = None) -> list[list[dict[str, Any]]]:
    """*side*'s chat requests (the ones offering tools) for the two turns; *open_session*: this tree's two turns on one
    open `Session`, else two `hermes -z` runs, the second resuming the first's conversation (their exit codes go to
    *codes*)."""
    codes = [] if codes is None else codes
    name = f"{side}-session" if open_session else side
    home, work, log = root / name / "home", root / name / "work", root / name / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve(CASES[case], log, "Fake title")
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n"
                                      "agent:\n  api_max_retries: 1\n"
                                      "auxiliary:\n  background_review:\n    enabled: false\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
               NO_COLOR="1", TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    try:
        if open_session:
            with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
                for prompt in PROMPTS:
                    session.run_turn(prompt)
        else:
            argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [
                str(Path(sys.executable).parent / "hermes")]
            resume: tuple[str, ...] = ()
            for prompt in PROMPTS:
                done = subprocess.run([*argv, "-z", prompt, *resume], env=env, cwd=work, stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, timeout=300)
                codes.append(done.returncode)
                with sqlite3.connect(home / "state.db") as db:
                    [(sid,)] = db.execute("SELECT id FROM sessions WHERE message_count > 0")
                resume = ("--resume", sid)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    return [[{k: m[k] for k in ("role", "content", "tool_call_id") if k in m} for m in b["messages"][1:]]
            for b in bodies if b.get("tools")]


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_turn_after_an_unanswered_one_sends_what_main_sends(tmp_path: Path, case: str) -> None:
    their_codes: list[int] = []
    our_codes: list[int] = []
    theirs = requests("main", tmp_path, case, codes=their_codes)
    assert theirs[-1][-2]["role"] == "assistant" and theirs[-1][-1] == {"role": "user", "content": PROMPTS[1]}
    assert requests("ours", tmp_path, case, open_session=True) == theirs
    assert requests("ours", tmp_path, case, codes=our_codes) == theirs
    assert our_codes == their_codes
