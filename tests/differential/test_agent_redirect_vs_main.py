"""`Session.redirect` sends what `main`'s `AIAgent.redirect` sends.

One turn runs against the scripted provider through `main` (its `AIAgent` driven in-process by
`main_redirect.py` under `b.sh`) and through `Session`; while the turn's model request streams, a
second thread redirects it. Each side's chat requests are compared after the system message and
tools[] (the prompt surface differs between a bare `AIAgent` and a CLI session by construction).

Cases (the provider streams slowly so the redirect lands mid-request; times have a second of slack):
- `silent`: the request is cut before any text: a hidden placeholder reply, then the correction.
- `partial`: the request is cut after its first words: they stay as the reply, then the correction.
- `twice`: two redirects cut the same request: one correction, the second joined to the first.
- `after-tools`: the redirect cuts the request that follows a tool round.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
SLOW = {"chunk_delay": 2.0}
TERMINAL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
CASES: dict[str, tuple[list[dict[str, Any]], list[tuple[int, float, str]]]] = {
    "silent": ([{"text": "", "delay": 4.0}, {"text": "Postgres it is."}],
               [(1, 1.0, "No, use Postgres instead.")]),
    "partial": ([{"text": "Using SQLite for this.", **SLOW}, {"text": "Postgres it is."}],
                [(1, 5.0, "No, use Postgres instead.")]),
    "twice": ([{"text": "", "delay": 5.0}, {"text": "Postgres, on port 5433."}],
              [(1, 1.0, "No, use Postgres instead."), (1, 1.0, "And port 5433.")]),
    "after-tools": ([TERMINAL, {"text": "", "delay": 4.0}, {"text": "Postgres it is."}],
                    [(2, 1.0, "No, use Postgres instead.")]),
}


def _chats(log: Path) -> int:
    if not log.exists():
        return 0
    return sum(1 for line in log.read_text().splitlines()
               if '"/v1/chat/completions"' in line and '"tools"' in line)


def converse(side: str, root: Path, case: str) -> tuple[list[dict[str, Any]], list[bool]]:
    steps, redirects = CASES[case]
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve(steps, log, "Fake title")
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    prompt = "Set up the database for the app."
    try:
        (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
        if side == "main":
            spec = root / side / "spec.json"
            spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "url": url, "log": str(log),
                                        "session_id": "redirect-case", "prompt": prompt, "redirects": redirects}))
            driver = Path(__file__).with_name("main_redirect.py")
            done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(driver), str(spec)], env=env, cwd=work,
                                  capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done.stderr[-3000:]
            answers = json.loads(done.stdout.strip().splitlines()[-1])["answers"]
        else:
            answers = []
            with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
                def redirect() -> None:
                    for seen, after, text in redirects:
                        while _chats(log) < seen:
                            time.sleep(0.02)
                        time.sleep(after)
                        answers.append(session.redirect(text))

                thread = threading.Thread(target=redirect, daemon=True)
                thread.start()
                session.run_turn(prompt)
                thread.join(timeout=5)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    return [b["messages"][1:] for b in bodies if b.get("tools")], answers


@pytest.mark.parametrize("case", sorted(CASES))
def test_redirect_sends_what_main_sends(tmp_path: Path, case: str) -> None:
    theirs, their_answers = converse("main", tmp_path, case)
    ours, our_answers = converse("ours", tmp_path, case)
    assert our_answers == their_answers
    assert ours == as_intended(theirs)
