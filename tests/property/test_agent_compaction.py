"""AC10 and AC11: compaction keeps every request valid, never grows the context, and never fires
twice on one reading.

Drives a real `Session` (real home, `state.db`, `read_file`, HTTP to the scripted provider, which
reports usage from the request's size) through generated conversations: turns of zero to three
rounds of one to three parallel reads of small, medium and large files, each turn ending in text,
under a trigger low enough that compaction runs, sometimes several times; now and then the provider
refuses a request as over its window first (compaction, then the same request again).

- AC10 (compression produces an invalid or lossy transcript): on every request each call is
  answered by its own results in the run right after it, no result stands alone, a round of calls
  is kept or summarized whole (never stripped to the calls whose results survived); no two text
  replies stand next to each other, nor a summary next to a row of its own role; the turn's own request is still there,
  verbatim.
- AC11 (compression does not terminate, re-fires, or grows the context): a committed compaction
  never leaves more than it replaced (by `main`'s measure, each row's estimate), and after one the
  provider reports usage before another compaction starts.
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
from hermes.agent.compaction import rough_rows
from hermes.core.home import Home

SIZES = (40, 2_500, 9_000)
COPIES = 4                             # files of each size (a re-read of one file comes back short)
CALL = st.builds(lambda n, k: {"name": "read_file", "arguments": {"path": f"f{n}-{k}.txt"}},
                 st.sampled_from(SIZES), st.integers(0, COPIES - 1))
# Parallel reads of one file race over which comes back whole: a round reads distinct files.
ROUND = st.builds(lambda calls: {"tool_calls": calls},
                  st.lists(CALL, min_size=1, max_size=3, unique_by=lambda call: call["arguments"]["path"]))
# The provider refusing a request as too long for its window: compaction, then the same request again.
OVERFLOW = {"status": 400, "error": "This model's maximum context length is 8192 tokens. However, your messages "
                                    "resulted in 9000 tokens."}
STEP = st.builds(lambda refused, step: [OVERFLOW, step] if refused else [step], st.booleans(), ROUND)
TURN = st.builds(lambda steps: [s for step in steps for s in step] + [{"text": "done"}], st.lists(STEP, max_size=3))
CONFIG = "compression:\n  threshold_tokens: 7000\n"
SETTINGS = settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def reads(*files: str) -> dict:
    return {"tool_calls": [{"name": "read_file", "arguments": {"path": f"f{name}.txt"}} for name in files]}


DONE = {"text": "done"}
# Found against a planner whose boundaries stay inside a tool group (`_plan.forward` and
# `_plan.backward` returning the index as is): the head kept `call_1_0` of a two-call round and the
# window took the other result, so the call row was cut down to one call.
# Found by this property on the integrated tree: the turn's request is restated at the end of the
# summary row by a first compaction, and a second compaction in the same turn (the overflow answer)
# summarises that row away without restating it, leaving "respond to the message below" with no
# message below.
TWICE = [[{"text": "done"}],
         [{"tool_calls": [{"name": "read_file", "arguments": {"path": "f2500-0.txt"}}]}, {"text": "done"}],
         [{"tool_calls": [{"name": "read_file", "arguments": {"path": "f9000-0.txt"}},
                          {"name": "read_file", "arguments": {"path": "f9000-1.txt"}}]},
          {"status": 400, "error": "This model's maximum context length is 8192 tokens. "
                                   "However, your messages resulted in 9000 tokens."},
          {"tool_calls": [{"name": "read_file", "arguments": {"path": "f40-0.txt"}}]}, {"text": "done"}]]

SPLIT = [[reads("2500-0", "9000-0"), reads("9000-1"), DONE], [DONE]]
# Found against a compaction without the anti-growth refusal (`_compact.compact` committing what it
# built): a long summary replacing two reads grew the transcript from 8,436 to 19,147 tokens.
GROW = [[reads("9000-0", "9000-1"), DONE], [reads("9000-2"), DONE], [DONE]]
# Found against a gauge that decides on a whole-request estimate right after a compaction
# (`_guard.Gauge` neither waiting nor deferring): the overflow's compaction was followed at once by
# a second one for the retried request, before any reading.
REFIRE = [[DONE], [reads("2500-0"), DONE], [DONE], [OVERFLOW, reads("40-0"), DONE]]


def scratch(factory) -> Path:
    """A fresh directory whose path has the same length every time: paths reach tool results, and
    a size the provider reports must not depend on which example runs."""
    return Path(tempfile.mkdtemp(prefix="cmp-", dir=factory.getbasetemp()))


def converse(tmp: Path, turns: list[list[dict]], aux_text: str = "## Goal\nRead the files.") -> tuple[
        list[dict], list[tuple[Event, int]], list[str]]:
    """The chat requests, the events (each with the transcript's size when it arrived, by the
    estimate the anti-growth rule uses), and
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
                s.run_turn(text, lambda e: events.append((e, rough_rows(s.transcript.messages))))
    finally:
        server.shutdown()
        server.server_close()
    return [json.loads(line)["body"] for line in log.read_text().split("\n") if line], events, texts


def assert_valid(rows: list[dict], request: str) -> None:
    """Each call answered by its own results right after it; no result alone; no summary next to a
    row of its own role and no two replies next to each other; *request* is there verbatim.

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
    for before, after in itertools.pairwise(rows):
        if before.get("tool_calls") or after.get("tool_calls") or before["role"] != after["role"] \
                or before["role"] == "tool":
            continue
        # A failed turn leaves its request unanswered, so two user requests may meet; that is the
        # loop's doing. A summary never meets a row of its own role, nor a reply another reply.
        assert before["role"] == "user" and not (made(before) or made(after)), [r["role"] for r in rows]
    assert any(r["role"] == "user" and str(r["content"]).endswith(request) for r in rows), "the request is gone"


def made(row: dict) -> bool:
    """A row compaction wrote: a summary, or a request restated after one."""
    return str(row.get("content")).lstrip().startswith(("[CONTEXT COMPACTION", "[PRIOR CONTEXT", "[STILL IN PROGRESS"))


@SETTINGS
@given(turns=st.lists(TURN, min_size=2, max_size=5))
@example(turns=SPLIT)
@example(turns=TWICE)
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
@example(turns=REFIRE, long_summary=False)
def test_ac11_a_compaction_shrinks_and_waits_for_a_reading(tmp_path_factory, turns: list[list[dict]],
                                                           long_summary: bool) -> None:
    aux = "## Goal\nRead the files.\n" + ("A long account of the reading. " * 2_000 if long_summary else "")
    _bodies, events, _texts = converse(scratch(tmp_path_factory), turns, aux)
    read_since_commit = True
    before = 0
    for event, size in events:
        if isinstance(event, UsageReported):
            read_since_commit = True
        elif isinstance(event, CompactionStarted):
            # The provider refusing the compacted request as too long is itself the reading.
            assert read_since_commit or event.trigger == "overflow", \
                "compacted again before the provider reported on the compacted request"
            before = size
        elif isinstance(event, Compacted):
            assert size <= before, f"a compaction grew the transcript: {before} -> {size} tokens"
            read_since_commit = False
