"""`/api/sessions` on the real gateway (`hermes gateway run` with `API_SERVER_KEY`, `fake_provider.py` as the model).

What a REST client of `main`'s API does with it: reserve a session, run turns in it whole and streamed, read its
history a page at a time, rename, pin and hide it, fork it, lock its model, delete it. Shapes are judged against
`main` by `tests/differential/test_gateway_api_sessions_vs_main.py`; these tests hold what a user relies on
whether or not `main` is on the machine.
"""

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.e2e.test_gateway_api import Client, api, sse  # noqa: F401  (`api` is the gateway fixture)

pytestmark = pytest.mark.platforms("posix")
Start = Callable[..., tuple[Client, Path]]


def _json(reply: tuple[int, dict[str, str], bytes]) -> Any:
    return json.loads(reply[2])


def _turns(log: Path) -> list[dict[str, Any]]:
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if json.loads(line)["body"].get("tools")]


def test_a_reserved_session_runs_turns_and_keeps_its_history(api: Start) -> None:  # noqa: F811 (the imported fixture)
    client, log = api([{"text": "Hi there."}, {"text": "Again."}])
    created = client.call("POST", "/api/sessions", {"id": "s1", "title": "Plans", "system_prompt": "Be brief."})
    row = _json(created)["session"]
    assert created[0] == 201 and (row["id"], row["source"], row["title"], row["message_count"]) == (
        "s1", "api_server", "Plans", 0) and row["has_system_prompt"] is True
    status, headers, body = client.call("POST", "/api/sessions/s1/chat", {"message": "Hello"})
    reply = json.loads(body)
    assert status == 200 and headers["x-hermes-session-id"] == "s1"
    assert reply["object"] == "hermes.session.chat.completion" and reply["status"] == "completed"
    assert reply["message"] == {"role": "assistant", "content": "Hi there."}
    # The reserved row got the agent's own prompt at its first turn, not an empty one.
    system = _turns(log)[0]["messages"][0]
    assert system["role"] == "system" and len(system["content"]) > 200
    client.call("POST", "/api/sessions/s1/chat", {"input": "More"})
    assert [(m["role"], m["content"]) for m in _turns(log)[1]["messages"][1:]] == [
        ("user", "Hello"), ("assistant", "Hi there."), ("user", "More")]
    page = _json(client.call("GET", "/api/sessions/s1/messages"))
    assert [(m["role"], m["content"], m["display_kind"]) for m in page["data"]] == [
        ("user", "Hello", None), ("assistant", "Hi there.", None), ("user", "More", None),
        ("assistant", "Again.", None)]
    assert page["pagination"] == {"limit": 500, "offset": 0, "order": "latest", "returned": 4, "has_more": False,
                                  "next_cursor": None}
    newest = _json(client.call("GET", "/api/sessions/s1/messages?order=latest&limit=2"))
    assert [m["content"] for m in newest["data"]] == ["More", "Again."] and newest["pagination"]["has_more"]
    older = _json(client.call("GET", "/api/sessions/s1/messages?before_cursor="
                              + newest["pagination"]["next_cursor"]))
    assert [m["content"] for m in older["data"]] == ["Hello", "Hi there."]
    one = _json(client.call("GET", f"/api/sessions/s1/messages/{page['data'][1]['id']}"))
    assert one["object"] == "hermes.message" and one["data"]["content"] == "Hi there."
    session = _json(client.call("GET", "/api/sessions/s1"))["session"]
    assert session["message_count"] == 4 and session["title"] == "Plans" and session["model"] == "fake-model"


def test_instructions_apply_through_tools_and_expire_before_the_next_turn(api: Start) -> None:  # noqa: F811
    client, log = api([{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                       {"text": "Bonjour"}, {"text": "Hola"}, {"text": "Hi"}])
    client.call("POST", "/api/sessions", {"id": "languages"})
    endpoint = "/api/sessions/languages/chat"
    first = {"message": "Read the greeting", "system_message": "Use French.", "instructions": "Ignored."}
    assert client.call("POST", endpoint + "/stream", first)[0] == 200
    assert client.call("POST", endpoint, {"message": "Again", "instructions": "Use Spanish."})[0] == 200
    assert client.call("POST", endpoint, {"message": "Once more"})[0] == 200

    systems = [turn["messages"][0]["content"] for turn in _turns(log)]
    assert len(systems) == 4
    plain = systems[-1]
    assert all(text not in plain for text in ("Use French.", "Ignored.", "Use Spanish."))
    assert systems[:3] == [plain + "\n\nUse French."] * 2 + [plain + "\n\nUse Spanish."]
    history = _json(client.call("GET", "/api/sessions/languages/messages"))
    assert [m["content"] for m in history["data"] if m["role"] == "user"] == [
        "Read the greeting", "Again", "Once more"]


def test_patch_fork_list_and_delete(api: Start) -> None:  # noqa: F811 (the imported fixture)
    client, _log = api([{"text": "Hi there."}])
    client.call("POST", "/api/sessions", {"id": "s1", "title": "Plans"})
    client.call("POST", "/api/sessions/s1/chat", {"message": "Hello"})
    patched = _json(client.call("PATCH", "/api/sessions/s1", {"title": "Trip", "pinned": True}))["session"]
    assert patched["title"] == "Trip" and patched["pinned"] is True
    refused = client.call("PATCH", "/api/sessions/s1", {"color": "red"})
    assert refused[0] == 400 and _json(refused)["error"]["code"] == "unsupported_session_field"
    forked = client.call("POST", "/api/sessions/s1/fork", {"id": "s1b"})
    assert forked[0] == 201
    fork = _json(forked)["session"]
    assert fork["title"] == "Trip #2" and fork["parent_session_id"] == "s1" and fork["message_count"] == 2
    assert _json(client.call("GET", "/api/sessions/s1"))["session"]["end_reason"] == "branched"
    assert [m["content"] for m in _json(client.call("GET", "/api/sessions/s1b/messages"))["data"]] == [
        "Hello", "Hi there."]
    assert client.call("POST", "/api/sessions/s1/fork", {"id": "s1b"})[0] == 409
    listed = _json(client.call("GET", "/api/sessions"))
    assert [row["id"] for row in listed["data"]] == ["s1b", "s1"] and listed["data"][1]["preview"] == "Hello"
    assert [row["id"] for row in _json(client.call("GET", "/api/sessions?title=Trip"))["data"]] == ["s1"]
    client.call("PATCH", "/api/sessions/s1b", {"hidden": True})
    assert [row["id"] for row in _json(client.call("GET", "/api/sessions"))["data"]] == ["s1"]
    deleted = _json(client.call("DELETE", "/api/sessions/s1b"))
    assert deleted == {"object": "hermes.session.deleted", "id": "s1b", "deleted": True}
    assert client.call("GET", "/api/sessions/s1b")[0] == 404
    again = client.call("POST", "/api/sessions", {"id": "s1b"})
    assert again[0] == 409 and _json(again)["error"]["code"] == "session_deleted"


def test_streamed_turn_events(api: Start) -> None:  # noqa: F811 (the imported fixture)
    client, _log = api([{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                        {"text": "It printed hi."}])
    client.call("POST", "/api/sessions", {"id": "s1"})
    status, headers, body = client.call("POST", "/api/sessions/s1/chat/stream", {"message": "Run echo hi"},
                                        headers={"X-Hermes-Session-Key": "chan-1"})
    assert status == 200 and headers["content-type"] == "text/event-stream"
    assert headers["x-hermes-session-id"] == "s1" and headers["x-hermes-session-key"] == "chan-1"
    events = [(name, json.loads(data)) for name, data in sse(body) if name != ":"]
    assert [data["seq"] for _, data in events] == list(range(1, len(events) + 1))
    assert len({data["run_id"] for _, data in events}) == 1 and all(d["session_id"] == "s1" for _, d in events)
    assert "".join(data["delta"] for name, data in events if name == "assistant.delta") == "\n\nIt printed hi."
    events = [event for event in events if event[0] != "assistant.delta"]
    assert [name for name, _ in events] == ["run.started", "message.started", "tool.started", "tool.completed",
                                            "assistant.completed", "run.completed", "done"]
    started = events[2][1]
    assert (started["tool_name"], started["preview"]) == ("terminal", "echo hi")
    assert started["args"] == {"command": "echo hi"}
    assert events[4][1]["content"] == "It printed hi." and events[4][1]["completed"] is True
    made = events[5][1]["messages"]
    assert [m["role"] for m in made] == ["assistant", "tool", "assistant"] and made[2]["content"] == "It printed hi."


def test_model_lock_holds_every_later_turn(api: Start) -> None:  # noqa: F811 (the imported fixture)
    client, log = api([{"text": "one"}, {"text": "two"}])
    client.call("POST", "/api/sessions", {"id": "s1"})
    client.call("POST", "/api/sessions/s1/chat", {"message": "first"})
    locked = _json(client.call("POST", "/api/sessions/s1/model", {"model": "fake-model-2", "provider": "custom"}))
    assert locked == {"object": "hermes.session.model_lock", "session_id": "s1", "runtime": {
        "provider": "custom", "model": "fake-model-2", "route_source": "raw_request",
        "requested": {"provider": "custom", "model": "fake-model-2"}, "model_lock": "accepted"}}
    reply = _json(client.call("POST", "/api/sessions/s1/chat", {"message": "second"}))
    assert reply["runtime"]["route_source"] == "session_model_lock" and reply["runtime"]["model_lock"] == "accepted"
    assert [body["model"] for body in _turns(log)] == ["fake-model", "fake-model-2"]
    refused = client.call("POST", "/api/sessions/s1/model", {})
    assert refused[0] == 400 and _json(refused)["error"]["code"] == "missing_model"


def test_refusals(api: Start) -> None:  # noqa: F811 (the imported fixture)
    client, _log = api([{"text": "slow", "delay": 2}], "gateway:\n  api_server:\n    max_concurrent_runs: 1\n")
    assert client.call("GET", "/api/sessions", auth=False)[0] == 401
    missing = client.call("GET", "/api/sessions/nope")
    assert _json(missing) == {"error": {"message": "Session not found: nope", "type": "invalid_request_error",
                                        "param": None, "code": "session_not_found"}}
    assert _json(client.call("POST", "/api/sessions", {"id": "a/b"}))["error"]["code"] == "invalid_session_id"
    browser = _json(client.call("POST", "/api/sessions", {"source": "browser"}))["session"]
    assert browser["source"] == "hermes_browser" and browser["id"].startswith("api_")
    owned = client.call("POST", f"/api/sessions/{browser['id']}/chat", {"message": "hi"})
    assert owned[0] == 409 and _json(owned)["error"]["code"] == "permission_denied"
    client.call("POST", "/api/sessions", {"id": "s1"})
    results: list[int] = []
    slow = threading.Thread(target=lambda: results.append(client.call(
        "POST", "/api/sessions/s1/chat", {"message": "slow one"})[0]))
    slow.start()
    time.sleep(0.5)
    capped = client.call("POST", "/api/sessions/s1/chat", {"message": "second"})
    busy = client.call("DELETE", "/api/sessions/s1")
    slow.join(30)
    assert capped[0] == 429 and capped[1]["retry-after"] == "1"
    assert busy[0] == 409 and _json(busy)["error"]["code"] == "session_active_turn"
    assert results == [200]
