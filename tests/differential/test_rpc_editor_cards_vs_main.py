"""A finished tool's card in the editor (ACP `tool_call_update`) says what `main`'s says, for generated results.

tests/differential/test_rpc_acp_render.py compares one hand-picked result per tool; the readings behind a card
(`hermes.rpc.acp.tool_results`: a file read, an edit, todos, searches, code, the web, memory, processes, delegation,
anything else as bullets or plain text) branch on every field of the result. Here 1500 results are generated
(seeded) per tool from the fields those tools return (present, missing, empty, wrong type, long lists, nested), with
and without the error flag, and each card is compared whole, serialized as the ACP SDK puts it on the wire, with what
`main`'s `acp_adapter.tools.build_tool_complete` builds in the baseline interpreter. skill_view and session_search
are left out: main reads them its own way and the rewrite does not yet (two strict xfails at the end).
"""

import json
import random
from typing import Any

import pytest
from acp.schema import SessionNotification
from acp.utils import serialize_params
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.rpc.acp import tool_calls

MAIN = r"""
import json, sys
from acp.utils import serialize_params
from acp.schema import SessionNotification
from acp_adapter.tools import build_tool_complete
up = lambda u: serialize_params(SessionNotification(session_id="S", update=u))["update"]
print(json.dumps([up(build_tool_complete(f"c{i}", n, result=r, function_args=a, is_error=e))
                  for i, (n, r, a, e) in enumerate(json.load(sys.stdin))]))
"""

TEXT = ["", "ok", "done.", "line one\nline two", "é" * 3, "x" * 120, "y" * 6000]
SCALAR = [None, 0, 3, -1, True, False, 1.5, *TEXT]


def scalar(rng: random.Random) -> Any:
    return rng.choice(SCALAR)


def some(rng: random.Random, make: Any, most: int = 4) -> list[Any]:
    return [make(rng) for _ in range(rng.randint(0, most))]


def fields(rng: random.Random, spec: dict[str, Any]) -> dict[str, Any]:
    """A result object: each field present with its shape, or absent, or of the wrong type."""
    out: dict[str, Any] = {}
    for key, make in spec.items():
        roll = rng.random()
        if roll < 0.55:
            out[key] = make(rng)
        elif roll < 0.7:
            out[key] = scalar(rng)
    return out


def todo_item(rng: random.Random) -> Any:
    return fields(rng, {"id": lambda r: r.choice(["1", "2", "a"]), "content": lambda r: r.choice(TEXT),
                        "status": lambda r: r.choice(["pending", "in_progress", "completed", "cancelled", "odd"]),
                        "parent": lambda r: r.choice(["1", None])})


def match(rng: random.Random) -> Any:
    return fields(rng, {"path": lambda r: r.choice(["a.py", "src/b.py"]), "line": lambda r: r.choice([1, 30, "x"]),
                        "content": lambda r: r.choice(TEXT)})


def web_hit(rng: random.Random) -> Any:
    return fields(rng, {"title": lambda r: r.choice(TEXT), "url": lambda r: r.choice(["https://a", ""]),
                        "description": lambda r: r.choice(TEXT)})


def proc(rng: random.Random) -> Any:
    return fields(rng, {"session_id": lambda r: r.choice(["p1", "p2"]), "status": lambda r: r.choice(
        ["running", "exited"]), "pid": lambda r: r.choice([4, None]), "command": lambda r: r.choice(TEXT)})


def task(rng: random.Random) -> Any:
    return fields(rng, {"task_index": lambda r: r.randint(0, 3), "status": lambda r: r.choice(
        ["completed", "failed", "timeout"]), "summary": lambda r: r.choice(TEXT), "error": lambda r: r.choice(TEXT),
        "tool_trace": lambda r: some(r, lambda q: {"tool": q.choice(["terminal", "read_file"])}),
        "duration_seconds": lambda r: r.choice([1, 2.5])})


def nested(rng: random.Random, depth: int = 0) -> Any:
    if depth > 3 or rng.random() < 0.4:
        return scalar(rng)
    if rng.random() < 0.5:
        return [nested(rng, depth + 1) for _ in range(rng.randint(0, 10))]
    keys = ["id", "status", "name", "title", "message", "url", "path", "count", "items", "type", "score", "k"]
    return {key: nested(rng, depth + 1) for key in rng.sample(keys, rng.randint(0, 11))}


SPECS: dict[str, dict[str, Any]] = {
    "terminal": {"output": lambda r: r.choice(TEXT), "exit_code": lambda r: r.choice([0, 1, 2, None]),
                 "error": lambda r: r.choice([None, "boom"])},
    "read_file": {"content": lambda r: r.choice(["1|a\n2|b", "", "1|x"]), "total_lines": lambda r: r.choice(
        [0, 2, 900]), "truncated": lambda r: r.choice([True, False]), "error": lambda r: r.choice(TEXT)},
    "write_file": {"success": lambda r: r.choice([True, False]), "message": lambda r: r.choice(TEXT),
                   "error": lambda r: r.choice(TEXT)},
    "patch": {"success": lambda r: r.choice([True, False]), "diff": lambda r: r.choice(
        ["--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n", ""]), "error": lambda r: r.choice(TEXT)},
    "todo": {"todos": lambda r: some(r, todo_item, 6), "summary": lambda r: fields(r, {
        "completed": lambda q: q.randint(0, 3), "pending": lambda q: q.randint(0, 3),
        "in_progress": lambda q: q.randint(0, 1)})},
    "search_files": {"files": lambda r: some(r, lambda q: q.choice(["a.py", "b.py"]), 30),
                     "matches": lambda r: some(r, match, 30), "total_count": lambda r: r.choice([0, 1, 99]),
                     "truncated": lambda r: r.choice([True, False]), "error": lambda r: r.choice(TEXT)},
    "execute_code": {"exit_code": lambda r: r.choice([0, 1, None]), "output": lambda r: r.choice(TEXT),
                     "error": lambda r: r.choice(TEXT), "status": lambda r: r.choice(["success", "error"])},
    "web_search": {"data": lambda r: {"web": some(r, web_hit, 8)}, "success": lambda r: r.choice([True, False]),
                   "error": lambda r: r.choice(TEXT)},
    "web_extract": {"results": lambda r: some(r, lambda q: fields(q, {"url": lambda p: "u", "error": lambda p: p.choice(
        TEXT), "content": lambda p: p.choice(TEXT), "title": lambda p: p.choice(TEXT)}))},
    "memory": {"success": lambda r: r.choice([True, False]), "message": lambda r: r.choice(TEXT),
               "error": lambda r: r.choice(TEXT), "entry_count": lambda r: r.choice([0, 3]),
               "matches": lambda r: some(r, lambda q: q.choice(TEXT))},
    "process": {"processes": lambda r: some(r, proc, 6), "status": lambda r: r.choice(["exited", "running",
                "not_found"]), "exit_code": lambda r: r.choice([0, 1, None]), "output": lambda r: r.choice(TEXT),
                "error": lambda r: r.choice(TEXT), "session_id": lambda r: r.choice(["p1", ""])},
    "delegate_task": {"results": lambda r: some(r, task, 4), "total_duration_seconds": lambda r: r.choice([3, 0.5]),
                      "error": lambda r: r.choice(TEXT)},
    "my_plugin": {"status": lambda r: r.choice(TEXT), "items": lambda r: nested(r), "message": lambda r: r.choice(TEXT),
                  "nested": lambda r: nested(r), "success": lambda r: r.choice([True, False])},
}
ARGS: dict[str, list[dict[str, Any]]] = {
    "terminal": [{"command": "ls"}], "read_file": [{"path": "/w/a.py"}, {"path": "/w/a.py", "offset": 5}],
    "write_file": [{"path": "/w/a.py", "content": "x"}], "patch": [{"path": "a.py", "old_string": "x",
                                                                     "new_string": "y"}],
    "todo": [{}, {"todos": []}], "search_files": [{"pattern": "x"}, {"pattern": "x", "target": "files"}],
    "execute_code": [{"code": "print(1)"}], "web_search": [{"query": "q"}], "web_extract": [{"urls": ["u"]}],
    "memory": [{"action": "add", "target": "user", "content": "c"}, {"action": "replace", "old_text": "o"},
               {"action": "remove", "old_text": "o"}],
    "process": [{"action": "list"}, {"action": "poll", "session_id": "p1"}, {"action": "wait"}, {"action": "kill"}],
    "delegate_task": [{"goal": "g"}, {"tasks": [{"goal": "a"}, {"goal": "b"}]}], "my_plugin": [{}, {"a": 1}],
}


# main has its own readings for skill_view and session_search and the rewrite reads them as any other JSON; and for a
# result that is a JSON list main caps each nested level at six entries, the rewrite at eight (handed to the lead: the
# ACP worker is not running). Pinned below as strict xfails, left out of the generated comparison.
GAPS = {
    "skill_view": ("skill_view", json.dumps({"name": "git", "content": "# Use\n## Push", "error": "partial"}),
                   {"name": "git"}, False),
    # a result that is a JSON list: main renders each entry's nested values six to a level, the rewrite eight
    "top-level list": ("my_plugin", json.dumps([{"k": list(range(8))}]), {}, False),
    "session_search": ("session_search", json.dumps({"query": "q", "count": 1, "results": [
        {"session_id": "s1", "title": "Fix the build", "summary": "it was the cache"}]}), {"query": "q"}, False),
}


def result(rng: random.Random, name: str) -> str | None:
    roll = rng.random()
    if roll < 0.08:
        return rng.choice([None, "", "plain text result", f"Error executing tool '{name}': boom"])
    if roll < 0.12:   # a JSON object of any shape (a JSON list result: see GAPS)
        return json.dumps({"value": nested(rng), **({"k": nested(rng)} if rng.random() < 0.5 else {})})
    return json.dumps(fields(rng, SPECS[name]))


def wire(update: Any) -> dict[str, Any]:
    return serialize_params(SessionNotification(session_id="S", update=update))["update"]


@requires_baseline
def test_a_finished_tool_card_says_what_mains_says() -> None:
    rng = random.Random(1219)
    cases = []
    for _ in range(1500):
        name = rng.choice(sorted(SPECS))
        cases.append((name, result(rng, name), rng.choice(ARGS[name]), rng.random() < 0.1))
    theirs = run_baseline(MAIN, cases)
    mine = [wire(tool_calls.finished(f"c{i}", n, r, a, is_error=e)) for i, (n, r, a, e) in enumerate(cases)]
    differ = [(c, m, t) for c, m, t in zip(cases, mine, theirs, strict=True) if m != t]
    assert not differ, f"{len(differ)} of {len(cases)} differ; first: {json.dumps(differ[:2])[:3500]}"


@requires_baseline
@pytest.mark.xfail(strict=True, reason="ACP cards: skill_view / session_search readings, a JSON list result "
                   "(plans/overall.md 'From proofs' 17:3x)")
@pytest.mark.parametrize("gap", sorted(GAPS))
def test_the_cards_main_reads_its_own_way(gap: str) -> None:
    name, result_text, args, is_error = GAPS[gap]
    assert wire(tool_calls.finished("c0", name, result_text, args, is_error=is_error)) == run_baseline(
        MAIN, [GAPS[gap]])[0]
