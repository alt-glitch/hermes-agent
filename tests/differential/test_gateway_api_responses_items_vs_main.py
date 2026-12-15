"""What `/v1/responses` answers for a turn that thinks and calls a tool, against `main`'s API server.

`main` (`api_server_openai_routes.py` `_extract_output_items` and the SSE writer): the response's `output` holds
the turn's items in order: a `reasoning` item per thinking burst, a completed `function_call` per tool call (the
arguments as the model sent them, the model's call id), a `function_call_output` per result, then the final
`message`. Streamed, each item is announced with `response.output_item.added` and closed with
`response.output_item.done` as the turn reaches it, and the final `response.completed` carries the same output.

Each side runs its real gateway on its own home (the harness of `test_gateway_api_sessions_vs_main.py`), its
fake model thinking, running `echo hi`, then answering. Generated ids and instants are folded to placeholders.
Skipped unless `HERMES_MAIN` names `main`'s checkout.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import Step, _call, _free_port, _seed, start, stop
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("posix")]

TOOL = {"reasoning": "I should look first.", "tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
SCRIPT = [TOOL, {"text": "It said hi.", "cached": 4}, TOOL, {"text": "It said hi again.", "cache_write": 3}]


def _norm(value: Any) -> Any:
    text = json.dumps(value)
    text = re.sub(r'"(resp|msg|fc|fco|rs)_[0-9a-f]{24,32}"', r'"\1_<id>"', text)
    text = re.sub(r'"(created_at|created)": \d+', r'"\1": 0', text)
    return json.loads(text)


def _run(side: str, root: Path) -> dict[str, Any]:
    root.mkdir(parents=True)
    server = fake_provider.serve([dict(step) for step in SCRIPT], root / "requests.jsonl")
    port = _free_port()
    _seed(root / "home", server.server_address[1], port)
    proc = start(side, root / "home", root, port)
    try:
        plain = _call(port, Step("plain", "POST", "/v1/responses", {"model": "hermes-agent", "input": "look"}),
                      "/v1/responses")
        streamed = _call(port, Step("stream", "POST", "/v1/responses",
                                    {"model": "hermes-agent", "input": "look again", "stream": True}),
                         "/v1/responses")
    finally:
        stop(proc)
        server.shutdown()
        server.server_close()
    return {"plain": (plain.status, _norm(plain.body)), "stream": (streamed.status, _norm(streamed.body))}


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    root = tmp_path_factory.mktemp("api-responses-items")
    return {side: _run(side, root / side) for side in ("main", "rewrite")}


def _frames(stream: list[Any]) -> list[tuple[str, Any]]:
    """The stream's events without sequence numbers, consecutive text deltas of one item joined (how many
    deltas a text arrives in is the transport's batching, not the answer)."""
    out: list[tuple[str, Any]] = []
    for name, data in stream:
        data = {k: v for k, v in data.items() if k != "sequence_number"}
        if out and name == out[-1][0] == "response.output_text.delta" and out[-1][1]["item_id"] == data["item_id"]:
            out[-1] = (name, {**out[-1][1], "delta": out[-1][1]["delta"] + data["delta"]})
        else:
            out.append((name, data))
    return out


def test_the_answer_lists_mains_items(sides: dict[str, dict[str, Any]]) -> None:
    status, body = sides["main"]["plain"]
    assert [item["type"] for item in body["output"]] == ["reasoning", "function_call", "function_call_output",
                                                          "message"]
    assert sides["rewrite"]["plain"] == (status, body)


def test_the_stream_announces_mains_items(sides: dict[str, dict[str, Any]]) -> None:
    status, events = sides["main"]["stream"]
    assert "response.reasoning_summary_text.delta" in [name for name, _data in events]
    assert sides["rewrite"]["stream"][0] == status
    assert _frames(sides["rewrite"]["stream"][1]) == _frames(events)


@pytest.mark.parametrize("side", ["main", "rewrite"])
def test_sequence_numbers_count_every_event(sides: dict[str, dict[str, Any]], side: str) -> None:
    events = sides[side]["stream"][1]
    assert [data["sequence_number"] for _name, data in events] == list(range(len(events)))
