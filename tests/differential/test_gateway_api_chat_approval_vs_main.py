"""A dangerous command in an OpenAI-compatible API turn, against `main`'s API server.

`main` runs `/v1/chat/completions` and `/v1/responses` with nobody to answer a prompt (the API server has no
notifier: "API server uses HTTP request/response"), so `approvals.unattended_mode` (default deny) decides at
once: the tool is refused, the model reads the refusal and the request answers without waiting
`approvals.timeout`.

Each side runs its real gateway on its own home (the harness of `test_gateway_api_sessions_vs_main.py`), its
fake model asking for `rm -rf` on a path that does not exist. Skipped unless `HERMES_MAIN` names `main`'s
checkout.
"""

import json
import time
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import Step, _call, _free_port, _seed, start, stop
from tests.e2e import fake_provider

pytestmark = [requires_main, pytest.mark.platforms("posix")]

RM = {"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf /tmp/hermes-chat-diff-nothing-here"}}]}
SCRIPT = [RM, {"text": "Refused."}, RM, {"text": "Refused again."}]
TIMEOUT = 40   # approvals.timeout: a side that asks instead of refusing answers only after it


def _tool_results(request: dict[str, Any]) -> list[str]:
    out = []
    for message in request.get("messages") or request.get("input") or []:
        if isinstance(message, dict) and (message.get("role") == "tool"
                                          or message.get("type") == "function_call_output"):
            out.append(str(message.get("content") or message.get("output") or ""))
    return out


def _run(side: str, root: Path) -> dict[str, Any]:
    root.mkdir(parents=True)
    log = root / "requests.jsonl"
    server = fake_provider.serve([dict(step) for step in SCRIPT], log)
    port = _free_port()
    _seed(root / "home", server.server_address[1], port)
    with (root / "home" / "config.yaml").open("a") as config:
        config.write(f"approvals:\n  mode: manual\n  timeout: {TIMEOUT}\n")
    proc = start(side, root / "home", root, port)
    out: dict[str, Any] = {}
    try:
        for name, path, body in (
                ("chat", "/v1/chat/completions", {"model": "hermes-agent",
                                                  "messages": [{"role": "user", "content": "clean up"}]}),
                ("responses", "/v1/responses", {"model": "hermes-agent", "input": "clean up again"})):
            began = time.monotonic()
            exchange = _call(port, Step(name, "POST", path, body), path)
            out[name] = {"status": exchange.status, "seconds": time.monotonic() - began, "body": exchange.body}
        requests = [json.loads(line)["body"] for line in log.read_text().splitlines()]
        out["tool_results"] = [_tool_results(r) for r in requests]
    finally:
        stop(proc)
        server.shutdown()
        server.server_close()
    return out


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    root = tmp_path_factory.mktemp("api-chat-approval")
    return {side: _run(side, root / side) for side in ("main", "rewrite")}


def _answer(exchange: dict[str, Any]) -> tuple[int, Any]:
    body = exchange["body"]
    if "choices" in body:
        return exchange["status"], [(c["message"], c["finish_reason"]) for c in body["choices"]]
    return exchange["status"], (body.get("status"), [i for i in body.get("output") or [] if i.get("type") == "message"])


@pytest.mark.parametrize("route", ["chat", "responses"])
def test_the_answer_matches_main(sides: dict[str, dict[str, Any]], route: str) -> None:
    assert _answer(sides["rewrite"][route]) == _answer(sides["main"][route])


def test_the_model_reads_mains_refusal(sides: dict[str, dict[str, Any]]) -> None:
    """The tool results the model was sent: the unattended refusal, once per route, word for word."""
    main = [r for r in sides["main"]["tool_results"] if r]
    assert len(main) == 2 and "unattended platform (api_server)" in main[0][0]
    assert [r for r in sides["rewrite"]["tool_results"] if r] == main


@pytest.mark.parametrize("route", ["chat", "responses"])
def test_nobody_is_waited_for(sides: dict[str, dict[str, Any]], route: str) -> None:
    """The request answers without waiting `approvals.timeout` for an answer nobody can give."""
    assert sides["main"][route]["seconds"] < TIMEOUT
    assert sides["rewrite"][route]["seconds"] < TIMEOUT
