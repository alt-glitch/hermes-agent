"""The OpenAI-compatible API of the real gateway: `hermes gateway run` with `API_SERVER_KEY` set,
`tests/e2e/fake_provider.py` as the model, a client speaking HTTP. Shapes are `main`'s captures
(`_refs/tmp/gateway/spec/captures/api/`): health, auth refusal, chat completions plain and streamed
(role chunk, content chunks, final chunk with usage, `[DONE]`; tool progress as named events),
session continuity by `X-Hermes-Session-Id` (the model sees the stored history), `Idempotency-Key`
replay and conflict, Responses plain, streamed, stored, deleted, and the concurrency cap.
"""

import hashlib
import http.client
import importlib.util
import json
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_api", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
KEY = "test-key-0123456789abcdef"
pytestmark = pytest.mark.platforms("posix")


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def call(self, method: str, path: str, body: Any = None, *, auth: bool = True,
             headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        sent = dict(headers or {})
        if auth:
            sent["Authorization"] = f"Bearer {KEY}"
        payload = json.dumps(body).encode() if body is not None else None
        if payload is not None:
            sent["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=sent)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, {k.lower(): v for k, v in response.getheaders()}, data


@pytest.fixture
def api(tmp_path: Path) -> Iterator[Callable[..., tuple[Client, Path]]]:
    procs: list[subprocess.Popen[bytes]] = []
    servers: list[Any] = []

    def start(steps: list[dict[str, Any]], config: str = "", provider: str = "custom") -> tuple[Client, Path]:
        home, log = tmp_path / "home", tmp_path / "requests.jsonl"
        home.mkdir()
        server = fake_provider.serve(steps, log)
        servers.append(server)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: {provider}\n  default: fake-model\n  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            + config)
        (home / ".env").write_text(f"OPENAI_API_KEY=sk-fake\nAPI_SERVER_KEY={KEY}\nAPI_SERVER_PORT={port}\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))}
        env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC"}
        procs.append(subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL))
        client = Client(port)
        _until(lambda: _answers(client), procs[-1], "the API never answered")
        return client, log

    yield start
    for proc in procs:
        proc.terminate()
        proc.wait(timeout=20)
    for server in servers:
        server.shutdown()
        server.server_close()


def _answers(client: Client) -> bool:
    try:
        return client.call("GET", "/health", auth=False)[0] == 200
    except OSError:
        return False


def _until(check: Callable[[], bool], proc: subprocess.Popen[bytes], what: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline and proc.poll() is None, what
        time.sleep(0.05)


def model_calls(log: Path) -> list[dict[str, Any]]:
    if not log.exists():
        return []
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def sse(data: bytes) -> list[tuple[str | None, str]]:
    """(event name, data) per frame; comments as (":", text)."""
    frames = []
    for block in data.decode().split("\n\n"):
        name, payload = None, []
        for line in block.splitlines():
            if line.startswith(":"):
                frames.append((":", line[1:].strip()))
            elif line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                payload.append(line[6:])
        if payload:
            frames.append((name, "\n".join(payload)))
    return frames


def test_health_is_open_and_everything_else_needs_the_key(api) -> None:
    client, _log = api([])
    status, headers, body = client.call("GET", "/health", auth=False)
    assert status == 200 and json.loads(body)["status"] == "ok" and json.loads(body)["platform"] == "hermes-agent"
    status, headers, body = client.call("GET", "/v1/models", auth=False)
    assert status == 401
    assert json.loads(body) == {"error": {"message": "Invalid gateway API key (API_SERVER_KEY)",
                                          "type": "gateway_auth_error", "code": "gateway_auth_failed"}}
    status, headers, body = client.call("GET", "/v1/models")
    model = json.loads(body)["data"][0]
    assert status == 200 and model["id"] == "hermes-agent" and model["owned_by"] == "hermes"
    assert headers["x-content-type-options"] == "nosniff"


def test_chat_completion_and_session_continuity(api) -> None:
    client, log = api([{"text": "Nice to meet you, Ada."}, {"text": "Your name is Ada."}])
    status, headers, body = client.call("POST", "/v1/chat/completions", {
        "model": "hermes-agent", "messages": [{"role": "user", "content": "My name is Ada."}]})
    reply = json.loads(body)
    assert status == 200 and reply["object"] == "chat.completion" and reply["id"].startswith("chatcmpl-")
    assert reply["model"] == "hermes-agent"
    assert reply["choices"][0]["message"] == {"role": "assistant", "content": "Nice to meet you, Ada."}
    assert reply["choices"][0]["finish_reason"] == "stop" and set(reply["usage"]) == {
        "prompt_tokens", "completion_tokens", "total_tokens"}
    session = headers["x-hermes-session-id"]
    assert session == "api-" + hashlib.sha256(b"\nMy name is Ada.").hexdigest()[:16]
    status, headers, body = client.call("POST", "/v1/chat/completions", {
        "messages": [{"role": "user", "content": "What is my name?"}]}, headers={"X-Hermes-Session-Id": session})
    assert json.loads(body)["choices"][0]["message"]["content"] == "Your name is Ada."
    seen = [(m["role"], m["content"]) for m in model_calls(log)[-1]["messages"] if m["role"] != "system"]
    assert seen == [("user", "My name is Ada."), ("assistant", "Nice to meet you, Ada."), ("user", "What is my name?")]


def test_streamed_chat_with_tool_progress(api) -> None:
    client, _log = api([{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                        {"text": "The command printed: hi"}])
    status, headers, body = client.call("POST", "/v1/chat/completions", {
        "stream": True, "messages": [{"role": "user", "content": "run echo hi"}]})
    assert status == 200 and headers["content-type"] == "text/event-stream"
    frames = sse(body)
    chunks = [json.loads(data) for name, data in frames if name is None and data != "[DONE]"]
    assert chunks[0]["choices"][0]["delta"] == {"role": "assistant"}
    assert len({c["id"] for c in chunks}) == 1
    progress = [json.loads(data) for name, data in frames if name == "hermes.tool.progress"]
    assert [p["status"] for p in progress] == ["running", "completed"] and progress[0]["tool"] == "terminal"
    text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
    assert text == "\n\nThe command printed: hi"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop" and "usage" in chunks[-1]
    assert frames[-1] == (None, "[DONE]")


def test_idempotency_key_replays_and_refuses_another_body(api) -> None:
    client, log = api([{"text": "once"}])
    body = {"messages": [{"role": "user", "content": "do it once"}]}
    first = client.call("POST", "/v1/chat/completions", body, headers={"Idempotency-Key": "k1"})
    again = client.call("POST", "/v1/chat/completions", body, headers={"Idempotency-Key": "k1"})
    assert json.loads(first[2])["choices"][0]["message"]["content"] == "once"
    assert json.loads(again[2])["choices"][0]["message"]["content"] == "once"
    assert first[1]["x-hermes-session-id"] == again[1]["x-hermes-session-id"]
    assert len(model_calls(log)) == 1
    other = client.call("POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "else"}]},
                        headers={"Idempotency-Key": "k1"})
    assert other[0] == 409 and json.loads(other[2])["error"]["code"] == "admission_conflict"


def test_responses_plain_stored_streamed_deleted(api) -> None:
    client, _log = api([{"text": "Plain answer."}, {"text": "Streamed answer."}])
    status, _headers, body = client.call("POST", "/v1/responses", {"input": "hello"})
    result = json.loads(body)
    assert status == 200 and result["id"].startswith("resp_") and result["status"] == "completed"
    assert result["output"][0]["content"][0] == {"type": "output_text", "text": "Plain answer."}
    assert json.loads(client.call("GET", f"/v1/responses/{result['id']}")[2]) == result
    status, _headers, body = client.call("POST", "/v1/responses", {"input": "more", "stream": True,
                                                                  "previous_response_id": result["id"]})
    frames = sse(body)
    names = [name for name, _data in frames if name != ":"]
    assert names[:2] == ["response.created", "response.output_item.added"]
    assert names[-3:] == ["response.output_text.done", "response.output_item.done", "response.completed"]
    events = [json.loads(data) for name, data in frames if name not in (":", None)]
    assert [e["sequence_number"] for e in events] == list(range(len(events)))
    assert events[-1]["response"]["output"][0]["content"][0]["text"] == "Streamed answer."
    deleted = client.call("DELETE", f"/v1/responses/{result['id']}")
    assert json.loads(deleted[2]) == {"id": result["id"], "object": "response", "deleted": True}
    gone = client.call("GET", f"/v1/responses/{result['id']}")
    assert gone[0] == 404 and json.loads(gone[2])["error"]["message"] == f"Response not found: {result['id']}"


def test_over_the_cap_answers_429(api) -> None:
    client, _log = api([{"text": "slow", "delay": 2}], "gateway:\n  api_server:\n    max_concurrent_runs: 1\n")
    results: list[int] = []
    slow = threading.Thread(target=lambda: results.append(client.call(
        "POST", "/v1/chat/completions", {"messages": [{"role": "user", "content": "slow one"}]})[0]))
    slow.start()
    time.sleep(0.5)
    status, headers, body = client.call("POST", "/v1/chat/completions",
                                        {"messages": [{"role": "user", "content": "second"}]})
    slow.join(30)
    assert status == 429 and headers["retry-after"] == "1"
    assert json.loads(body)["error"] == {"message": "Too many concurrent runs (max 1)", "type": "rate_limit_error",
                                         "param": None, "code": "rate_limit_exceeded"}
    assert results == [200]


def test_runs_start_stream_report_replay_and_stop(api) -> None:
    """`/v1/runs` as `main` (captures 60-68): 202 with a run id, an event stream replayed from the
    start and closed after `run.completed`, the run's record, an idempotent replay, and a stop."""
    client, _log = api([{"text": "Run completed reply."}, {"text": "never", "delay": 5}])
    status, _headers, body = client.call("POST", "/v1/runs", {"input": "go"}, headers={"Idempotency-Key": "k1"})
    created = json.loads(body)
    assert status == 202 and created["status"] == "started" and created["replayed"] is False
    run = created["run_id"]
    assert run.startswith("run_") and len(run) == 36
    status, _headers, body = client.call("GET", f"/v1/runs/{run}/events")
    text = body.decode()
    assert text.startswith(": open\n\n") and text.endswith(": stream closed\n\n")
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    assert "".join(e["delta"] for e in events if e["event"] == "message.delta") == "Run completed reply."
    assert events[-1]["event"] == "run.completed" and events[-1]["output"] == "Run completed reply."
    assert [e["seq"] for e in events] == list(range(len(events)))
    record = json.loads(client.call("GET", f"/v1/runs/{run}")[2])
    assert record["object"] == "hermes.run" and record["status"] == "completed" and record["session_id"] == run
    status, headers, body = client.call("POST", "/v1/runs", {"input": "go"}, headers={"Idempotency-Key": "k1"})
    assert status == 202 and headers["idempotency-replayed"] == "true" and json.loads(body)["run_id"] == run
    assert client.call("POST", "/v1/runs", {"input": "other"}, headers={"Idempotency-Key": "k1"})[0] == 409
    slow = json.loads(client.call("POST", "/v1/runs", {"input": "slow"})[2])["run_id"]
    time.sleep(1.0)
    stopping = json.loads(client.call("POST", f"/v1/runs/{slow}/stop")[2])
    assert stopping["status"] == "stopping"
    deadline = time.monotonic() + 20
    while json.loads(client.call("GET", f"/v1/runs/{slow}")[2])["status"] != "cancelled":
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert client.call("GET", "/health/detailed", auth=False)[0] == 401
    detailed = json.loads(client.call("GET", "/health/detailed")[2])
    assert detailed["status"] == "ok" and detailed["readiness"]["status"] == "ready"


def test_a_running_run_takes_steer_text_at_its_next_step(api) -> None:
    """`main`'s `POST /v1/runs/{id}/steer` (`api_server_runs._handle_steer_run`): while the turn runs, the text
    reaches the model at its next step and the run's events say `run.steered`; empty text is 400, a finished run
    409, an unknown one 404."""
    client, log = api([{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}], "delay": 3},
                       {"text": "Adjusted."}])
    run = json.loads(client.call("POST", "/v1/runs", {"input": "list files"})[2])["run_id"]
    def turn_calls() -> list[dict[str, Any]]:
        lines = log.read_text().splitlines() if log.exists() else []
        return [body for body in (json.loads(line)["body"] for line in lines) if body.get("tools")]

    deadline = time.monotonic() + 30
    while not turn_calls():     # the turn's first model call is in flight
        assert time.monotonic() < deadline
        time.sleep(0.05)
    status, _headers, body = client.call("POST", f"/v1/runs/{run}/steer", {"input": "  "})
    assert status == 400 and json.loads(body)["error"]["code"] == "invalid_steer_input"
    status, _headers, body = client.call("POST", f"/v1/runs/{run}/steer", {"message": "only the top folder"})
    assert (status, json.loads(body)) == (200, {"object": "hermes.run.steer", "run_id": run, "accepted": True})
    text = client.call("GET", f"/v1/runs/{run}/events")[2].decode()
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    assert "run.steered" in [e["event"] for e in events] and events[-1]["event"] == "run.completed"
    assert "only the top folder" in json.dumps(turn_calls()[-1]["messages"])
    status, _headers, body = client.call("POST", f"/v1/runs/{run}/steer", {"input": "late"})
    assert status == 409 and json.loads(body)["error"]["code"] == "run_not_accepting_steer"
    assert client.call("POST", "/v1/runs/run_nope/steer", {"input": "x"})[0] == 404


def test_a_session_id_that_could_name_a_file_outside_the_sessions_directory_is_refused(api) -> None:
    """`main` ea1372d2af (security): `X-Hermes-Session-Id` is refused before anything is read under it when it
    could leave the sessions directory as a file name, or is over 256 characters; nothing reaches the model."""
    client, log = api([{"text": "never sent"}])
    for named, message in (("../../etc/passwd", "Invalid session ID"), ("a/b", "Invalid session ID"),
                           ("C:evil", "Invalid session ID"), ("x" * 257, "Session ID too long")):
        status, _headers, body = client.call("POST", "/v1/chat/completions", {
            "messages": [{"role": "user", "content": "hi"}]}, headers={"X-Hermes-Session-Id": named})
        assert status == 400, named
        assert json.loads(body) == {"error": {"message": message, "type": "invalid_request_error"}}
    assert model_calls(log) == []


def test_an_agent_error_is_masked_before_it_leaves_the_api(api) -> None:
    """`main` dbbd1d0f48 (security): a turn's error text crosses the HTTP boundary only after secret redaction, in
    the plain reply, its `X-Hermes-Error` header and the streamed final chunk alike."""
    secret = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6"
    client, _log = api([{"status": 400, "error": f"bad request for key {secret}"}] * 8)
    status, headers, body = client.call("POST", "/v1/chat/completions", {
        "messages": [{"role": "user", "content": "hi"}]})
    seen = body.decode() + json.dumps(dict(headers))
    assert status == 200 and "The model call failed" in seen
    status, _headers, body = client.call("POST", "/v1/chat/completions", {
        "stream": True, "messages": [{"role": "user", "content": "hi again"}]})
    seen += body.decode()
    assert "error" in seen and secret not in seen, seen


def test_a_turn_whose_conversation_cannot_open_is_answered(api) -> None:
    """A model route that fails before the turn starts (a provider this build does not serve) is a failed reply
    with its reason, plain and streamed, not a request left waiting: the turn's end arrives without a start."""
    client, log = api([], provider="not-a-provider")
    status, headers, body = client.call("POST", "/v1/chat/completions", {
        "messages": [{"role": "user", "content": "hi"}]})
    reply = json.loads(body)
    assert status == 200 and headers["x-hermes-completed"] == "false"
    assert reply["choices"][0]["finish_reason"] == "error"
    assert "not-a-provider" in reply["choices"][0]["message"]["content"]
    status, _headers, body = client.call("POST", "/v1/chat/completions", {
        "stream": True, "messages": [{"role": "user", "content": "hi again"}]})
    assert status == 200 and body.decode().rstrip().endswith("data: [DONE]")
    assert not log.exists()


@pytest.mark.parametrize("configured", [True, False])
def test_a_conversation_runs_in_the_terminal_directory_never_the_profile_home(api, tmp_path: Path,
                                                                              configured: bool) -> None:
    """`main`'s gateway runs its conversations in `TERMINAL_CWD`: `terminal.cwd` when set, else (local backend)
    the account's home (`run_bootstrap._start_gateway_resolve_terminal_cwd`). Running them in the profile home put
    the agent's relative writes, and a checkpoint's snapshot, beside the profile's databases."""
    work = tmp_path / "work"
    work.mkdir()
    client, _log = api([{"text": "ok"}], config=f"terminal:\n  cwd: {work}\n" if configured else "")
    status, _headers, _body = client.call("POST", "/v1/chat/completions", {
        "messages": [{"role": "user", "content": "where"}]})
    assert status == 200
    with sqlite3.connect(tmp_path / "home" / "state.db") as db:
        stored = db.execute("SELECT cwd FROM sessions WHERE source = 'api_server'").fetchall()
    assert stored == [(str(work) if configured else os.environ["HOME"],)]


def test_a_placeholder_key_keeps_the_api_closed(tmp_path: Path) -> None:
    """`main` 683059feb5 (security): an `API_SERVER_KEY` that is a placeholder or too short does not open the API;
    the log says why. Here the gateway starts without it."""
    home = tmp_path / "home"
    home.mkdir()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    (home / ".env").write_text(f"API_SERVER_KEY=changeme\nAPI_SERVER_PORT={port}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
    proc = subprocess.Popen([HERMES, "gateway", "run"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        log = home / "logs" / "gateway.log"
        _until(lambda: log.exists() and "Press Ctrl+C to stop" in log.read_text(), proc, "the gateway did not start")
        assert "Refusing to start: API_SERVER_KEY is a placeholder" in log.read_text()
        with pytest.raises(OSError):
            Client(port).call("GET", "/health", auth=False)
    finally:
        proc.terminate()
        proc.wait(timeout=20)
