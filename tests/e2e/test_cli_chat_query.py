"""`hermes chat -q` without a terminal, `-Q`, and `--resume` / `--continue`, through the real process
with `fake_provider.py` as the model: what is printed, the exit code, and what is sent."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.e2e import fake_provider

NEW = Path(sys.executable).parent / "hermes"
SID = re.compile(r"local-[0-9a-f]{64}")  # main's chat sessions


class World:
    def __init__(self, root: Path) -> None:
        self.home, self.work, self.log = root / "home", root / "work", root / "requests.jsonl"
        self.home.mkdir()
        self.work.mkdir()

        self.steps: list[dict] = []
        self.server = fake_provider.serve(self.steps, self.log)

    def run(self, steps: list[dict], *argv: str) -> subprocess.CompletedProcess[str]:
        self.steps.extend(steps)
        return self.run_at(self.server.server_port, *argv)

    def run_at(self, port: int, *argv: str) -> subprocess.CompletedProcess[str]:
        (self.home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n")
        (self.home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON"))}
        env.update(HERMES_HOME=str(self.home), NO_COLOR="1", TERM="dumb", COLUMNS="100", TZ="UTC",
                   HERMES_NO_UPDATE_CHECK="1")
        return subprocess.run([str(NEW), *argv], env=env, cwd=self.work, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)

    def requests(self) -> list[dict]:
        rows = [json.loads(line) for line in self.log.read_text().split("\n") if line] if self.log.exists() else []
        return [r["body"] for r in rows if r["path"].endswith("/chat/completions") and r["body"].get("tools")]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    """A restart changes the CLI process, while the configured provider keeps its address."""
    session = World(tmp_path)
    try:
        yield session
    finally:
        session.server.shutdown()
        session.server.server_close()


TOOL_TURN = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}}]},
             {"text": "The tool printed hello-from-tool."}]


def test_query_prints_main_layout(world: World) -> None:
    done = world.run(TOOL_TURN, "chat", "-q", "Run echo.")
    assert done.returncode == 0, done.stderr
    text = re.sub(r"Duration: +\d+s", "Duration:       0s", SID.sub("SID", done.stdout))
    assert text == (
        "Query: Run echo.\n💻 $ echo hello-from-tool\n\n" + "─" * 40 + "\n☤ Hermes\nThe tool printed hello-from-tool.\n"
        + "─" * 40 + "\n\nResume this session with:\n  hermes --resume SID\n\nSession:        SID\n"
        "Duration:       0s\nMessages:       4 (1 user, 2 tool calls)\n")
    tools = [tool["function"]["name"] for tool in world.requests()[0]["tools"]]
    assert "clarify" not in tools  # nobody can answer a question in a one-query run


def test_resume_continues_the_same_conversation(world: World) -> None:
    first = world.run([{"text": "First."}], "chat", "-q", "One")
    match = SID.search(first.stdout)
    assert match is not None, first.stderr
    sid = match.group(0)
    again = world.run([{"text": "Second."}], "chat", "-q", "Two", "--resume", sid)
    assert again.returncode == 0, again.stderr
    assert f"hermes --resume {sid}" in again.stdout
    assert "Messages:       4 (2 user, 0 tool calls)" in again.stdout
    one, two = world.requests()
    assert two["messages"][:len(one["messages"])] == one["messages"]  # the cached prefix holds
    assert two["tools"] == one["tools"]
    latest = world.run([{"text": "Third."}], "chat", "-q", "Three", "--continue")
    assert f"hermes --resume {sid}" in latest.stdout


def test_quiet_prints_only_the_reply(world: World) -> None:
    done = world.run([{"text": "Just this."}], "chat", "-Q", "-q", "Hi")
    assert (done.returncode, done.stdout) == (0, "Just this.\n")
    assert SID.fullmatch(done.stderr.strip().removeprefix("session_id: "))


@pytest.mark.parametrize("flags", [(), ("-Q",), ("--format", "stream-json")])
def test_changed_endpoint_never_receives_history_or_a_new_prompt(world: World, flags: tuple[str, ...]) -> None:
    first = world.run([{"text": "First."}], "chat", "-q", "One")
    match = SID.search(first.stdout)
    assert match is not None
    before = world.log.read_bytes()
    log = world.log.with_name("other.jsonl")
    other = fake_provider.serve([], log)
    try:
        assert other.server_port != world.server.server_port
        resumed = world.run_at(other.server_port, "chat", "-q", "Two", "--resume", match.group(), *flags)
        assert resumed.returncode == 1
        message = "This chat's endpoint changed. Select a model to continue."
        assert "Traceback" not in resumed.stderr + resumed.stdout
        if "stream-json" in flags:
            result = json.loads(resumed.stdout.splitlines()[-1])
            assert (result["type"], result["exit_code"], result["error"]) == ("result", 1, message)
        else:
            assert resumed.stderr.strip() == f"hermes: {message}"
        assert not log.exists()
        assert world.log.read_bytes() == before
    finally:
        other.shutdown()
        other.server_close()
    again = world.run([{"text": "Back."}], "chat", "-Q", "-q", "Three", "--resume", match.group())
    assert (again.returncode, again.stdout) == (0, "Back.\n")
    assert [m["content"] for m in world.requests()[-1]["messages"] if m["role"] == "user"] == ["One", "Three"]


def test_a_missing_session_is_named(world: World) -> None:
    done = world.run([{"text": "unused"}], "chat", "-q", "Again", "--resume", "nope")
    assert done.returncode == 1
    assert done.stdout == ("Query: Again\nSession not found: nope\n"
                           "Use a session ID from a previous CLI run (hermes sessions list).\n\nGoodbye! ☤\n")
    assert world.requests() == []
    assert not (world.home / "state.db").exists()


def test_a_resumed_session_is_announced_with_its_title(world: World) -> None:
    """`↻ Resumed session ID "title" (...)`: on a real home every resumed session has a stored title and
    `main` shows it; this build left it out."""
    first = world.run([{"text": "First."}], "chat", "-q", "One")
    match = SID.search(first.stdout)
    assert match is not None, first.stderr
    sid = match.group(0)
    named = world.run([], "sessions", "rename", sid, "Invented title")
    assert named.returncode == 0, named.stderr
    again = world.run([{"text": "Second."}], "chat", "-Q", "-q", "Two", "--resume", sid)
    assert again.returncode == 0, again.stderr
    assert f'↻ Resumed session {sid} "Invented title" (1 user message, 2 total messages)' in again.stderr


@pytest.mark.parametrize(("value", "quiet"), [(1, False), (1, True), (0, False), (-1, False)])
def test_max_turns_controls_the_summary_request(world: World, value: int, quiet: bool) -> None:
    extra = ["-Q"] if quiet else []
    done = world.run(TOOL_TURN, "chat", "-q", "Run echo.", "--max-turns", str(value), *extra)
    assert done.returncode == (1 if value == 1 else 0), (done.stdout, done.stderr)
    assert "The tool printed hello-from-tool." in done.stdout, done.stderr
    first, last = world.requests()
    assert first["messages"][-1]["role"] == "user"
    messages = last["messages"]
    assert ("maximum number of tool-calling iterations" in str(messages)) == (value == 1)
