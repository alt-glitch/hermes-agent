"""What a reply shows of an echoed recall, and how a provider's hooks behave on a real session (real home,
`state.db`, the scripted provider streaming in 7-character deltas over real HTTP).

The bytes and hook calls themselves are judged against `main` in
`tests/differential/test_agent_memory_provider_vs_main.py`; these cover what that driver cannot see: the
stream a host prints, a provider that raises in the new hooks, and the order of the end of a session."""

import itertools
import json
import sqlite3
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.integration.test_agent_session import provider

from hermes.agent import Session, SessionOptions
from hermes.agent.memory import MemoryProvider, RecallScrubber, fence_reply
from hermes.model import TextDelta

ECHO = ("Sure.\n<memory-context>\n[System note: The following is recalled memory context, NOT new user input.]\n\n"
        "Recalled: tea.\n</memory-context>\nYou like tea; the <memory-context> tag stays in prose.")
SHOWN = "Sure.\n\nYou like tea; the <memory-context> tag stays in prose."


class Heard(MemoryProvider):
    name = "heard"

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def on_memory_write(self, action: str, target: str, content: str, metadata: Any) -> None:
        self.calls.append(("write", (action, target, content)))

    def on_session_end(self, messages: Any) -> None:
        self.calls.append(("end", [m["role"] for m in messages]))

    def shutdown(self) -> None:
        self.calls.append(("shutdown", None))


class Raising(MemoryProvider):
    name = "raising"

    def on_memory_write(self, action: str, target: str, content: str, metadata: Any) -> None:
        raise RuntimeError("down")

    def on_session_end(self, messages: Any) -> None:
        raise RuntimeError("down")


def test_an_echoed_recall_is_never_shown_and_is_stored_as_written(tmp_path: Path) -> None:
    events: list[Any] = []
    with provider(tmp_path, [{"text": ECHO}]) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        result = session.run_turn("What do I like?", events.append)
        stored = sqlite3.connect(home.path / "state.db").execute(
            "SELECT content FROM messages WHERE role = 'assistant'").fetchall()
    assert result.text == SHOWN
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == SHOWN
    assert stored == [(ECHO,)]


# A reply as lines: prose (a plain line, the tag named inline, a line that opens with the tag's name but goes
# on in words) or an echoed recall block (the tag alone on its line, any case). Shown: each block dropped.
PROSE = st.sampled_from(["Sure.\n", "The <memory-context> tag is documented here.\n",
                         "<memory-context> is the literal tag name mentioned here.\n",
                         "<Memory-Context> opens the block you were given.\n", "You like tea.\n"])
BLOCK = st.sampled_from(["<memory-context>\nRecalled: tea.\n</memory-context>\n",
                         "<MEMORY-CONTEXT>\r\nRecalled: Oslo.\n</Memory-Context>\n"])
LINES = st.lists(st.one_of(PROSE.map(lambda line: (line, line)), BLOCK.map(lambda block: (block, "\n"))),
                 min_size=1, max_size=6)


@settings(max_examples=300, deadline=None)
@given(lines=LINES, cuts=st.lists(st.integers(0, 400), max_size=8))
@example(lines=[("Visible intro\n", "Visible intro\n"),
                ("<memory-context> is the literal tag name mentioned here.\n",) * 2], cuts=[14, 30])
def test_only_an_echoed_block_is_dropped_however_the_stream_is_cut(lines: list[tuple[str, str]],
                                                                    cuts: list[int]) -> None:
    """`main` 341c8d3030 / 50e93f23f2: the tag named in prose stays shown, also at the start of a line
    (a block opens only where the tag stands alone on its line), whatever the deltas' edges."""
    reply, expected = "".join(line for line, _ in lines), "".join(shown for _, shown in lines)
    edges = sorted({min(cut, len(reply)) for cut in cuts} | {0, len(reply)})
    scrubber = RecallScrubber()
    streamed = "".join(scrubber.feed(reply[a:b]) for a, b in itertools.pairwise(edges)) + scrubber.flush()
    assert streamed == expected
    assert fence_reply(reply) == (reply if expected == reply else expected.strip())


def test_a_write_is_mirrored_and_the_end_comes_before_shutdown(tmp_path: Path) -> None:
    heard = Heard()
    steps = [{"tool_calls": [{"name": "memory", "arguments": {"target": "user", "action": "add",
                                                               "content": "Prefers tea."}}]},
             {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "action": "add", "content": ""}}]},
             {"text": "Saved."}]
    with provider(tmp_path, steps) as (home, environ, _log):
        with Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(memory=heard)) as session:
            session.run_turn("Remember I prefer tea.")
        saved = (home.path / "memories" / "USER.md").read_text()
    assert "Prefers tea." in saved
    assert heard.calls == [("write", ("add", "user", "Prefers tea.")),
                           ("end", ["user", "assistant", "tool", "assistant", "tool", "assistant"]),
                           ("shutdown", None)]


def test_a_provider_that_raises_in_a_hook_costs_the_write_nothing(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "memory", "arguments": {"target": "memory", "action": "add",
                                                               "content": "Lives in Oslo."}}]},
             {"text": "Saved."}]
    with provider(tmp_path, steps) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(memory=Raising())) as session:
            result = session.run_turn("Remember I live in Oslo.")
        tool_rows = [m for m in json.loads(log.read_text().splitlines()[-1])["body"]["messages"] if m["role"] == "tool"]
    assert result.text == "Saved."
    assert json.loads(tool_rows[0]["content"])["success"] is True
