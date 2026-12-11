"""A child route that cannot be resolved refuses the call before any child exists, in `main`'s
words (`agent/subagents/config.py:439-453`), through a real `Session`. The resolver's own reason in
the middle is `hermes.model`'s; `main`'s differs (its resolver), so only the framing is `main`'s."""
from __future__ import annotations

import json
from pathlib import Path

from tests.integration.test_agent_delegation import ONE_SHOT, delegate, provider, tool_results

from hermes.agent import Session


def test_an_unknown_delegation_provider_refuses_the_call_in_mains_words(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "NEVER-GOAL: run"}]), {"text": "Parent final."}],
              "NEVER-GOAL": [{"text": "a child ran"}]}
    with provider(tmp_path, queues, "delegation:\n  provider: no-such-provider\n") as (home, environ, work, log), \
            Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
        session.run_turn("Delegate it.")
        (refusal,) = tool_results(session)
    assert refusal["error"].startswith("Cannot resolve delegation provider 'no-such-provider': ")
    assert refusal["error"].endswith(
        ". Check that the provider is configured (API key set, valid provider name), or set delegation.base_url/"
        "delegation.api_key for a direct endpoint. Available providers: openrouter, nous, zai, kimi-coding, minimax.")
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    firsts = [next((m["content"] for m in b.get("messages", []) if m["role"] == "user"), "") for b in bodies]
    assert not any(str(first).startswith("NEVER-GOAL") for first in firsts), "a child was started"


PLUGIN = """\
[plugin]
id = "relay"
name = "Relay"
version = "1.0.0"
api = "1.1"

[[provider]]
id = "relay-provider"
label = "Relay"
transport = "relay:stream"
"""

PLUGIN_CODE = """\
def stream(call):
    yield {"choices": [{"index": 0, "delta": {"content": "PLUGIN-CHILD-ANSWER"}, "finish_reason": "stop"}]}
"""


def test_a_delegation_provider_from_a_plugin_routes_the_child_to_it(tmp_path: Path) -> None:
    """`delegation.provider` naming a provider an enabled plugin declares: the child talks to the
    plugin's transport (the parent's provider table reaches the child's route)."""
    queues = {"": [delegate(tasks=[{"goal": "PLUGIN-GOAL: answer"}]), {"text": "Parent final."}],
              "PLUGIN-GOAL": [{"text": "the scripted provider answered instead"}]}
    config = "delegation:\n  provider: relay-provider\n  model: any\nplugins:\n  enabled: [relay]\n"
    with provider(tmp_path, queues, config) as (home, environ, work, _log):
        folder = home.path / "plugins" / "relay"
        folder.mkdir(parents=True)
        (folder / "plugin.toml").write_text(PLUGIN)
        (folder / "relay.py").write_text(PLUGIN_CODE)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Delegate it.")
            (result,) = tool_results(session)
    assert "error" not in result, result
    assert "PLUGIN-CHILD-ANSWER" in json.dumps(result)
