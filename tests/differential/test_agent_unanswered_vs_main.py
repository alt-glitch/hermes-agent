"""After a turn that ended unanswered, the next request is `main`'s: the same two turns through `main`
(its `AIAgent` driven in-process by `main_context.py`, the next turn given the first one's history) and
through `Session`, each side's chat requests compared after the system message. `main` sends an
unanswered request and the next one as one user message joined by a blank line."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
DRIVER = Path(__file__).with_name("main_context.py")
REFUSED = {"status": 400, "error": "Invalid request: the model refused the message format"}
TERMINAL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
CASES: dict[str, list[dict[str, Any]]] = {
    "nothing_ran": [REFUSED, {"text": "hello"}],
    "a_tool_ran": [TERMINAL, REFUSED, {"text": "hello"}],
}


def requests(side: str, root: Path, case: str) -> list[list[dict[str, Any]]]:
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve(CASES[case], log, "Fake title")
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    prompts = ["say hi", "again please"]
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n"
                                      "agent:\n  api_max_retries: 1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
    try:
        if side == "main":
            spec = root / "spec.json"
            spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "url": url, "prompts": prompts}))
            done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(DRIVER), str(spec)],
                                  env=env, cwd=work, capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done.stderr[-3000:]
        else:
            with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
                for prompt in prompts:
                    session.run_turn(prompt)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    return [[{k: m[k] for k in ("role", "content", "tool_call_id") if k in m} for m in b["messages"][1:]]
            for b in bodies if b.get("tools")]


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_turn_after_an_unanswered_one_sends_what_main_sends(tmp_path: Path, case: str) -> None:
    assert requests("ours", tmp_path, case) == requests("main", tmp_path, case)
