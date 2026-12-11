"""Microsoft Graph change notifications through the real gateway process: this test plays Graph (its
subscription handshake and its notification batches, shaped as Graph's change-notification docs and
`main`'s `gateway/platforms/msgraph_webhook.py` define them), `tests/e2e/fake_provider.py` is the model.

What a user of the Graph listener sees: Graph's validation handshake gets its token back as text; a
notification with the right `clientState` for an accepted resource reaches the agent once, also when
Graph delivers it again, and the answer is logged; a forged batch is 403, an unknown resource or a
malformed body is 400, a request from outside the allowed networks is 403 and reaches nothing; without
`client_state`, or bound to every interface without a source allowlist, the listener stays down and
says why.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
STATE = "a" * 64


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def _call(port: int, path: str, body: dict[str, Any] | None = None) -> tuple[int, str]:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method="GET" if body is None
                                     else "POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def _notification(id_: str, *, state: str = STATE, resource: str = "communications/onlineMeetings/abc") -> dict:
    return {"id": id_, "subscriptionId": "sub-1", "changeType": "updated", "resource": resource,
            "clientState": state, "tenantId": "t", "subscriptionExpirationDateTime": "2026-12-12T00:00:00Z"}


def _start(world: World, steps: list[dict[str, Any]], env: dict[str, str]) -> tuple[Path, Path, int]:
    port = free_port()
    config = (f"platforms:\n  msgraph_webhook:\n    home_channel: 'msgraph:sub-1'\n    extra:\n      host: 127.0.0.1\n"
              f"      port: {port}\n      prompt: 'Graph says {{change_type}} on {{resource}}'\n")
    home, log = world.gateway(steps, config=config, env={"MSGRAPH_WEBHOOK_ALLOW_ALL_USERS": "true", **env},
                              strip=("MSGRAPH_",))
    return home, log, port


def test_handshake_and_a_notification_once(world: World) -> None:
    home, log, port = _start(world, [{"text": "Noted the meeting change."}], {
        "MSGRAPH_WEBHOOK_CLIENT_STATE": STATE, "MSGRAPH_WEBHOOK_ACCEPTED_RESOURCES": "communications/onlineMeetings*"})
    log_says(home, "[msgraph_webhook] Listening on")
    assert _call(port, "/msgraph/webhook?validationToken=Validation%3A%20Testing") == (200, "Validation: Testing")
    assert _call(port, "/msgraph/webhook")[0] == 400
    batch = {"value": [_notification("n-1")]}
    assert _call(port, "/msgraph/webhook", batch) == (202, "")
    log_says(home, "Response for msgraph:sub-1")
    assert _call(port, "/msgraph/webhook", batch) == (202, "")   # Graph's redelivery
    time.sleep(1.0)
    assert user_texts(log) == ["Graph says updated on communications/onlineMeetings/abc"]
    assert _call(port, "/msgraph/webhook", {"value": [_notification("n-2", state="forged")]})[0] == 403
    assert _call(port, "/msgraph/webhook", {"value": [_notification("n-3", resource="users/x/events")]})[0] == 400
    assert _call(port, "/msgraph/webhook", {"nope": []})[0] == 400
    status, health = _call(port, "/health")
    assert status == 200 and json.loads(health)["platform"] == "msgraph_webhook"
    time.sleep(0.5)
    assert len(user_texts(log)) == 1


def test_requests_from_outside_the_allowlist_are_refused(world: World) -> None:
    home, log, port = _start(world, [{"text": "never"}], {"MSGRAPH_WEBHOOK_CLIENT_STATE": STATE,
                                                          "MSGRAPH_WEBHOOK_ALLOWED_SOURCE_CIDRS": "52.96.0.0/14,bad"})
    text = log_says(home, "[msgraph_webhook] Listening on")
    assert "Ignoring invalid allowed_source_cidrs entry: 'bad'" in text
    assert _call(port, "/msgraph/webhook", {"value": [_notification("n-1")]})[0] == 403
    assert _call(port, "/msgraph/webhook?validationToken=x")[0] == 403
    time.sleep(0.5)
    assert user_texts(log) == []


def test_without_a_client_state_or_on_a_public_bind_it_stays_down(world: World) -> None:
    home, _log, _port = _start(world, [], {"MSGRAPH_WEBHOOK_ENABLED": "true"})
    assert "Refusing to start without extra.client_state configured" in log_says(home, "stays down")
    port = free_port()
    config = (f"platforms:\n  msgraph_webhook:\n    enabled: true\n    extra:\n      port: {port}\n"
              f"      client_state: {STATE}\n")
    other, _ = world.gateway([], config=config, env={}, name="public", strip=("MSGRAPH_",))
    assert "binding to None requires extra.allowed_source_cidrs" in log_says(other, "stays down")
