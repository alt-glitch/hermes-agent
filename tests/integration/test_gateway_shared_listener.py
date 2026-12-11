"""Webhook platforms of several profiles on one gateway (`main`'s shared ingress,
`gateway/platforms/shared_ingress.py`): the real `hermes gateway run` from the default profile of a
root with a named profile `work`, both with an SMS number on the same webhook port, a Twilio stand-in
per account, `tests/e2e/fake_provider.py` as the model.

What a user with two profiles observes: the default profile's number is answered on its own port as
before; `work`'s number, which cannot bind the same port, is reached on the gateway's one listener
at `/p/work/webhooks/twilio`, is checked against `work`'s own Twilio token (a post signed with the
default's is refused) and answered from `work`'s account; an unknown profile's path is a 404.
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

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import HERMES, fake_provider, free_port, log_says, user_texts
from twilio_standin import StandIn, text

pytestmark = pytest.mark.platforms("posix")
KEY = "test-key-0123456789abcdef"
PUBLIC = "https://sms.example.com"


def _profile(home: Path, model: int, standin: StandIn, number: str, port: int, path: str, api: int | None) -> None:
    home.mkdir(parents=True, exist_ok=True)
    config = (f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{model}/v1\n"
              f"platforms:\n  sms:\n    extra:\n      base_url: {standin.url}\n")
    (home / "config.yaml").write_text(config)
    env = {"OPENAI_API_KEY": "sk-fake", "TWILIO_ACCOUNT_SID": standin.account, "TWILIO_AUTH_TOKEN": standin.token,
           "TWILIO_PHONE_NUMBER": number, "SMS_WEBHOOK_PORT": str(port), "SMS_WEBHOOK_URL": PUBLIC + path,
           "SMS_ALLOWED_USERS": "+15550001111", "SMS_HOME_CHANNEL": "+15550001111"}
    if api is not None:
        env |= {"API_SERVER_KEY": KEY, "API_SERVER_PORT": str(api)}
    (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))


@pytest.fixture
def root(tmp_path: Path) -> Iterator[tuple[Path, StandIn, StandIn, int, int]]:
    server = fake_provider.serve([{"text": "from somewhere"}] * 4, tmp_path / "requests.jsonl")
    model = server.server_address[1]
    default, work = StandIn("ACdefault", "default-token"), StandIn("ACwork", "work-token")
    root, sms, api = tmp_path / "hermes", free_port(), free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TWILIO_", "SMS_", "API_SERVER"))}
    env |= {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
            "HOME": str(tmp_path)}
    _profile(root, model, default, "+15559990000", sms, "/webhooks/twilio", api)
    assert subprocess.run([HERMES, "profile", "create", "work"], env=env, capture_output=True).returncode == 0
    _profile(root / "profiles" / "work", model, work, "+15559990001", sms, "/p/work/webhooks/twilio", None)
    proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        yield root, default, work, sms, api
    finally:
        proc.terminate()
        proc.wait(timeout=30)
        for closer in (default.close, work.close, server.shutdown, server.server_close):
            closer()


def _wait(check, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition never held"
        time.sleep(0.1)


def test_a_named_profiles_number_is_served_on_the_one_listener(root, tmp_path: Path) -> None:
    home, default, work, sms, api = root
    log_says(home, "Press Ctrl+C to stop", timeout=40)
    log_says(home, "API server listening")
    log_says(home / "profiles" / "work", "served on the gateway's listener under /p/work/")   # work's own log
    shared = f"http://127.0.0.1:{api}/p/work/webhooks/twilio"
    assert text(shared, default.token, "wrong account", to="+15559990001",
                signed_url=PUBLIC + "/p/work/webhooks/twilio") == 403
    assert text(shared, work.token, "hello work", sid="SMw1", to="+15559990001",
                signed_url=PUBLIC + "/p/work/webhooks/twilio") == 200
    _wait(lambda: work.sent())
    assert [(m["From"], m["To"]) for m in work.sent()] == [("+15559990001", "+15550001111")]
    own = f"http://127.0.0.1:{sms}/webhooks/twilio"
    assert text(own, default.token, "hello default", sid="SMd1", signed_url=PUBLIC + "/webhooks/twilio") == 200
    _wait(lambda: default.sent())
    assert [(m["From"], m["To"]) for m in default.sent()] == [("+15559990000", "+15550001111")]
    assert sorted(user_texts(tmp_path / "requests.jsonl")) == ["hello default", "hello work"]
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{api}/p/nobody/webhooks/twilio",
                                                      data=b"x", method="POST"), timeout=10)
        raise AssertionError("an unknown profile's path was answered")
    except urllib.error.HTTPError as error:
        assert error.code == 404
    assert json.loads((home / "gateway_state.json").read_text())["served_profiles"] == ["default", "work"]
