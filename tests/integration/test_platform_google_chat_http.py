"""Google Chat's HTTP push mode through the real gateway process: Chat posts each event to
`POST /api/platforms/google_chat/events` on the gateway's API listener with a Google-signed ID token,
as `main`'s API server served it (`gateway/platforms/api_server.py` `_handle_platform_event_callback`,
`plugins/platforms/google_chat/adapter.py` `verify_http_event_request`). `google_chat_standin.py` plays
Google (OAuth, the Chat API, the token-signing certificates, and the ID tokens Chat signs pushes with);
`tests/e2e/fake_provider.py` is the model.

What a Chat app owner observes: a signed push is answered once, in the "Hermes is thinking…" message,
also when Chat posts it again; a push without a token, signed by another key, expired, for another URL,
from another issuer or another service account is refused 401 with `main`'s code, a body that is not a
JSON object 400, all in `main`'s error envelope; Google's certificates are fetched once for all of it;
a named profile's app is reached at `/p/<profile>/api/platforms/google_chat/events` with its own audience.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("cryptography", reason="the google-chat extra is not installed")
sys.path.insert(0, str(Path(__file__).parent))
from google_chat_standin import PUSHER, StandIn, chat_event
from platform_world import HERMES, World, fake_provider, free_port, log_says, user_texts

pytestmark = pytest.mark.platforms("posix")
THINKING = "Hermes is thinking…"
KEY = "test-key-0123456789abcdef"
ROUTE = "/api/platforms/google_chat/events"
PUBLIC = "https://chat.example.com"


def _env(standin: StandIn, root: Path, audience: str, api: int | None) -> dict[str, str]:
    key = root / "sa.json"
    key.write_text(json.dumps(standin.service_account()))
    env = {"GOOGLE_CHAT_HTTP_EVENTS_URL": audience, "GOOGLE_CHAT_HTTP_EVENTS_SERVICE_ACCOUNT_EMAIL":
           f"someone@example.com, {PUSHER.upper()}", "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON": str(key),
           "GOOGLE_CHAT_ALLOWED_USERS": "ada@example.com"}
    return env | ({"API_SERVER_KEY": KEY, "API_SERVER_PORT": str(api)} if api is not None else {})


def _config(standin: StandIn) -> str:
    return (f"platforms:\n  google_chat:\n    home_channel: 'spaces/DM1'\n    extra:\n      chat_url: {standin.url}\n"
            f"      certs_url: {standin.url}/oauth2/v1/certs\n")


def _post(url: str, body: bytes, token: str | None, *, method: str = "POST") -> tuple[int, Any]:
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    request = urllib.request.Request(url, data=body if method == "POST" else None, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            return answer.status, json.loads(answer.read() or b"null")
    except urllib.error.HTTPError as error:
        raw = error.read()
        try:
            return error.code, json.loads(raw or b"null")
        except ValueError:
            return error.code, raw.decode()


def _refused(status: int, message: str, code: str) -> tuple[int, Any]:
    return status, {"error": {"message": message, "type": "invalid_request_error", "param": None, "code": code}}


def _state(root: Path, platform: str) -> str | None:
    try:
        return json.loads((root / "gateway_state.json").read_text())["platforms"][platform]["state"]
    except (OSError, ValueError, KeyError):
        return None


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[World, StandIn]]:
    world, standin = World(tmp_path), StandIn()
    world.closers.append(standin.close)
    yield world, standin
    world.close()


def test_a_signed_push_is_answered_once_and_bad_tokens_are_refused(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    api = free_port()
    audience = PUBLIC + ROUTE
    home, log = gateway.gateway([{"text": "**Done.**", "delay": 1.0}], config=_config(standin),
                                env=_env(standin, gateway.root, audience, api), strip=("GOOGLE_", "API_SERVER"))
    log_says(home, "API server listening")
    log_says(home, "google_chat connected as")
    url = f"http://127.0.0.1:{api}{ROUTE}"
    event = json.dumps(chat_event("remind me at 5", name="spaces/DM1/messages/m-ada-http-1")).encode()
    bad = "Invalid platform event authorization"
    from cryptography.hazmat.primitives.asymmetric import rsa

    stranger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert _post(url, event, None) == _refused(401, bad, "missing_google_bearer")
    for token in (standin.id_token(audience, key=stranger), standin.id_token(audience, issued=time.time() - 7200),
                  standin.id_token(PUBLIC + "/other"), standin.id_token(audience, issuer="https://evil.example"),
                  standin.id_token(audience, kid="rotated-away"), "not.a.token"):
        assert _post(url, event, token) == _refused(401, bad, "invalid_google_bearer")
    assert _post(url, event, standin.id_token(audience, email="intruder@example.com")) == \
        _refused(401, bad, "unexpected_google_bearer_identity")
    good = standin.id_token(audience)
    assert _post(url, b"{not json", good) == _refused(400, "Invalid JSON in platform event", "invalid_json")
    assert _post(url, b"[1]", good) == _refused(400, "Platform event must be a JSON object", "invalid_request")
    assert _post(url, b"", good, method="GET")[0] == 405

    assert _post(url, event, good) == (200, {})
    [marker] = standin.wait(lambda: [m for m in standin.posted() if m.edits])
    assert _post(url, event, standin.id_token(audience)) == (200, {})   # Chat posts it again
    time.sleep(1.0)
    assert [m.body["text"] for m in standin.posted()] == [THINKING]
    assert marker.edits == ["*Done.*"] and marker.reply_option is None
    assert user_texts(log) == ["remind me at 5"]
    assert standin.cert_fetches == 1   # kept for five minutes, as `main` kept them
    assert "agent:main:google_chat:dm:spaces/DM1" in json.loads((home / "sessions" / "sessions.json").read_text())


def test_a_named_profiles_app_is_reached_under_its_prefix(tmp_path: Path) -> None:
    standin = StandIn()
    server = fake_provider.serve([{"text": "from work"}], tmp_path / "requests.jsonl")
    root, api = tmp_path / "hermes", free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "GOOGLE_", "API_SERVER"))}
    env |= {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
            "HOME": str(tmp_path)}
    model = (f"model:\n  provider: custom\n  default: fake-model\n"
             f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    audiences = {"default": PUBLIC + ROUTE, "work": f"{PUBLIC}/p/work{ROUTE}"}
    proc = None
    try:
        root.mkdir()
        assert subprocess.run([HERMES, "profile", "create", "work"], env=env, capture_output=True).returncode == 0
        for name, home in (("default", root), ("work", root / "profiles" / "work")):
            (home / "config.yaml").write_text(model + _config(standin))
            values = {"OPENAI_API_KEY": "sk-fake"} | _env(standin, home, audiences[name],
                                                           api if name == "default" else None)
            (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        log_says(root, "API server listening", timeout=40)
        log_says(root, "Now serving profile 'work'", timeout=40)
        event = json.dumps(chat_event("hello work", name="spaces/DM1/messages/m-work-1")).encode()
        shared = f"http://127.0.0.1:{api}/p/work{ROUTE}"
        refused = _refused(401, "Invalid platform event authorization", "invalid_google_bearer")
        deadline = time.monotonic() + 30
        while _state(root, "work:google_chat") != "connected":
            assert time.monotonic() < deadline, "work's Google Chat never connected"
            time.sleep(0.2)
        while (answer := _post(shared, event, standin.id_token(audiences["work"])))[0] == 503:   # not listening yet
            assert time.monotonic() < deadline, "work's Google Chat never connected"
            time.sleep(0.2)
        assert answer == (200, {})
        assert _post(shared, event, standin.id_token(audiences["default"])) == refused   # the default's audience
        assert _post(f"http://127.0.0.1:{api}{ROUTE}", event, standin.id_token(audiences["work"])) == refused
        standin.wait(lambda: [m for m in standin.posted() if m.edits == ["from work"]])
        assert user_texts(tmp_path / "requests.jsonl") == ["hello work"]
        keys = json.loads((root / "sessions" / "sessions.json").read_text())   # the launch home's index
        assert "agent:work:google_chat:dm:spaces/DM1" in keys and "agent:main:google_chat:dm:spaces/DM1" not in keys
    finally:
        if proc is not None:
            proc.terminate()
            proc.wait(timeout=30)
        for closer in (standin.close, server.shutdown, server.server_close):
            closer()
