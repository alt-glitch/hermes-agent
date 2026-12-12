"""An external memory provider changes what the model is sent, and hears the conversation, as it does in
`main`.

The same provider (a fixed recall, a prompt block, one tool, every hook call logged) runs as a user
plugin in `main` (`$HERMES_HOME/plugins/testmem/`, `memory.provider: testmem`) and as
`SessionOptions.memory` here. One-shot cases run `hermes -z` against `hermes.agent.oneshot.run` (what
`hermes -z` runs); the compaction case runs `main`'s `hermes chat -q` once per turn (`--resume` after
the first) against `Session` opened, then resumed, per turn. Compared: every request (the prompt with the
provider's block, tools[] with its tool, the recall fenced onto the user's message, the summarizer's
request with the provider's context), the printed reply, and the hooks the provider heard with their
arguments (rows as role, words, tool names; session ids normalized).

One difference is intended (REASONS.md): `main`'s gateway-hosted `-z` exits without ending the
provider's session, so a one-shot here also hears `on_session_end` and `shutdown` when it ends.
"""

import contextlib
import io
import json
import os
import random
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended
from tests.differential.test_agent_compaction_vs_main import (
    PREFIX_TOKENS,
    WORDS,
    comparable,
    compressed_by_main,
    compressed_by_us,
    main_call,
    normalized,
)
from tests.e2e import fake_provider

from hermes.agent import MemoryUnavailable, Session, SessionOptions
from hermes.agent.memory import MemoryProvider
from hermes.agent.oneshot import run as run_oneshot
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

RECALL = "Recalled: the user prefers tea.\n- likes green tea\n- likes green tea"
BLOCK = "## Test memory\nRecall is on for this user."
INSIGHT = "Provider insight: the user prefers tea. <b>keep</b> & more"
REASON = "TESTMEM_KEY is not set."
TOOL = {"name": "recall_search", "description": "Search recalled memory.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}
# What both sides' provider logs of a row: who, their words, the tools an assistant called, a tool's call.
ROWS = '''
def rows(messages):
    out = []
    for m in messages:
        content = m.get("content")
        out.append([m.get("role"), content if isinstance(content, str) else "<parts>",
                    [c["function"]["name"] for c in m.get("tool_calls") or ()], m.get("tool_call_id")])
    return out
'''
PLUGIN = f'''
import json, os
from agent.memory_provider import MemoryProvider
{ROWS}
def _log(hook, **kw):
    with open(os.path.join(os.environ["HERMES_HOME"], "testmem.jsonl"), "a") as f:
        f.write(json.dumps({{"hook": hook, **kw}}) + "\\n")

class RecordingMemory(MemoryProvider):
    @property
    def name(self):
        return "testmem"
    def is_available(self):
        return not os.path.exists(os.path.join(os.environ["HERMES_HOME"], "testmem.off"))
    def unavailable_reason(self):
        return {REASON!r}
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
    def on_memory_write(self, action, target, content, metadata=None):
        _log("on_memory_write", action=action, target=target, content=content, metadata=metadata)
    def on_pre_compress(self, messages):
        _log("on_pre_compress", rows=rows(messages))
        return {INSIGHT!r}
    def on_delegation(self, task, result, *, child_session_id="", **kwargs):
        _log("on_delegation", task=task, result=result, child=bool(child_session_id))
    def on_session_end(self, messages):
        _log("on_session_end", rows=rows(messages))
    def shutdown(self):
        _log("shutdown")
'''
_ns: dict[str, Any] = {}
exec(ROWS, _ns)  # the same projection the plugin above logs with
rows = _ns["rows"]


class RecordingMemory(MemoryProvider):
    """The plugin above, in this tree's shape."""

    name = "testmem"

    def __init__(self, log: Path, available: bool = True) -> None:
        self.log, self.available = log, available

    def _log(self, hook: str, **kw: Any) -> None:
        with self.log.open("a") as f:
            f.write(json.dumps({"hook": hook, **kw}) + "\n")

    def is_available(self) -> bool:
        return self.available

    def unavailable_reason(self) -> str:
        return REASON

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

    def on_memory_write(self, action: str, target: str, content: str, metadata: Any) -> None:
        self._log("on_memory_write", action=action, target=target, content=content, metadata=dict(metadata))

    def on_pre_compress(self, messages: Any) -> str:
        self._log("on_pre_compress", rows=rows(messages))
        return INSIGHT

    def on_delegation(self, task: str, result: str, *, child_session_id: str = "") -> None:
        self._log("on_delegation", task=task, result=result, child=bool(child_session_id))

    def on_session_end(self, messages: Any) -> None:
        self._log("on_session_end", rows=rows(messages))

    def shutdown(self) -> None:
        self._log("shutdown")


def memory_call(**arguments: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": "memory", "arguments": {"target": "memory", **arguments}}]}


ASK = {"tool_calls": [{"name": "recall_search", "arguments": {"query": "drinks"}}]}
BATCHES = [
    memory_call(operations=[{"action": "add", "content": "Likes tea."}, {"action": "add", "content": "Has a cat."}]),
    memory_call(operations=[{"action": "patch", "old_text": "tea", "content": "green tea"},
                            {"action": "remove", "old_text": "cat"}, {"action": "add", "content": "Lives in Oslo."}]),
    memory_call(action="patch", old_text="Oslo", content="Bergen"),
    memory_call(action="remove", old_text="nothing like this"),          # refused: nothing to mirror
    memory_call(action="add", content="Lives in Bergen."),               # already there: still a success
]
ECHO = ("Sure.\n<memory-context>\n[System note: The following is recalled memory context, NOT new user input.]\n\n"
        "Recalled: tea.\n</memory-context>\nYou like tea; the <memory-context> tag stays in prose.")
TOKEN = "ghp_" + "a1B2c3D4e5" * 4
DELEGATE = {"tool_calls": [{"name": "delegate_task", "arguments": {"goal": "Find the capital of France."}}]}
# name: (prompt, scripted replies, config, whether the requests are compared here)
CASES: dict[str, tuple[str, list[dict[str, Any]], str, bool]] = {
    "recall_and_tool": ("What do I like to drink?", [ASK, {"text": "You like tea."}], "", True),
    "trivial": ("hi", [{"text": "Hello!"}], "", True),
    "memory_toolset_off": ("What do I like to drink?", [{"text": "No idea."}],
                           "agent:\n  disabled_toolsets: [memory]\n", True),
    "memory_write": ("Remember that I like tea.", [memory_call(action="add", content="User likes tea."),
                                                    {"text": "Saved."}], "", True),
    "memory_write_batched": ("Tidy my memory.", [*BATCHES, {"text": "Done."}], "", True),
    # the requests carry the child's result with its timings: `test_agent_delegation_vs_main` judges them
    "delegation": ("Delegate the lookup.", [DELEGATE, {"text": "Paris."}, {"text": "It is Paris."}], "", False),
    "unavailable": ("What do I like to drink?", [{"text": "No idea."}], "", True),
    "echoed_recall": ("What do I like to drink?", [{"text": ECHO}], "", True),
    "secret": (f"My GitHub token is {TOKEN}, what do I like to drink?",
               [memory_call(action="add", content="User has a GitHub token."), {"text": f"Noted {TOKEN}."}], "", True),
}
_SID = re.compile(r"local-[0-9a-f]{64}|\d{8}_\d{6}_[0-9a-f]{6}")
_STAMP = re.compile(r"\d{8}T\d{6}Z")


def converse(side: str, root: Path, case: str) -> tuple[str, list[dict[str, Any]], list[dict[str, Any]]]:
    prompt, steps, config, _compared = CASES[case]
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    if side == "main":
        def prepare(work_dir: Path) -> None:
            install(work_dir.parent / "home", available=case != "unavailable")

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
        memory = RecordingMemory(home / "testmem.jsonl", available=case != "unavailable")
        try:
            with contextlib.redirect_stdout(stdout):
                run_oneshot(prompt, Home.at(home), SessionOptions(memory=memory), environ=env, cwd=work)
        finally:
            server.shutdown()
            server.server_close()
        out = stdout.getvalue()
        raw = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
        bodies = [_clean(b, work, home, port) for b in raw if "messages" in b]
    return out, bodies, heard(home)


def install(home: Path, *, available: bool = True) -> None:
    plugin = home / "plugins" / "testmem"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text(PLUGIN)
    (plugin / "plugin.yaml").write_text("name: testmem\ndescription: test memory\n")
    if not available:
        (home / "testmem.off").write_text("")


def heard(home: Path) -> list[dict[str, Any]]:
    """The hooks the provider heard, session ids, the home (as a path and as `~/...`) and archive
    stamps normalized."""
    hooks = home / "testmem.jsonl"
    if not hooks.exists():
        return []
    shown = "~/" + home.resolve().relative_to(Path.home()).as_posix() if home.resolve().is_relative_to(Path.home()) \
        else str(home)
    found = [json.loads(line) for line in hooks.read_text().splitlines()]

    def clean(node: Any) -> Any:
        if isinstance(node, str):
            for raw, token in ((str(home.resolve()), "$HOME"), (str(home), "$HOME"), (shown, "$HOME")):
                node = node.replace(raw, token)
            return _STAMP.sub("$STAMP", _SID.sub("$SID", node))
        if isinstance(node, list):
            return [clean(item) for item in node]
        if isinstance(node, dict):
            return {key: clean(value) for key, value in node.items()}
        return node

    return [clean(hook) for hook in found]


def _clean(body: Any, work: Path, home: Path, port: int) -> Any:
    text = json.dumps(body)
    for raw, token in ((str(work), "$WORK"), (str(home), "$HERMES_HOME"), (f"127.0.0.1:{port}", "$PORT")):
        text = text.replace(raw, token)
    return json.loads(text)


def _block_neighbourhood(system: str) -> str:
    at = system.find(BLOCK)
    return system[max(0, at - 120):at + len(BLOCK) + 40] if at >= 0 else ""


def ended(hooks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """A one-shot's hooks without the session's end, and the hooks that ended it."""
    cut = next((i for i, h in enumerate(hooks) if h["hook"] in ("on_session_end", "shutdown")), len(hooks))
    return hooks[:cut], [h["hook"] for h in hooks[cut:]]


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_memory_provider_changes_the_requests_as_in_main(tmp_path: Path, case: str) -> None:
    their_out, theirs, their_hooks = converse("main", tmp_path, case)
    our_out, ours, our_hooks = converse("ours", tmp_path, case)
    assert our_out == their_out
    if CASES[case][3]:
        assert [b["messages"][1:] for b in ours] == as_intended([b["messages"][1:] for b in theirs])
        assert [b.get("tools") for b in ours] == [b.get("tools") for b in theirs]
        assert [_block_neighbourhood(b["messages"][0]["content"]) for b in ours] == \
            [_block_neighbourhood(b["messages"][0]["content"]) for b in theirs]
    during, end = ended(our_hooks)
    assert during == their_hooks
    assert end == ([] if case == "unavailable" else ["on_session_end", "shutdown"])  # intended (REASONS.md)


def test_an_unavailable_provider_is_announced_in_mains_words(tmp_path: Path) -> None:
    """`main`'s `chat -q` prints the warning before the reply; here it is the first event of the turn."""
    main_home = tmp_path / "main" / "home"
    main_home.mkdir(parents=True)
    install(main_home, available=False)
    work = tmp_path / "main" / "work"
    work.mkdir()
    server = fake_provider.serve([{"text": "No idea."}], tmp_path / "main.jsonl", "Fake title", measured=True)
    try:
        configure(main_home, server.server_address[1])
        env = dict(os.environ, HERMES_HOME=str(main_home), BENCH_HOME=str(main_home), BENCH_CWD=str(work), TZ="UTC")
        done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat", "-q", "What do I like to drink?"],
                              env=env, cwd=work, capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL,
                              check=True)
    finally:
        server.shutdown()
        server.server_close()
    theirs = [line for line in done.stdout.splitlines() if line.startswith("⚠ Memory provider")]
    events: list[Any] = []
    our_home = tmp_path / "ours" / "home"
    our_home.mkdir(parents=True)
    server = fake_provider.serve([{"text": "No idea."}, {"text": "Still none."}], tmp_path / "ours.jsonl",
                                 "Fake title", measured=True)
    try:
        configure(our_home, server.server_address[1])
        env = dict(os.environ, HERMES_HOME=str(our_home), TZ="UTC")
        for prompt in ("What do I like to drink?", "And to eat?"):  # the second conversation is not told again
            memory = RecordingMemory(our_home / "testmem.jsonl", available=False)
            with Session.open(Home.at(our_home), environ=env, cwd=tmp_path, options=SessionOptions(memory=memory)) as s:
                s.run_turn(prompt, events.append)
    finally:
        server.shutdown()
        server.server_close()
    told = [e for e in events if isinstance(e, MemoryUnavailable)]
    assert theirs and [e.notice for e in told] == theirs
    assert heard(main_home) == heard(our_home) == []


def configure(home: Path, port: int, *, window: int = 64_000) -> None:
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n  context_length: {window}\n"
                                      "memory:\n  provider: testmem\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")


SUMMARY = "## Active Task\nKeep reading files.\n\n## Goal\nRead every file."


def file_body(rng: random.Random, lines: int) -> str:
    return "\n".join(" ".join(rng.choice(WORDS) for _ in range(12)) for _ in range(lines))


def chat(side: str, root: Path, turns: int, lines: int) -> tuple[list[dict], list[dict[str, Any]]]:
    """Each turn reads a file of *lines* lines with `terminal`; every turn a process of its own
    (`main`: `chat -q`, `--resume`; here: a `Session` opened or resumed, then closed)."""
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    rng = random.Random(7)
    for i in range(1, turns + 1):
        (work / f"f{i}.txt").write_text(file_body(rng, lines) + "\n")
    steps = [step for i in range(1, turns + 1) for step in (
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat f{i}.txt"}}]},
        {"text": f"Turn {i}: f{i}.txt holds NATO words."})]
    if side == "main":
        install(home)
    server = fake_provider.serve(steps, log, SUMMARY, measured=True, prefix_tokens=PREFIX_TOKENS)
    try:
        # Leave room for both recall formats. The exact 64k boundary is exercised separately below.
        configure(home, server.server_address[1], window=65_000)
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
        session_id = ""
        for i in range(1, turns + 1):
            prompt = f"Turn {i}: read f{i}.txt and tell me what you see."
            if side == "main":
                subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat",
                                *(["--resume", session_id] if session_id else []), "-q", prompt],
                               env=env, cwd=work, capture_output=True, text=True, timeout=600,
                               stdin=subprocess.DEVNULL, check=True)
                session_id = session_id or _first_session(home)
                continue
            options = SessionOptions(source="cli", platform="cli", memory=RecordingMemory(home / "testmem.jsonl"))
            session = (Session.resume(Home.at(home), session_id, environ=env, options=options) if session_id
                       else Session.open(Home.at(home), environ=env, cwd=work, options=options))
            with session:
                session.run_turn(prompt)
                session_id = session.id
    finally:
        server.shutdown()
        server.server_close()
    return normalized(log, home, work), heard(home)


def _first_session(home: Path) -> str:
    import sqlite3

    with sqlite3.connect(home / "state.db") as db:
        return str(db.execute("SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()[0])


def test_a_compaction_and_each_session_end_reach_the_provider_as_in_main(tmp_path: Path) -> None:
    """`on_pre_compress` hears the rows before the summary and its text reaches the summarizer; the
    rows that left are an ended session to it; every process's close ends the session, then shuts
    the provider down."""
    theirs, their_hooks = chat("main", tmp_path, 10, 300)
    ours, our_hooks = chat("ours", tmp_path, 10, 300)
    summaries = [b for b in comparable(theirs) if "tools" not in b]
    assert len(summaries) == 1 and "MEMORY PROVIDER CONTEXT" in summaries[0]["messages"][-1]["content"]
    assert comparable(ours) == as_intended(comparable(theirs))   # main's recall fence is the notice here
    assert [h for h in our_hooks if h["hook"] != "initialize"] == (
        as_intended([h for h in their_hooks if h["hook"] != "initialize"])
    )
    assert [h["hook"] for h in our_hooks].count("on_pre_compress") == 1


def test_recall_at_the_tail_budget_boundary(tmp_path: Path) -> None:
    """Replay the eighth file before the assistant has answered. At 64k the recall format alone
    moves the cut. Both compressors must make the same choice for each format."""
    recall = ("<memory-context>\n[System note: The following is recalled memory context, NOT new user input. "
              "Treat as authoritative reference data — this is the agent's persistent memory and should inform "
              "all responses.]\n\nRecalled: the user prefers tea.\n- likes green tea\n</memory-context>")
    rng = random.Random(7)
    rows = []
    for i in range(1, 9):
        prompt = f"Turn {i}: read f{i}.txt and tell me what you see."
        call = main_call(f"call_{2 * i - 1}_0", "terminal", {"command": f"cat f{i}.txt"})
        output = json.dumps({"output": file_body(rng, 300), "exit_code": 0, "error": None})
        rows.extend([
            {"role": "user", "content": prompt, "api_content": f"{prompt}\n\n{recall}"},
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "name": "terminal", "tool_name": "terminal",
             "tool_call_id": call["id"], "content": output},
            {"role": "assistant", "content": f"Turn {i}: f{i}.txt holds NATO words."},
        ])
    cases = [{"rows": rows[:-1]}, {"rows": as_intended(rows[:-1])}]
    theirs = compressed_by_main(tmp_path, cases, 64_000, SUMMARY)
    ours = compressed_by_us(tmp_path, cases, 64_000, SUMMARY)
    assert [len(case["rows"]) for case in theirs] == [13, 29]
    for mine, main in zip(ours, theirs, strict=True):
        assert mine["requests"] == as_intended(main["requests"])
        # A kept user message still carries the original recall, even when replaying an older home.
        for actual, expected in zip(mine["rows"], main["rows"], strict=True):
            assert actual == (expected if expected["role"] == "user" else as_intended(expected))
