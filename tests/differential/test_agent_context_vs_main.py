"""`Session.context_breakdown()` (`/context`) estimates what `main`'s `compute_session_context_breakdown`
estimates. The same conversation runs through `main` (its `AIAgent` driven in-process by `main_context.py`)
and through `Session`, against a provider whose usage counts only the rows after the system message plus a
constant, so both sides' provider readings are equal when their rows are. Compared end to end: the window,
the occupancy and where it comes from (the turn's first reading plus an estimate of what followed), and
the conversation, rules and memory categories. A bare `AIAgent`'s prompt and tools differ from a CLI
session's by construction, so the system prompt, skills and tool categories are compared by running this
tree's arithmetic on `main`'s own tiers, memory blocks and tools[].
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.e2e import fake_provider

from hermes.agent import ContextBreakdown, Session, SessionOptions, TurnEnded
from hermes.agent.context_usage import categories
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
DRIVER = Path(__file__).with_name("main_context.py")
READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "notes.txt"}}]}
CASES: dict[str, tuple[list[dict[str, Any]], list[str]]] = {
    # The last turn made one request: its reading is exact.
    "two_turns": ([READ, {"text": "The notes say hello."}, {"text": "Second answer."}],
                  ["Read notes.txt.", "And now?"]),
    # The last turn made two: the first one's reading plus the rows after it.
    "tool_turn": ([READ, {"text": "The notes say hello."}], ["Read notes.txt."]),
}


def prepare(home: Path, work: Path) -> None:
    (work / "notes.txt").write_text("hello\n" * 50)
    (work / "AGENTS.md").write_text("# Rules\nAlways answer briefly.\n")
    (home / "memories").mkdir()
    (home / "memories" / "MEMORY.md").write_text("The user works on Hermes.\n§\nPrefers tea.\n")
    (home / "memories" / "USER.md").write_text("Name: Sam.\n")


def converse(side: str, root: Path, case: str) -> Any:
    steps, prompts = CASES[case]
    home, work = root / side / "home", root / side / "work"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    prepare(home, work)
    server = fake_provider.serve(steps, root / side / "requests.jsonl", "Fake title", measured=True,
                                 prefix_tokens=5000)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    (home / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake-model\n  base_url: {url}\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
    try:
        if side == "main":
            spec = root / "spec.json"
            spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "url": url, "prompts": prompts}))
            done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(DRIVER), str(spec)],
                                  env=env, cwd=work, capture_output=True, text=True, timeout=300)
            assert done.returncode == 0, done.stderr[-3000:]
            return json.loads(done.stdout.strip().splitlines()[-1])
        with Session.open(Home.at(home), environ=env, cwd=work, options=SessionOptions(source="cli")) as session:
            events = []
            for prompt in prompts:
                session.run_turn(prompt, events.append)
            context = session.context_breakdown()
            end = events[-1]
            assert isinstance(end, TurnEnded) and end.context is not None
            assert (end.context.tokens, end.context.estimated) == (context.context_used, context.estimated)
            return context
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("case", sorted(CASES))
def test_context_breakdown_estimates_as_main(tmp_path: Path, case: str) -> None:
    theirs = converse("main", tmp_path, case)
    ours: ContextBreakdown = converse("ours", tmp_path, case)
    payload = theirs["payload"]
    assert (ours.context_max, ours.context_used, ours.source, ours.estimated) == (
        payload["context_max"], payload["context_used"], payload["context_source"], payload["context_estimated"])
    assert ours.context_percent == payload["context_percent"]
    main_tokens = {c["id"]: c["tokens"] for c in payload["categories"]}
    our_tokens = {c.id: c.tokens for c in ours.categories}
    for category in ("conversation", "rules", "memory"):
        assert our_tokens.get(category) == main_tokens.get(category), category
    parts = theirs["parts"]
    on_main = categories(parts["stable"], parts["context"], parts["volatile"], theirs["memory"], theirs["tools"], [])
    for category in ("system_prompt", "tool_definitions", "skills", "mcp", "subagent_definitions"):
        assert on_main[category] == main_tokens.get(category, 0), category
