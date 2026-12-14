"""Live checks of the conversation loop against OpenRouter: what a scripted provider cannot prove (real
streams, real parallel calls, real reasoning, a real overflow, a real compaction). Opt-in: they run only with
`HERMES_LIVE=1` and the operator's key file present, never in the default run. The key is read from the file
into the session's environment mapping at the moment of use (never `os.environ`, never printed or stored); what
each run observed (event order, usage timing, id shapes, no key) is written under `HERMES_LIVE_EVIDENCE`.

Run: `HERMES_LIVE=1 HERMES_LIVE_EVIDENCE=<dir> agent.sh .venv/bin/pytest tests/integration/test_agent_live.py`.
"""

import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from hermes.agent import (
    Compacted,
    EndReason,
    Event,
    ReasoningDelta,
    Session,
    SessionOptions,
    TextDelta,
    ToolFinished,
    ToolStarted,
    UsageReported,
)
from hermes.core.home import Home
from hermes.model.cancel import Stop

KEY_FILE = Path("/home/dev/workspaces/_refs/secrets/openrouter.env")
pytestmark = pytest.mark.skipif(os.environ.get("HERMES_LIVE") != "1" or not KEY_FILE.exists(),
                                reason="live: set HERMES_LIVE=1 with the operator's key file present")

CHEAP = "deepseek/deepseek-v4.1-flash"         # tools, reasoning, 1M window, $0.05/M in
SMALL = "rekaai/reka-edge"                      # a 16K window, tools
NO_REVIEW = "auxiliary:\n  background_review:\n    enabled: false\n"


def _key() -> str:
    for line in KEY_FILE.read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "OPENROUTER_API_KEY":
            return value.strip().strip("'\"")
    raise RuntimeError("no OPENROUTER_API_KEY line in the key file")


@contextmanager
def live(tmp_path: Path, model: str, config: str = "") -> Iterator[tuple[Home, dict[str, str], Path]]:
    home_dir, work = tmp_path / "home", tmp_path / "work"
    home_dir.mkdir()
    work.mkdir()
    (home_dir / "config.yaml").write_text(f"model:\n  provider: openrouter\n  default: {model}\n" + NO_REVIEW + config)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir), "TZ": "UTC",
               "OPENROUTER_API_KEY": _key()}
    try:
        yield Home.at(home_dir), environ, work
    finally:
        key = environ.pop("OPENROUTER_API_KEY")
        for path in home_dir.rglob("*"):
            if path.is_file() and key.encode() in path.read_bytes():
                raise AssertionError(f"the key was written to {path}")


class Recorder:
    """Every event of a turn, in order, as plain data (the evidence of what the real stream does)."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.at: list[float] = []

    def __call__(self, event: Event) -> None:
        self.events.append(event)
        self.at.append(time.monotonic())

    def kinds(self) -> list[str]:
        return [type(e).__name__ for e in self.events]

    def summary(self) -> dict[str, Any]:
        compact: list[str] = []
        for kind in self.kinds():
            if compact and compact[-1].split("x")[0] == kind:
                head, _, count = compact[-1].partition("x")
                compact[-1] = f"{head}x{int(count or 1) + 1}"
            else:
                compact.append(kind)
        deltas = [e.text for e in self.events if isinstance(e, TextDelta)]
        return {"order": compact, "empty_text_deltas": sum(1 for d in deltas if not d),
                "usage": [vars(e.usage) if hasattr(e.usage, "__dict__") else repr(e.usage)
                          for e in self.events if isinstance(e, UsageReported)],
                "tool_call_ids": [e.call.id for e in self.events if isinstance(e, ToolStarted)]}


def evidence(name: str, data: dict[str, Any]) -> None:
    where = os.environ.get("HERMES_LIVE_EVIDENCE")
    if where:
        Path(where).mkdir(parents=True, exist_ok=True)
        (Path(where) / f"{name}.json").write_text(json.dumps(data, indent=2, default=str))


def test_parallel_calls_in_one_reply(tmp_path: Path) -> None:
    with live(tmp_path, CHEAP) as (home, environ, work):
        (work / "a.txt").write_text("alpha=17\n")
        (work / "b.txt").write_text("beta=25\n")
        record = Recorder()
        with Session.open(home, environ=environ, cwd=work, options=SessionOptions(toolsets=("file",))) as session:
            result = session.run_turn("Read a.txt and b.txt with read_file, both calls in one response, then reply "
                                      "with alpha+beta as a number only.", record)
    evidence("parallel", {**record.summary(), "text": result.text, "reason": result.reason.value})
    assert result.reason is EndReason.ANSWER and "42" in result.text
    started = [e for e in record.events if isinstance(e, ToolStarted)]
    finished = [e for e in record.events if isinstance(e, ToolFinished)]
    assert len(started) == len(finished) >= 2 and len({e.call.id for e in started}) == len(started)
    kinds = record.kinds()
    assert kinds[:2] == ["RowStored", "MessageStarted"]   # the user's row, then the first request
    assert kinds[-1] == "TurnEnded" and kinds.count("TurnEnded") == 1


def test_reasoning_is_shown_and_sent_back(tmp_path: Path) -> None:
    with live(tmp_path, CHEAP, "agent:\n  reasoning_effort: low\n") as (home, environ, work):
        record = Recorder()
        with Session.open(home, environ=environ, cwd=work, options=SessionOptions(toolsets=())) as session:
            first = session.run_turn("What is 17*23? Think it through, then answer with the number only.", record)
            second = session.run_turn("Add 1 to that. Number only.")
            rows = session.transcript.wire()
            session_id = session.id
        with sqlite3.connect(home.path / "state.db") as db:
            stored = db.execute("SELECT reasoning, reasoning_content, reasoning_details FROM messages"
                                " WHERE session_id = ? AND role = 'assistant' ORDER BY id", (session_id,)).fetchall()
    reasoning = "".join(e.text for e in record.events if isinstance(e, ReasoningDelta))
    evidence("reasoning", {**record.summary(), "reasoning_chars": len(reasoning), "first": first.text,
                           "second": second.text, "stored": [[bool(c) for c in row] for row in stored],
                           "wire_keys": [sorted(r) for r in rows if r.get("role") == "assistant"]})
    assert "391" in first.text and "392" in second.text
    assert reasoning, "the model's reasoning never reached the sink"
    assert any(any(row) for row in stored), "the reasoning was not stored"


def test_an_interrupt_mid_stream_stops_at_once_and_the_next_turn_works(tmp_path: Path) -> None:
    with live(tmp_path, CHEAP) as (home, environ, work), \
            Session.open(home, environ=environ, cwd=work, options=SessionOptions(toolsets=())) as session:
        record, cut = Recorder(), []

        def sink(event: Event) -> None:
            record(event)
            if isinstance(event, TextDelta) and event.text and not cut:
                cut.append(time.monotonic())
                threading.Thread(target=lambda: session.interrupt(Stop("user stop"))).start()

        result = session.run_turn("Write a 600-word story about a lighthouse keeper.", sink)
        ended = time.monotonic()
        after = session.run_turn("Say only: ready")
    evidence("interrupt", {**record.summary(), "stopped_after_s": round(ended - cut[0], 3) if cut else None,
                           "reason": result.reason.value, "after": after.text})
    assert result.reason is EndReason.INTERRUPTED and cut and ended - cut[0] < 3.0
    assert after.reason is EndReason.ANSWER and "ready" in after.text.lower()


def test_two_children_each_answer_their_task(tmp_path: Path) -> None:
    with live(tmp_path, CHEAP) as (home, environ, work):
        record = Recorder()
        options = SessionOptions(source="oneshot", oneshot=True, toolsets=("delegation",))
        with Session.open(home, environ=environ, cwd=work, options=options) as session:
            result = session.run_turn(
                "Call delegate_task once with two tasks: task 1 goal 'Reply with the word APPLE only', task 2 goal "
                "'Reply with the word PEAR only'. Then tell me both words the children replied.", record)
    evidence("delegation", {**record.summary(), "text": result.text, "reason": result.reason.value})
    assert result.reason is EndReason.ANSWER
    assert "APPLE" in result.text.upper() and "PEAR" in result.text.upper()


def test_a_long_conversation_compacts_and_remembers(tmp_path: Path) -> None:
    config = "model:\n  context_length: 24000\ncompression:\n  threshold: 0.5\n"
    filler = "Background notes (no question here): " + " ".join(f"item {i} is routine." for i in range(700))
    with live(tmp_path, CHEAP, "") as (home, environ, work):
        (home.path / "config.yaml").write_text((home.path / "config.yaml").read_text().replace(
            f"  default: {CHEAP}\n", f"  default: {CHEAP}\n  context_length: 24000\n") + config.split("\n", 2)[2])
        record = Recorder()
        with Session.open(home, environ=environ, cwd=work, options=SessionOptions(toolsets=())) as session:
            session.run_turn("Remember this: the vault code is 7319. Reply OK.", record)
            for round_ in range(6):
                session.run_turn(f"{filler} (part {round_}) Reply OK.", record)
                if any(isinstance(e, Compacted) for e in record.events):
                    break
            answer = session.run_turn("What is the vault code? Number only.", record)
    compactions = [e for e in record.events if isinstance(e, Compacted)]
    evidence("compaction", {"compactions": [repr(c) for c in compactions], "answer": answer.text,
                            "usage": record.summary()["usage"][-3:]})
    assert compactions, "no compaction happened"
    assert "7319" in answer.text


def test_a_context_overflow_from_the_provider(tmp_path: Path) -> None:
    """A 16K-window model told the window is 1M (so nothing compacts first): the provider's own overflow
    error reaches the error ladder, which compacts and asks again or ends with `main`'s words."""
    config = "  context_length: 1000000\n"
    with live(tmp_path, SMALL) as (home, environ, work):
        text = (home.path / "config.yaml").read_text().replace(f"  default: {SMALL}\n", f"  default: {SMALL}\n{config}")
        (home.path / "config.yaml").write_text(text)
        record = Recorder()
        with Session.open(home, environ=environ, cwd=work, options=SessionOptions(toolsets=())) as session:
            big = "Notes: " + " ".join(f"line {i} says nothing in particular." for i in range(3000))
            result = session.run_turn(big + "\nReply OK.", record)
    evidence("overflow", {**record.summary(), "reason": result.reason.value, "error": result.error,
                          "notice": result.notice, "text": result.text[:200],
                          "failure": repr(result.failure)})
    assert result.reason in (EndReason.ANSWER, EndReason.MODEL_ERROR)
    assert result.failure is None or "context" in (result.failure.reason.value + result.notice).lower()
