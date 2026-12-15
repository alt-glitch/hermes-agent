"""A `/v1/runs` turn that asks the user (`clarify`), against `main`'s API server, request for request.

`main` (`api_server_runs._handle_run_clarify`, `api_server_authority_runs.respond_run` with kind clarify, the turn
runner's one card per question): with `clarify` in the api_server's toolsets, each question is a `clarify.request`
on the run's events and a `pending_controls` entry (the question with the skip hint, the choices as offered, the
first marked recommended; the run stays `running`). `POST /v1/runs/{id}/clarify` takes exactly `request_id`,
`execution_generation` and `answer`: 400 `invalid_params`, 409 `stale_generation` or 409 `approval_not_pending`
otherwise (an `/approval` naming a clarify question too); a blank answer skips the question; an answer is
`clarify.settled` and the next question opens, or the tool gets its answers.

Each side runs its real gateway on its own home (the harness of `test_gateway_api_sessions_vs_main.py`). Generated
ids and instants are folded to placeholders; the tool results the model read are compared too. Skipped unless
`HERMES_MAIN` names `main`'s checkout.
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

ONE = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which colour?", "choices": ["red", "blue"]}]}}]}
TWO = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which colour?", "choices": ["red", "blue"]}, {"question": "Anything else?"}]}}]}
MULTI = {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
    {"question": "Which colour?", "choices": ["red", "blue"]},
    {"question": "Which sizes?", "choices": ["S", "M", "L"], "multi_select": True}]}}]}
SCRIPT = [ONE, {"text": "Done."}, TWO, {"text": "Second."}, MULTI, {"text": "Third."}]
FINISHED = ("completed", "failed", "cancelled")


def _norm(value: Any) -> Any:
    text = json.dumps(value)
    text = re.sub(r"run_[0-9a-f]{32}", "<run>", text)
    text = re.sub(r'"[0-9a-f]{32}"', '"<hex>"', text)
    text = re.sub(r'"[0-9a-f]{10}"', '"<prompt>"', text)
    text = re.sub(r"\d{10}\.\d+", '"<t>"', text)
    return json.loads(re.sub(r"call_[A-Za-z0-9_]+", "<call>", text))


def _until(port: int, run_id: str, asking: str = "") -> Exchange:
    """The run's record once it ended, or (with *asking*) once its open question starts with *asking*."""
    path = f"/v1/runs/{run_id}"

    def record() -> Exchange | None:
        exchange = _call(port, Step("poll", "GET", path), path)
        if exchange.body.get("status") in FINISHED:
            return exchange
        controls = exchange.body.get("pending_controls") or [{}]
        return exchange if asking and str(controls[0].get("question", "")).startswith(asking) else None

    return until(record, timeout=120, interval=0.1, why=f"run {run_id} never asked {asking or 'nothing more'}")


def _run(side: str, root: Path) -> tuple[list[tuple[str, int, Any]], list[str]]:
    root.mkdir(parents=True)
    server = fake_provider.serve([dict(step) for step in SCRIPT], root / "requests.jsonl")
    port = _free_port()
    _seed(root / "home", server.server_address[1], port)
    with (root / "home" / "config.yaml").open("a") as config:
        config.write("platform_toolsets:\n  api_server:\n  - hermes-api-server\n  - clarify\n")
    proc = start(side, root / "home", root, port)
    seen: list[tuple[str, int, Any]] = []

    def call(name: str, method: str, path: str, body: Any = None) -> Exchange:
        exchange = _call(port, Step(name, method, path, body), path)
        seen.append((name, exchange.status, exchange.body))
        return exchange

    try:
        run_id = call("create", "POST", "/v1/runs", {"input": "ask me"}).body["run_id"]
        waiting = _until(port, run_id, "Which colour?")
        seen.append(("waiting", waiting.status, waiting.body))
        prompt = (waiting.body.get("pending_controls") or [{}])[0].get("prompt_id", "")
        url = f"/v1/runs/{run_id}/clarify"
        call("answer_only", "POST", url, {"answer": "red"})
        call("choice_key", "POST", url, {"request_id": prompt, "execution_generation": 1, "choice": "red"})
        call("stale_generation", "POST", url, {"request_id": prompt, "execution_generation": 6, "answer": "red"})
        call("other_prompt", "POST", url, {"request_id": "nope", "execution_generation": 1, "answer": "red"})
        call("approval_names_it", "POST", f"/v1/runs/{run_id}/approval",
             {"request_id": prompt, "execution_generation": 1, "choice": "once"})
        call("answer", "POST", url, {"request_id": prompt, "execution_generation": 1, "answer": "red"})
        call("again", "POST", url, {"request_id": prompt, "execution_generation": 1, "answer": "red"})
        done = _until(port, run_id)
        seen.append(("done", done.status, done.body))
        call("events", "GET", f"/v1/runs/{run_id}/events")
        second = call("create_second", "POST", "/v1/runs", {"input": "ask twice"}).body["run_id"]
        url = f"/v1/runs/{second}/clarify"
        waiting = _until(port, second, "Which colour?")
        seen.append(("first_question", waiting.status, waiting.body))
        prompt = (waiting.body.get("pending_controls") or [{}])[0].get("prompt_id", "")
        call("not_text", "POST", url, {"request_id": prompt, "execution_generation": 1, "answer": ["x"]})
        call("free_text", "POST", url, {"request_id": prompt, "execution_generation": 1, "answer": "green, actually"})
        waiting = _until(port, second, "Anything else?")
        seen.append(("second_question", waiting.status, waiting.body))
        prompt = (waiting.body.get("pending_controls") or [{}])[0].get("prompt_id", "")
        call("blank_skips", "POST", url, {"request_id": prompt, "execution_generation": 1, "answer": "  "})
        done = _until(port, second)
        seen.append(("second_done", done.status, done.body))
        call("second_events", "GET", f"/v1/runs/{second}/events")
        third = call("create_third", "POST", "/v1/runs", {"input": "ask with labels"}).body["run_id"]
        url = f"/v1/runs/{third}/clarify"
        waiting = _until(port, third, "Which colour?")
        prompt = (waiting.body.get("pending_controls") or [{}])[0].get("prompt_id", "")
        call("echoed_label", "POST", url, {"request_id": prompt, "execution_generation": 1,
                                           "answer": "red (Recommended)"})
        waiting = _until(port, third, "Which sizes?")
        seen.append(("multi_question", waiting.status, waiting.body))
        prompt = (waiting.body.get("pending_controls") or [{}])[0].get("prompt_id", "")
        call("long_answer", "POST", url, {"request_id": prompt, "execution_generation": 1, "answer": "S, M" * 9000})
        done = _until(port, third)
        seen.append(("third_done", done.status, done.body))
        call("missing_run", "POST", "/v1/runs/run_nope/clarify",
             {"request_id": "x", "execution_generation": 1, "answer": "a"})
        call("not_json", "POST", f"/v1/runs/{run_id}/clarify", b"{nope")
    finally:
        stop(proc)
        server.shutdown()
        server.server_close()
    results = []
    for line in (root / "requests.jsonl").read_text().splitlines():
        body = json.loads(line).get("body") or {}
        results += [message["content"] for message in body.get("messages", []) if message.get("role") == "tool"]
    return seen, sorted(set(results))


@pytest.fixture(scope="module")
def sides(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[dict[str, tuple[int, Any]], list[str]]]:
    root = tmp_path_factory.mktemp("api-runs-clarify")
    out = {}
    for side in ("main", "rewrite"):
        seen, results = _run(side, root / side)
        out[side] = ({name: (status, _norm(body)) for name, status, body in seen}, results)
    return out


NAMES = ("create", "waiting", "answer_only", "choice_key", "stale_generation", "other_prompt", "approval_names_it",
         "answer", "again", "done", "events", "create_second", "first_question", "not_text", "free_text",
         "second_question", "blank_skips", "second_done", "second_events", "create_third", "echoed_label",
         "multi_question", "long_answer", "third_done", "missing_run", "not_json")


@pytest.mark.parametrize("name", NAMES)
def test_answer_matches_main(sides: dict[str, tuple[dict[str, tuple[int, Any]], list[str]]], name: str) -> None:
    assert sides["rewrite"][0][name] == sides["main"][0][name]


def test_the_tool_read_the_answers_main_gave_it(sides: dict[str, tuple[dict[str, tuple[int, Any]], list[str]]]) -> None:
    assert sides["rewrite"][1] == sides["main"][1]


def test_main_asked_one_question_at_a_time(sides: dict[str, tuple[dict[str, tuple[int, Any]], list[str]]]) -> None:
    answers, results = sides["main"]
    assert answers["waiting"][1]["status"] == "running"
    assert answers["waiting"][1]["pending_controls"][0]["kind"] == "clarify"
    assert answers["second_question"][1]["pending_controls"][0]["question"].startswith("Anything else?")
    assert any('"status": "skipped"' in result for result in results)
