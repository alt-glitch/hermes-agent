"""`approvals.mode: smart`: the reviewer a flagged command goes to first sends what `main`'s sends
(`approval/smart.py:_smart_approve`) and its answer decides as `main`'s does.

`main`'s reviewer runs in-process (`main_guardian.py` under `b.sh`) against the scripted provider; ours runs
inside a real `Session` turn whose model asks for the same flagged command, with a person standing by.
The scripted provider answers every request without tools (the reviewer's) with the case's word.
- APPROVE: the command runs and nobody is asked.
- DENY: with a person present they may still override it once (`main`'s `_smart_gate`: `smart_denied_for_owner`),
  so they are asked; the person here refuses, and the command does not run.
- anything else: the person is asked (`main`'s escalate).
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot, routed_provider

from hermes.agent import ApprovalReply, Decision, OpenQuestion, Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
COMMAND = 'python3 -c "print(1)"'
FLAG = "script execution via -e/-c flag"
CONFIG = "model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\napprovals:\n  mode: smart\n"


def _reviews(log: Path) -> list[dict[str, Any]]:
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    return [b for b in bodies if not b.get("tools")]


def review_main(root: Path, word: str) -> tuple[dict[str, Any], str]:
    home, log = root / "main" / "home", root / "main" / "requests.jsonl"
    home.mkdir(parents=True)
    server = routed_provider.serve({"": []}, log, word)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        (home / "config.yaml").write_text(CONFIG.format(url=url))
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        spec = root / "main" / "spec.json"
        spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "command": COMMAND,
                                    "description": FLAG}))
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), TZ="UTC")
        done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(Path(__file__).with_name("main_guardian.py")),
                               str(spec)], env=env, capture_output=True, text=True, timeout=300)
        assert done.returncode == 0, done.stderr[-3000:]
    finally:
        server.shutdown()
        server.server_close()
    (review,) = _reviews(log)
    return review, json.loads(done.stdout.strip().splitlines()[-1])["verdict"]


def review_ours(root: Path, word: str) -> tuple[dict[str, Any], list[OpenQuestion], dict[str, Any]]:
    home, work, log = root / "ours" / "home", root / "ours" / "work", root / "ours" / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    call = {"tool_calls": [{"name": "terminal", "arguments": {"command": COMMAND}}]}
    server = routed_provider.serve({"": [call, {"text": "Done."}]}, log, word)
    asked: list[OpenQuestion] = []

    def ask(question: OpenQuestion) -> None:
        asked.append(question)
        question.answer(ApprovalReply(Decision.DENY))

    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1"
        (home / "config.yaml").write_text(CONFIG.format(url=url))
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), TZ="UTC")
        with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli"),
                          ask=ask) as session:
            session.run_turn("Run the check.")
            (result,) = [json.loads(r["content"]) for r in session.transcript.messages if r.get("role") == "tool"]
    finally:
        server.shutdown()
        server.server_close()
    (review,) = _reviews(log)
    return review, asked, result


@pytest.mark.parametrize(("word", "verdict"), [("APPROVE", "approve"), ("DENY", "deny"), ("maybe", "escalate")])
def test_the_reviewer_asks_what_main_asks_and_its_answer_decides_as_mains(
        tmp_path: Path, word: str, verdict: str) -> None:
    theirs, their_verdict = review_main(tmp_path, word)
    ours, asked, result = review_ours(tmp_path, word)
    assert their_verdict == verdict
    assert ours == theirs
    assert bool(asked) is (verdict != "approve")
    ran = result.get("exit_code") == 0 and "1" in str(result.get("output"))
    assert ran is (verdict == "approve"), result
