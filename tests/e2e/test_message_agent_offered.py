"""`message_agent` through real turns: offered in a profile's Bot Chat on a Bot Mode install and nowhere else, and,
with no gateway owning the teammate's Bot Chat, answering as `main` does there: not sent, safe to resend.

A root (Bot-Mode-managed) with a named profile `scribe`. The default profile's Bot Chat turn (`hermes chat -c "Bot
Chat" --create-if-missing -Q`, scripted model) sees the tool and calls it for @scribe; another conversation of the
same profile and a Bot Chat on an install that does not run Bot Mode are not offered it. Nothing reaches scribe's
store.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

from hermes.tools.bots.message import UNAVAILABLE

HERMES = Path(sys.executable).with_name("hermes")


def _turn(root: Path, tmp_path: Path, steps: list[dict], *args: str) -> list[dict]:
    log = tmp_path / f"model-{len(list(tmp_path.glob('model-*')))}.jsonl"
    model = fake_provider.serve(steps, log)
    try:
        (root / "config.yaml").write_text("model:\n  provider: custom\n  default: fake\n"
                                          f"  base_url: http://127.0.0.1:{model.server_address[1]}/v1\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(root), "OPENAI_API_KEY": "sk-fake", "TZ": "UTC", "HOME": str(tmp_path)}
        done = subprocess.run([str(HERMES), "chat", *args, "-Q", "-q", "hello"], env=env, cwd=tmp_path,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False)
    finally:
        model.shutdown()
        model.server_close()
    assert done.returncode == 0, done.stdout + done.stderr
    return [json.loads(line)["body"] for line in log.read_text().splitlines()]


def _names(body: dict) -> set[str]:
    return {tool["function"]["name"] for tool in body.get("tools", [])}


@pytest.mark.parametrize("managed", [True, False])
def test_offered_only_in_a_bot_chat(tmp_path: Path, managed: bool) -> None:
    root = tmp_path / "root"
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(root)}
    assert subprocess.run([str(HERMES), "profile", "create", "scribe"], env=env, capture_output=True).returncode == 0
    if managed:
        (root / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    title: Chief\n")
    call = {"tool_calls": [{"name": "message_agent", "arguments": {"target": "scribe", "message": "Draft it."}}]}
    steps = [call, {"text": "Asked."}] if managed else [{"text": "Hi."}]
    sent = _turn(root, tmp_path, steps, "-c", "Bot Chat", "--create-if-missing")
    assert ("message_agent" in _names(sent[0])) is managed
    assert "message_agent" not in _names(_turn(root, tmp_path, [{"text": "Hi."}])[0])
    if managed:
        result = json.loads(next(m["content"] for m in sent[1]["messages"] if m["role"] == "tool"))
        assert result["reason"] == "runtime_unavailable" and result["error"] == UNAVAILABLE
        assert len(result["delivery_id"]) == 64
        assert not (root / "profiles" / "scribe" / "state.db").exists()
