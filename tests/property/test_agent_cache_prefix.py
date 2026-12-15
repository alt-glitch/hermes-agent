"""AC3/TS08 (formal/cache_prefix, PrefixStable): within one conversation every request repeats
the previous one byte for byte: the same tools[] bytes, the same system prompt bytes, and the
earlier messages unchanged, so the provider's prompt cache always hits.

Drives a real `Session` over a real home and `state.db`, real tool handlers and real HTTP to the
scripted provider, through generated conversations: one or two user turns, each a run of replies
with single and parallel tool calls (unknown and misspelt names, deferred tools called by name,
missing and malformed arguments, a memory write, a skill created) ending in text, and the second turn sometimes
in a resumed session (a new process continuing from `state.db`). Messages are compared as values (a provider
renders them through its chat template, so key order is not part of the cached prefix); tools[] as bytes.
"""

import itertools
import json
import os
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider
from tests.property.test_agent_compaction import TURN as COMPACTING_TURN
from tests.property.test_agent_compaction import converse as compacting_conversation
from tests.property.test_agent_compaction import scratch

from hermes.agent import EndReason, Session, SessionOptions
from hermes.core.home import Home

CALLS = st.sampled_from([
    {"name": "terminal", "arguments": {"command": "printf ok"}},
    {"name": "terminal", "arguments": {}},
    {"name": "Terminal", "arguments": {"command": "printf repaired"}},
    {"name": "read_file", "arguments": {"path": "missing.txt"}},
    {"name": "search_files", "arguments": {"pattern": "zzz", "path": "."}},
    {"name": "todo_list", "arguments": {"todos": []}},
    {"name": "no_such_tool", "arguments": {"x": "é"}},
    # what the prompt shows: a memory write and a new skill change nothing in this conversation's prefix (main's
    # frozen snapshot; the B-cache audit's mutant M1, a prompt rebuilt every turn, survived without these)
    {"name": "memory", "arguments": {"target": "memory", "operations": [{"action": "add",
                                                                          "content": "The user likes green tea."}]}},
    {"name": "skill_manage", "arguments": {"operations": [{"name": "tea-notes", "action": "create", "content": (
        "---\nname: tea-notes\ndescription: Use when brewing tea. Steep times.\n---\n\n"
        "Steep green tea 2 minutes.\n")}]}},
])
TOOL_STEP = st.builds(lambda calls: {"tool_calls": calls}, st.lists(CALLS, min_size=1, max_size=3))
TURN = st.builds(lambda tools, text: [*tools, {"text": text}], st.lists(TOOL_STEP, max_size=3),
                 st.text(min_size=1, max_size=12))


def converse(tmp: Path, turns: list[list[dict]], resume: bool) -> list[dict]:
    home_dir, work, log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
    for path in (home_dir, work):
        path.mkdir(parents=True, exist_ok=True)
    server = fake_provider.serve([step for turn in turns for step in turn], log)
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            # the background review is a fork with requests of its own, not part of this chain
            "auxiliary:\n  background_review:\n    enabled: false\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home_dir)}
        home = Home.at(home_dir)
        session = Session.open(home, environ=environ, cwd=work, options=SessionOptions(source="cli"))
        for n, _turn in enumerate(turns):
            if n and resume:
                session.close()
                session = Session.resume(home, session.id, environ=environ)
            assert session.run_turn(f"turn {n}").reason is EndReason.ANSWER
        session.close()
    finally:
        server.shutdown()
        server.server_close()
    return [json.loads(line)["body"] for line in log.read_text().split("\n") if line]


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(turns=st.lists(TURN, min_size=1, max_size=2), resume=st.booleans())
def test_every_request_extends_the_previous_one(tmp_path_factory, turns: list[list[dict]], resume: bool) -> None:
    bodies = converse(tmp_path_factory.mktemp("prefix"), turns, resume)
    first = bodies[0]
    for n, (before, after) in enumerate(itertools.pairwise(bodies), start=2):
        assert json.dumps(after["tools"]) == json.dumps(first["tools"]), f"request {n}: tools[] bytes changed"
        assert after["messages"][0] == first["messages"][0], f"request {n}: system prompt changed"
        assert after["messages"][:len(before["messages"])] == before["messages"], f"request {n}: history rewritten"


@settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(turns=st.lists(COMPACTING_TURN, min_size=2, max_size=5))
def test_a_compaction_is_the_only_rewrite_and_keeps_the_prompt_bytes(tmp_path_factory, turns: list[list[dict]]) -> None:
    """AC3 and AC11 through compaction (formal/cache_prefix): every request extends the one before
    it unless a compaction ran between them, and the prompt and tools[] rebuilt at a compaction are
    the same bytes when nothing they show changed. The one other rewrite is `main`'s: a turn that ended
    unanswered (an overflow nothing could compact) has its request joined with the next turn's."""
    bodies, _events, _texts = compacting_conversation(scratch(tmp_path_factory), turns)
    agent = [n for n, body in enumerate(bodies) if body.get("tools")]
    first = bodies[agent[0]]
    for earlier, later in itertools.pairwise(agent):
        before, after = bodies[earlier], bodies[later]
        assert json.dumps(after["tools"]) == json.dumps(first["tools"]), f"request {later + 1}: tools[] changed"
        assert after["messages"][0] == first["messages"][0], f"request {later + 1}: system prompt changed"
        if later == earlier + 1:  # no summarizer request between them
            assert extends(before["messages"], after["messages"]), f"request {later + 1}"


def extends(before: list[dict], after: list[dict]) -> bool:
    """*after* repeats *before*, or *before* ended on an unanswered request that *after* joins with the
    next one ("request\n\nnext", `main`'s `_merge_consecutive_users`)."""
    if after[:len(before)] == before:
        return True
    last, joined = before[-1], after[len(before) - 1] if len(after) >= len(before) else {}
    return (after[:len(before) - 1] == before[:-1] and last.get("role") == joined.get("role") == "user"
            and isinstance(last.get("content"), str)
            and str(joined.get("content", "")).startswith(last["content"] + "\n\n"))
