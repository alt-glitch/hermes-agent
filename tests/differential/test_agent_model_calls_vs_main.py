"""What the conversation hands the model layer on each call, judged by the bytes `main` sends.

The same scripted turns run through `main` (`hermes chat -q`, one process per turn, `--resume`
after the first) and through `Session` (opened, then resumed per turn), against the scripted
provider; every agent request is compared after normalizing what differs by construction (session
ids, the system prompt's text and tools[], which belong to the prompt-surface slice).

- `signed`: the signed reasoning of a reply (`AssistantTurn.reasoning_details`, stored on its row)
  goes back with it on the next call of the turn and on the next turn after a resume.
- `opencode`: a route keyed on the conversation gets the session's id on every call
  (`ChatRequest.session_id`, OpenCode's header; Nous's body field needs a Portal login `main` checks
  before any request, so it is judged by the model layer's wire snapshot).

Not here: `ChatRequest.system_prefix` (the Messages wire's split of the system prompt): `main`'s
environment lacks the `anthropic` package its Messages client needs, so the split is judged by the
model layer's wire snapshot (`tests/integration/test_model_wire_snapshot.py`, `main`'s captured
request) and here only through what the session passes (`Pinned.prefix`).
"""
from __future__ import annotations

import difflib
import json
import os
import re
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

TERMINAL = {"name": "terminal", "arguments": {"command": "echo hi"}}
SIGNED = [{"type": "reasoning.text", "text": "I should look first.", "signature": "c2lnLW9uZQ==",
           "format": "anthropic-claude-v1", "index": 0}]
SIGNED_2 = [{"type": "reasoning.text", "text": "It printed hi.", "signature": "c2lnLXR3bw==",
             "format": "anthropic-claude-v1", "index": 0}]
CASES: dict[str, tuple[str, dict[str, str], list[list[dict[str, Any]]]]] = {
    # A gateway whose messages carry `reasoning_details`: the signed reasoning goes back as it came.
    "signed": (
        "model:\n  provider: ai-gateway\n  default: anthropic/claude-opus-5.5\n",
        {"AI_GATEWAY_API_KEY": "sk-gw-fake-key-for-tests", "AI_GATEWAY_BASE_URL": "$URL/v1"},
        [[{"reasoning": "I should look first.", "reasoning_details": SIGNED, "tool_calls": [TERMINAL]},
          {"reasoning": "It printed hi.", "reasoning_details": SIGNED_2, "text": "It printed hi."}],
         [{"text": "Still hi."}]]),
    # A route keyed on the conversation: OpenCode's `x-opencode-session` header.
    "opencode": (
        "model:\n  provider: opencode-zen\n  default: kimi-k2\n",
        {"OPENCODE_ZEN_API_KEY": "sk-zen-fake-key-for-tests", "OPENCODE_ZEN_BASE_URL": "$URL/v1"},
        [[{"tool_calls": [TERMINAL]}, {"text": "It printed hi."}], [{"text": "Still hi."}]]),
}
# Session ids, and `main`'s affinity key for a conversation its gateway hosts (`gwk_` + a hash of the
# gateway's session key, `agent/prompt_cache_scope.py`): an opaque per-conversation key either way.
SID = re.compile(r"local-[0-9a-f]{64}|\d{8}_\d{6}_[0-9a-f]{6}|gwk_[0-9a-f]{24}")


def converse(side: str, root: Path, case: str) -> list[dict[str, Any]]:
    config, keys, turns = CASES[case]
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    server = fake_provider.serve([step for turn in turns for step in turn], log, "Fake title")
    url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        (home / "config.yaml").write_text(config)
        (home / ".env").write_text("".join(f"{k}={v.replace('$URL', url)}\n" for k, v in keys.items()))
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC",
                   **{k: v.replace("$URL", url) for k, v in keys.items()})
        session_id = ""
        for n in range(len(turns)):
            prompt = f"Turn {n}: run echo hi and tell me what it printed."
            if side == "main":
                argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat",
                        *(["--resume", session_id] if session_id else []), "-q", prompt]
                done = subprocess.run(argv, env=env, cwd=work, capture_output=True, text=True, timeout=600,
                                      stdin=subprocess.DEVNULL)
                assert done.returncode == 0, done.stdout[-2000:]
                session_id = session_id or sqlite3.connect(home / "state.db").execute(
                    "SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()[0]
            else:
                options = SessionOptions(source="cli", platform="cli")
                session = (Session.resume(Home.at(home), session_id, environ=env, options=options) if session_id
                           else Session.open(Home.at(home), environ=env, cwd=work, options=options))
                with session:
                    session.run_turn(prompt)
                    session_id = session.id
    finally:
        server.shutdown()
        server.server_close()
    records = [json.loads(line) for line in log.read_text().splitlines() if line]
    keys = {r["headers"].get("x-opencode-session") for r in records if (r["body"] or {}).get("tools")}
    assert len(keys) == 1, f"{side}: one affinity key per conversation, got {keys}"
    return [_normalized(r, home, work) for r in records if (r["body"] or {}).get("tools")]


def _normalized(record: dict[str, Any], home: Path, work: Path) -> dict[str, Any]:
    def clean(node: object) -> object:
        if isinstance(node, str):
            for raw, token in ((str(work), "$WORK"), (str(home), "$HOME")):
                node = node.replace(raw, token)
            return SID.sub("$SID", node)
        if isinstance(node, list):
            return [clean(item) for item in node]
        if isinstance(node, dict):
            return {key: clean(value) for key, value in node.items()}
        return node

    body = dict(record["body"])
    body.pop("tools", None)
    # The request's own `reasoning` setting is the model layer's (on this path `main` sends none where
    # the model layer sends `{"enabled": true, "effort": "medium"}`; reported to the model lead).
    body.pop("reasoning", None)
    system = body.pop("system", None)
    if isinstance(system, list):  # the blocks' text is the prompt slice's; their split and markers are ours
        body["system"] = [{k: ("<text>" if k == "text" else v) for k, v in block.items()} for block in system]
    messages = body.get("messages") or []
    if messages and messages[0].get("role") == "system":
        body["messages"] = messages[1:]
    session = record["headers"].get("x-opencode-session")
    return clean({"path": record["path"], "body": body, "x-opencode-session": session})  # type: ignore[return-value]


@pytest.mark.parametrize("case", sorted(CASES))
def test_each_call_carries_what_main_sends(tmp_path: Path, case: str) -> None:
    theirs = converse("main", tmp_path, case)
    ours = converse("ours", tmp_path, case)
    assert len(ours) == len(theirs) == sum(len(turn) for turn in CASES[case][2])
    for n, (mine, main) in enumerate(zip(ours, theirs, strict=True), start=1):
        assert mine == main, f"request {n} differs:\n" + "\n".join(difflib.unified_diff(
            json.dumps(main, indent=1, sort_keys=True).splitlines(),
            json.dumps(mine, indent=1, sort_keys=True).splitlines(), "main", "ours", lineterm="", n=2))
