"""AC3/TS08 (formal/cache_prefix, PrefixStable): within one conversation every request repeats
the previous one byte for byte: the same tools[] bytes, the same system prompt bytes, and the
earlier messages unchanged, so the provider's prompt cache always hits.

Drives the real turn loop (`run_turn`) with a real pinned `ToolSurface`, real tool handlers and
real HTTP to the scripted provider, over generated replies: text, single and parallel tool calls,
unknown names, misspelt names, deferred tools called by name, missing and malformed arguments.
"""
from __future__ import annotations

import importlib.util
import itertools
import json
import os
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes_agent.agent.transcript import Transcript
from hermes_agent.agent.turn import Conversation, EndReason, run_turn
from hermes_agent.model.resolve import resolve
from hermes_agent.tools.surface import build
from hermes_agent.tools.types import ConversationState, SurfaceContext, ToolContext
from hermes_core.config.store import ConfigStore
from hermes_core.home import Home

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_prefix", REPO / "tests" / "e2e" / "fake_provider.py")
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)

CALLS = st.sampled_from([
    {"name": "terminal", "arguments": {"command": "printf ok"}},
    {"name": "terminal", "arguments": {}},
    {"name": "Terminal", "arguments": {"command": "printf repaired"}},
    {"name": "read_file", "arguments": {"path": "missing.txt"}},
    {"name": "search_files", "arguments": {"pattern": "zzz", "path": "."}},
    {"name": "todo_list", "arguments": {"todos": []}},
    {"name": "no_such_tool", "arguments": {"x": "é"}},
])
STEP = st.one_of(st.builds(lambda text: {"text": text}, st.text(min_size=1, max_size=12)),
                 st.builds(lambda calls: {"tool_calls": calls}, st.lists(CALLS, min_size=1, max_size=3)))


def converse(tmp: Path, steps: list[dict]) -> list[dict]:
    home_dir, work, log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
    for path in (home_dir, work):
        path.mkdir(parents=True, exist_ok=True)
    log.unlink(missing_ok=True)
    server = fake_provider.serve(steps, log)
    try:
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home_dir)}
        config = ConfigStore(home_dir).load(lookup=environ.get)
        route = resolve({"provider": "custom", "default": "fake-model",
                         "base_url": f"http://127.0.0.1:{server.server_address[1]}/v1"}, {}, environ)
        surface = build(SurfaceContext(platform="cli", model=route.model, provider=route.provider, oneshot=True,
                                       config=config, environ=environ))
        home = Home.at(home_dir)
        conversation = Conversation(
            route=route, surface=surface, transcript=Transcript("pinned system prompt"),
            tools=ToolContext(home=home, cwd=work, environ=environ, config=config, session_id="s",
                              platform="cli", state=ConversationState()),
            environ=environ)
        end = run_turn(conversation, "go")
    finally:
        server.shutdown()
        server.server_close()
    assert end.reason is EndReason.ANSWER, end
    return [json.loads(line)["body"] for line in log.read_text().splitlines()]


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(steps=st.lists(STEP, max_size=4))
def test_every_request_extends_the_previous_one(tmp_path_factory, steps: list[dict]) -> None:
    bodies = converse(tmp_path_factory.mktemp("prefix"), steps)
    first = bodies[0]
    for n, (before, after) in enumerate(itertools.pairwise(bodies), start=2):
        assert json.dumps(after["tools"]) == json.dumps(first["tools"]), f"request {n}: tools[] bytes changed"
        assert after["messages"][0] == first["messages"][0], f"request {n}: system prompt changed"
        assert after["messages"][:len(before["messages"])] == before["messages"], f"request {n}: history rewritten"
