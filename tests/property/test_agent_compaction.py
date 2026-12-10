"""AC10 and AC11: compaction keeps every request valid, never grows the context, and never fires
twice on one reading.

Drives a real `Session` (real home, `state.db`, `read_file`, HTTP to the scripted provider, which
reports usage from the request's size) through generated conversations: turns of zero to three
rounds of one to three parallel reads of small, medium and large files, each turn ending in text,
under a trigger low enough that compaction runs, sometimes several times.

- AC10 (compression produces an invalid or lossy transcript): on every request each call is
  answered by its own results in the run right after it, no result stands alone, a round of calls
  is kept or summarized whole (never stripped to the calls whose results survived); no two user
  rows and no two text replies stand next to each other; the turn's own request is still there,
  verbatim.
- AC11 (compression does not terminate, re-fires, or grows the context): a committed compaction
  leaves fewer bytes than it replaced, and between two compactions the provider has reported
  usage at least once.
"""
from __future__ import annotations

import itertools
import json
import os
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import Compacted, CompactionStarted, Event, Session, SessionOptions, UsageReported
from hermes.core.home import Home

SIZES = (40, 2_500, 9_000)
COPIES = 4                             # files of each size (a re-read of one file comes back short)
CALL = st.builds(lambda n, k: {"name": "read_file", "arguments": {"path": f"f{n}-{k}.txt"}},
                 st.sampled_from(SIZES), st.integers(0, COPIES - 1))
ROUND = st.builds(lambda calls: {"tool_calls": calls}, st.lists(CALL, min_size=1, max_size=3))
TURN = st.builds(lambda rounds: [*rounds, {"text": "done"}], st.lists(ROUND, max_size=3))
CONFIG = "compression:\n  threshold_tokens: 7000\n"
SETTINGS = settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def reads(*files: str) -> dict:
    return {"tool_calls": [{"name": "read_file", "arguments": {"path": f"f{name}.txt"}} for name in files]}


SPLIT = [[reads("9000-0", "2500-1", "40-2"), {"text": "done"}], [{"text": "done"}]]
GROW = SPLIT


def scratch(factory) -> Path:
    """A fresh directory whose path has the same length every time: paths reach tool results, and
    a size the provider reports must not depend on which example runs."""
    return Path(tempfile.mkdtemp(prefix="cmp-", dir=factory.getbasetemp()))


def converse(tmp: Path, turns: list[list[dict]], aux_text: str = "## Goal\nRead the files.") -> tuple[
        list[dict], list[tuple[Event, int]], list[str]]:
    """The chat requests, the events (each with the transcript's byte size when it arrived), and
    each turn's user text."""
    home_dir, work, log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
    for path in (home_dir, work):
        path.mkdir(parents=True, exist_ok=True)
    for n in SIZES:
        for k in range(COPIES):
            (work / f"f{n}-{k}.txt").write_text((f"word{k} " * 15 + "\n") * (n // 80 + 1))
    steps = [step for turn in turns for step in turn]
    server = fake_provider.serve(steps, log, aux_text, measured=True, prefix_tokens=1_000)
    events: list[tuple[Event, int]] = []
    texts = [f"turn {n}: read what you need" for n in range(len(turns))]
    try:
        (home_dir / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n" + CONFIG)
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home_dir), "TZ": "UTC"}
        with Session.open(Home.at(home_dir), environ=environ, cwd=work, options=SessionOptions(source="cli")) as s:
            for text in texts:
                s.run_turn(text, lambda e: events.append((e, len(json.dumps(s.transcript.messages)))))
    finally:
        server.shutdown()
        server.server_close()
    return [json.loads(line)["body"] for line in log.read_text().split("\n") if line], events, texts


def assert_valid(rows: list[dict], request: str) -> None:
    """Each call answered by its own results right after it; no result alone; no adjacent user rows
    or adjacent text replies; *request* is there verbatim.

    Not checked: strict alternation of the roles a Mistral-style template counts. `main` places a
    summary against the rows it keeps, so when the kept tail is one call round, the turn's own
    reply later follows that round after an assistant summary row; the rewrite does the same."""
    i = 0
    while i < len(rows):
        row = rows[i]
        assert row["role"] != "tool", f"result {row.get('tool_call_id')} answers no call before it"
        ids = [c["id"] for c in row.get("tool_calls") or ()]
        answers = [r.get("tool_call_id") for r in rows[i + 1:i + 1 + len(ids)]]
        assert sorted(answers) == sorted(ids), f"calls {ids} answered by {answers}"
        assert row.get("content") != "(tool call removed)", "a call lost its result"
        i += 1 + len(ids)
    kinds = [r["role"] + ("+calls" if r.get("tool_calls") else "") for r in rows]
    assert all(a != b or a in ("tool", "assistant+calls") for a, b in itertools.pairwise(kinds)), kinds
    assert any(r["role"] == "user" and str(r["content"]).endswith(request) for r in rows), "the request is gone"


@SETTINGS
@given(turns=st.lists(TURN, min_size=2, max_size=5))
@example(turns=SPLIT)
def test_ac10_every_request_stays_valid_through_compaction(tmp_path_factory, turns: list[list[dict]]) -> None:
    bodies, _events, texts = converse(scratch(tmp_path_factory), turns)
    agent = [b for b in bodies if b.get("tools")]
    turn, rounds = -1, {}
    for body in agent:
        for row in body["messages"]:
            ids = [c["id"] for c in row.get("tool_calls") or ()]
            if ids:  # a round is kept whole or summarized whole, never cut
                assert rounds.setdefault(ids[0], ids) == ids, f"round {rounds[ids[0]]} became {ids}"
        users = [m for m in body["messages"] if m["role"] == "user"]
        while turn + 1 < len(texts) and any(str(m["content"]).endswith(texts[turn + 1]) for m in users):
            turn += 1
        assert_valid(body["messages"][1:], texts[turn])


@SETTINGS
@given(turns=st.lists(TURN, min_size=2, max_size=5), long_summary=st.booleans())
@example(turns=GROW, long_summary=True)
def test_ac11_a_compaction_shrinks_and_waits_for_a_reading(tmp_path_factory, turns: list[list[dict]],
                                                           long_summary: bool) -> None:
    aux = "## Goal\nRead the files.\n" + ("A long account of the reading. " * 2_000 if long_summary else "")
    _bodies, events, _texts = converse(scratch(tmp_path_factory), turns, aux)
    since_reading = True
    before = 0
    for event, size in events:
        if isinstance(event, UsageReported):
            since_reading = True
        elif isinstance(event, CompactionStarted):
            assert since_reading, "compacted again before the provider reported on the compacted request"
            since_reading, before = False, size
        elif isinstance(event, Compacted):
            assert size < before, f"a compaction grew the transcript: {before} -> {size} bytes"
