"""A `/v1/runs` turn that needs approval, against `main`'s API server, request for request.

`main` (`api_server_runs.py`, its session authority `api_server_authority_runs.respond_run`): with
`approvals.mode: manual` a dangerous command makes the run `waiting_for_approval` with the question in
`pending_controls` and an `approval.request` on its events; `POST /v1/runs/{id}/approval` takes exactly
`request_id` (the question's `prompt_id`), `execution_generation` and `choice` and answers 400
`invalid_params`, 409 `stale_generation` or 409 `approval_not_pending` otherwise; an answer is
`approval.settled`, then the tool runs (once) or is refused (deny) and the run completes.

Each side runs its real gateway on its own home (the harness of `test_gateway_api_sessions_vs_main.py`),
its fake model asking for `rm -rf` on a path that does not exist. Generated ids and instants are folded
to placeholders. Skipped unless `HERMES_MAIN` names `main`'s checkout.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_gateway_api_sessions_vs_main import Exchange, Step, _call, _free_port, _seed, start, stop
from tests.e2e import fake_provider
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

RM = {"tool_calls": [{"name": "terminal", "arguments": {"command": "rm -rf /tmp/hermes-runs-diff-nothing-here"}}]}
SCRIPT = [RM, {"text": "Done.", "cached": 3, "cache_write": 2}, RM, {"text": "Denied then.", "cached": 4}]
FINISHED = ("completed", "failed", "cancelled")


def _norm(value: Any) -> Any:
    text = json.dumps(value)
    text = re.sub(r"run_[0-9a-f]{32}", "<run>", text)
    text = re.sub(r'"[0-9a-f]{32}"', '"<hex>"', text)
    text = re.sub(r"\d{10}\.\d+", '"<t>"', text)
    return json.loads(re.sub(r"call_[A-Za-z0-9_]+", "<call>", text))


def _until(port: int, run_id: str, done: tuple[str, ...]) -> Exchange:
    path = f"/v1/runs/{run_id}"

    def record() -> Exchange | None:
        exchange = _call(port, Step("poll", "GET", path), path)
        return exchange if exchange.body.get("status") in done else None

    return until(record, timeout=120, interval=0.1, why=f"run {run_id} never reached {done}")


def _run(side: str, root: Path) -> list[tuple[str, int, Any]]:
    root.mkdir(parents=True)
    server = fake_provider.serve([dict(step) for step in SCRIPT], root / "requests.jsonl")
    port = _free_port()
    _seed(root / "home", server.server_address[1], port)
    with (root / "home" / "config.yaml").open("a") as config:
        config.write("approvals:\n  mode: manual\n  timeout: 60\n")
    proc = start(side, root / "home", root, port)
    seen: list[tuple[str, int, Any]] = []

    def call(name: str, method: str, path: str, body: Any = None) -> Exchange:
        exchange = _call(port, Step(name, method, path, body), path)
        seen.append((name, exchange.status, exchange.body))
        return exchange

    try:
        run_id = call("create", "POST", "/v1/runs", {"input": "clean up"}).body["run_id"]
        waiting = _until(port, run_id, ("waiting_for_approval", *FINISHED))
        seen.append(("waiting", waiting.status, waiting.body))
        control = (waiting.body.get("pending_controls") or [{}])[0]
        prompt, generation = control.get("prompt_id", ""), waiting.body.get("execution_generation")
        url = f"/v1/runs/{run_id}/approval"
        call("choice_only", "POST", url, {"choice": "once"})
        call("bad_choice", "POST", url, {"request_id": prompt, "execution_generation": generation, "choice": "maybe"})
        call("stale_generation", "POST", url, {"request_id": prompt, "execution_generation": 6, "choice": "once"})
        call("other_prompt", "POST", url, {"request_id": "nope", "execution_generation": generation, "choice": "once"})
        call("once", "POST", url, {"request_id": prompt, "execution_generation": generation, "choice": "once"})
        call("again", "POST", url, {"request_id": prompt, "execution_generation": generation, "choice": "once"})
        done = _until(port, run_id, FINISHED)
        seen.append(("done", done.status, done.body))
        call("events", "GET", f"/v1/runs/{run_id}/events")
        second = call("create_second", "POST", "/v1/runs", {"input": "clean up again"}).body["run_id"]
        waiting = _until(port, second, ("waiting_for_approval", *FINISHED))
        control = (waiting.body.get("pending_controls") or [{}])[0]
        call("deny", "POST", f"/v1/runs/{second}/approval", {"request_id": control.get("prompt_id", ""),
                                                             "execution_generation": 1, "choice": "deny"})
        done = _until(port, second, FINISHED)
        seen.append(("second_done", done.status, done.body))
        call("missing_run", "POST", "/v1/runs/run_nope/approval",
             {"request_id": "x", "execution_generation": 1, "choice": "once"})
        call("not_json", "POST", url, b"{nope")
    finally:
        stop(proc)
        server.shutdown()
        server.server_close()
    return seen


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, tuple[int, Any]]]:
    root = tmp_path_factory.mktemp("api-runs")
    out = {}
    for side in ("main", "rewrite"):
        out[side] = {name: (status, _norm(body)) for name, status, body in _run(side, root / side)}
    return out


NAMES = ("create", "waiting", "choice_only", "bad_choice", "stale_generation", "other_prompt", "once", "again",
         "done", "events", "create_second", "deny", "second_done", "missing_run", "not_json")


@pytest.mark.parametrize("name", NAMES)
def test_answer_matches_main(sides: dict[str, dict[str, tuple[int, Any]]], name: str) -> None:
    assert sides["rewrite"][name] == sides["main"][name]


def test_main_waited_and_the_answer_settled_it(sides: dict[str, dict[str, tuple[int, Any]]]) -> None:
    _status, waiting = sides["main"]["waiting"]
    assert waiting["status"] == "waiting_for_approval" and waiting["pending_controls"][0]["kind"] == "approval"
    assert sides["main"]["once"] == (200, {"run_id": "<run>", "status": "resolved", "prompt_id": "<hex>"})
    assert [event["event"] for _name, event in sides["main"]["events"][1]][:3] == [
        "tool.started", "approval.request", "approval.settled"]
