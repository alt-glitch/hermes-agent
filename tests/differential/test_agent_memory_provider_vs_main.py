"""An external memory provider changes what the model is sent as it does in `main`.

The same provider (a fixed recall, a prompt block, one tool, every hook call logged) runs as a user
plugin in `main` (`$HERMES_HOME/plugins/testmem/`, `memory.provider: testmem`, `hermes -z`) and as
`SessionOptions.memory` in this tree's one-shot (`hermes.agent.oneshot.run`, what `hermes -z` runs).
Compared: every request (the prompt with the provider's block, tools[] with its tool, the recall fenced
onto the user's message), the printed reply, and the hooks the provider heard with their arguments.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended
from tests.e2e import fake_provider

from hermes.agent import SessionOptions
from hermes.agent.memory import MemoryProvider
from hermes.agent.oneshot import run as run_oneshot
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

RECALL = "Recalled: the user prefers tea.\n- likes green tea\n- likes green tea"
BLOCK = "## Test memory\nRecall is on for this user."
TOOL = {"name": "recall_search", "description": "Search recalled memory.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}
PLUGIN = f'''
import json, os
from agent.memory_provider import MemoryProvider

def _log(hook, **kw):
    with open(os.path.join(os.environ["HERMES_HOME"], "testmem.jsonl"), "a") as f:
        f.write(json.dumps({{"hook": hook, **kw}}) + "\\n")

class RecordingMemory(MemoryProvider):
    @property
    def name(self):
        return "testmem"
    def is_available(self):
        return True
    def initialize(self, session_id, **kwargs):
        _log("initialize")
    def system_prompt_block(self):
        return {BLOCK!r}
    def prefetch(self, query, *, session_id=""):
        _log("prefetch", query=query)
        return {RECALL!r}
    def queue_prefetch(self, query, *, session_id=""):
        _log("queue_prefetch", query=query)
    def sync_turn(self, user_content, assistant_content, *, session_id="", **kwargs):
        _log("sync_turn", user=user_content, assistant=assistant_content)
    def on_turn_start(self, turn_number, message, **kwargs):
        _log("on_turn_start", turn=turn_number, message=message)
    def get_tool_schemas(self):
        return [{TOOL!r}]
    def handle_tool_call(self, tool_name, args, **kwargs):
        _log("handle_tool_call", tool=tool_name, query=args.get("query"))
        return json.dumps({{"results": ["tea"]}})
'''


class RecordingMemory(MemoryProvider):
    """The plugin above, in this tree's shape."""

    name = "testmem"

    def __init__(self, log: Path) -> None:
        self.log = log

    def _log(self, hook: str, **kw: Any) -> None:
        with self.log.open("a") as f:
            f.write(json.dumps({"hook": hook, **kw}) + "\n")

    def initialize(self, session_id: str, **kwargs: Any) -> None:
        self._log("initialize")

    def system_prompt_block(self) -> str:
        return BLOCK

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        self._log("prefetch", query=query)
        return RECALL

    def queue_prefetch(self, query: str, *, session_id: str = "") -> None:
        self._log("queue_prefetch", query=query)

    def sync_turn(self, user: str, assistant: str, *, session_id: str = "") -> None:
        self._log("sync_turn", user=user, assistant=assistant)

    def on_turn_start(self, turn: int, message: str, **kwargs: Any) -> None:
        self._log("on_turn_start", turn=turn, message=message)

    def tool_schemas(self) -> list[dict[str, Any]]:
        return [TOOL]

    def handle_tool_call(self, name: str, args: Any, **kwargs: Any) -> str:
        self._log("handle_tool_call", tool=name, query=args.get("query"))
        return json.dumps({"results": ["tea"]})


ASK = {"tool_calls": [{"name": "recall_search", "arguments": {"query": "drinks"}}]}
CASES: dict[str, tuple[str, list[dict[str, Any]], str]] = {
    "recall_and_tool": ("What do I like to drink?", [ASK, {"text": "You like tea."}], ""),
    "trivial": ("hi", [{"text": "Hello!"}], ""),
    "memory_toolset_off": ("What do I like to drink?", [{"text": "No idea."}],
                           "agent:\n  disabled_toolsets: [memory]\n"),
}


def converse(side: str, root: Path, case: str) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    prompt, steps, config = CASES[case]
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    if side == "main":
        def prepare(work_dir: Path) -> None:
            plugin = work_dir.parent / "home" / "plugins" / "testmem"
            plugin.mkdir(parents=True)
            (plugin / "__init__.py").write_text(PLUGIN)
            (plugin / "plugin.yaml").write_text("name: testmem\ndescription: test memory\n")

        _code, out, bodies = oneshot.invoke("main", root, prompt, steps, "memory:\n  provider: testmem\n" + config,
                                            prepare)
    else:
        home.mkdir(parents=True)
        work.mkdir(parents=True)
        server = fake_provider.serve(steps, log, "Fake title", measured=True)
        port = server.server_address[1]
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{port}/v1\nmemory:\n  provider: testmem\n"
                                          + config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1", TERM="dumb")
        stdout = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout):
                run_oneshot(prompt, Home.at(home), SessionOptions(memory=RecordingMemory(home / "testmem.jsonl")),
                            environ=env, cwd=work)
        finally:
            server.shutdown()
            server.server_close()
        out = stdout.getvalue()
        raw = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
        bodies = [_clean(b, work, home, port) for b in raw if "messages" in b]
    hooks = home / "testmem.jsonl"
    heard = [json.loads(line) for line in hooks.read_text().splitlines()] if hooks.exists() else []
    return out, bodies, heard


def _clean(body: Any, work: Path, home: Path, port: int) -> Any:
    text = json.dumps(body)
    for raw, token in ((str(work), "$WORK"), (str(home), "$HERMES_HOME"), (f"127.0.0.1:{port}", "$PORT")):
        text = text.replace(raw, token)
    return json.loads(text)


def _block_neighbourhood(system: str) -> str:
    at = system.find(BLOCK)
    return system[max(0, at - 120):at + len(BLOCK) + 40] if at >= 0 else ""


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_memory_provider_changes_the_requests_as_in_main(tmp_path: Path, case: str) -> None:
    their_out, theirs, their_hooks = converse("main", tmp_path, case)
    our_out, ours, our_hooks = converse("ours", tmp_path, case)
    assert our_out == their_out
    assert [b["messages"][1:] for b in ours] == as_intended([b["messages"][1:] for b in theirs])
    assert [b.get("tools") for b in ours] == [b.get("tools") for b in theirs]
    assert [_block_neighbourhood(b["messages"][0]["content"]) for b in ours] == \
        [_block_neighbourhood(b["messages"][0]["content"]) for b in theirs]
    assert our_hooks == their_hooks
