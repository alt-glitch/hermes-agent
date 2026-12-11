"""AC11 (token accounting drift) and AC10 (compression keeps what the next request needs), for pictures.

A picture is priced at a flat per-route cost, never by its encoded size: so every decision a
compaction makes (whether there is a window, where it ends, which results are stubbed, whether the
result would grow) is the same whatever the pictures' byte sizes. And after a compaction only the
newest pictures ride on: none before the newest user turn that attached one, of the tool results
only the newest keeps its picture (the unread round aside), and that newest user picture is kept
(unless it opens the conversation and a newer tool picture exists, `main`'s rule).

Generated conversations of user turns (some attaching a picture), terminal reads and screenshot
results (a tool result carrying a picture), compacted through `compaction.compact` twice, once with
small pictures and once with the same pictures 400 times larger; real files, the real archive, the
summarizer a stand-in.
"""

import json
import re
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.agent.compaction import CompactionPolicy, Outcome, Place, compact
from hermes.agent.compaction.row_kinds import read, rows_of
from hermes.core.config.store import Config

POLICY = CompactionPolicy.from_config(Config({"model": {"context_length": 64_000},
                                              "compression": {"threshold_tokens": 8_000}}))
URL = re.compile(r"data:image/png;base64,[A-Za-z0-9+/]*")


def picture(seed: int, scale: int) -> dict:
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + f"{seed:04d}" * (25 * scale)}}


def build(turns: list, scale: int) -> list[dict]:
    rows: list[dict] = []
    for t, (attach, steps) in enumerate(turns):
        text = f"turn {t}: look and read"
        rows.append({"role": "user", "content": [{"type": "text", "text": text}, picture(t, scale)]} if attach
                    else {"role": "user", "content": text})
        for k, (shot, size) in enumerate(steps):
            call_id = f"call_{t}_{k}"
            name = "browser_vision" if shot else "terminal"
            content: object = [{"type": "text", "text": f"shot {call_id}"}, picture(100 + t * 10 + k, scale)] \
                if shot else json.dumps({"output": "word " * (size * 8), "exit_code": 0})
            rows += [{"role": "assistant", "content": "", "tool_calls": [
                {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": call_id, "content": content}]
        rows.append({"role": "assistant", "content": f"turn {t} done"})
    return rows


def has_picture(row: dict) -> bool:
    content = row.get("content")
    return isinstance(content, list) and any(p.get("type") == "image_url" for p in content if isinstance(p, dict))


def shape(rows: tuple[dict, ...]) -> str:
    return URL.sub("IMG", re.sub(r"\d{8}T\d{6}Z", "T", json.dumps(rows, ensure_ascii=False)))


def summarize(_messages: tuple[dict, ...]) -> str:
    return "## Goal\nKeep looking."


STEP = st.tuples(st.booleans(), st.integers(1, 150))
TURN = st.tuples(st.booleans(), st.lists(STEP, max_size=5))
# Found against a tail walk that prices a picture by its encoded length: with large pictures the
# newest request alone overran the tail budget, so the window ended elsewhere than with small ones.
WALKED = [(True, [(False, 100)]), (False, [(False, 150), (False, 150)]), (False, [(False, 150), (False, 150)]),
          (True, [(True, 1)])]
# Found against rows priced by their repr (the anti-growth check): a large picture on a kept row made
# the result look larger than what it replaced, and the compaction was refused.
GROWN = [(False, []), (False, []), (True, []), (False, [])]


@settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(turns=st.lists(TURN, min_size=2, max_size=7))
@example(turns=WALKED)
@example(turns=GROWN)
def test_pictures_cost_a_flat_price_and_only_the_newest_ride_on(tmp_path_factory, turns: list) -> None:
    results = []
    for scale in (1, 400):
        home = Path(tmp_path_factory.mktemp("pictures"))
        results.append(compact(read(build(turns, scale)), POLICY, Place(home, "~/h", "sid", "2026-01-02"), summarize))
    small, large = results
    assert small.outcome is large.outcome, "a picture's byte size changed whether compaction ran"
    if large.outcome is not Outcome.COMPACTED:
        return
    assert shape(rows_of(small.rows)) == shape(rows_of(large.rows)), \
        "a picture's byte size changed what compaction kept"
    rows = rows_of(large.rows)
    users = [i for i, row in enumerate(rows) if row["role"] == "user" and has_picture(row)]
    tools = [i for i, row in enumerate(rows) if row["role"] == "tool" and has_picture(row)]
    newest = max(users, default=-1)
    unread = len(rows) - 1 if rows and rows[-1]["role"] == "tool" else -2
    assert all(i >= newest or i == unread for i in tools), "a tool picture older than the newest user picture rode on"
    assert len([i for i in tools if i != unread]) <= 1, "more than the newest tool picture rode on"
    asked = [row["content"][0]["text"] for row in build(turns, 400) if row["role"] == "user" and has_picture(row)]
    kept = [i for i, row in enumerate(rows) if row["role"] == "user" and isinstance(row["content"], list)
            and asked and row["content"][0].get("text") == asked[-1]]
    # `main`'s one exception: the opening attachment goes once a newer tool picture exists.
    assert all(has_picture(rows[i]) or (i == 0 and tools) for i in kept), "the newest user picture was not kept"
