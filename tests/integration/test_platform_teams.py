"""Microsoft Teams through the real gateway process, against a local stand-in for Azure AD, the Bot
Framework's signing keys and its connector (`teams_standin.py`); this test plays Teams posting signed
activities, `tests/e2e/fake_provider.py` is the model.

What a Teams user sees: a direct message is answered once, as Markdown, in reply to it, also when the
Bot Framework posts the same activity again; an activity without a valid Bot Framework token is
refused and reaches nobody; with `require_mention` a group chat message that does not mention the
bot is ignored and one that does is answered without the `<at>` tag; a channel thread's answer lands
in the thread; a throttled reply is waited out and arrives once; buttons are an Adaptive Card whose
press acts; pictures are fetched and files go out as attachments; a rejected client secret keeps
Teams down and says why.
"""

import base64
import json
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("microsoft_teams.api", reason="the teams extra is not installed")
sys.path.insert(0, str(Path(__file__).parent))
from platform_world import World, free_port, log_says, user_texts
from teams_standin import APP_ID, SECRET, TENANT, StandIn, activity, deliver

pytestmark = pytest.mark.platforms("posix")


def test_sdk_import_leaves_the_working_directory_environment_alone(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("HERMES_TEAMS_DOTENV_TEST=from_cwd\n")
    subprocess.run([sys.executable, "-c", """
import os
import dotenv

load = dotenv.load_dotenv
os.environ.pop("PYTHON_DOTENV_DISABLED", None)
os.environ.pop("HERMES_TEAMS_DOTENV_TEST", None)
from hermes.gateway.platforms.teams import sdk

assert "HERMES_TEAMS_DOTENV_TEST" not in os.environ
assert dotenv.load_dotenv is load
assert dotenv.load_dotenv(".env")
assert os.environ["HERMES_TEAMS_DOTENV_TEST"] == "from_cwd"
"""], cwd=tmp_path, check=True, timeout=30)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[World, StandIn]]:
    world, standin = World(tmp_path), StandIn()
    world.closers.append(standin.close)
    for name, value in standin.proxy_env().items():   # msal reaches Azure AD (by its name) through the stand-in
        monkeypatch.setenv(name, value)
    yield world, standin
    world.close()


def _start(world: World, standin: StandIn, steps: list[dict[str, Any]], *, secret: str = SECRET,
           extra: str = "") -> tuple[Path, Path, int]:
    port = free_port()
    env = {"TEAMS_CLIENT_ID": APP_ID, "TEAMS_CLIENT_SECRET": secret, "TEAMS_TENANT_ID": TENANT,
           "TEAMS_HOST": "127.0.0.1", "TEAMS_PORT": str(port), "TEAMS_ALLOWED_USERS": "aad-user-1"}
    config = (f"platforms:\n  teams:\n    home_channel: 'a:1personal'\n    extra:\n"
              f"      botframework_url: {standin.url}\n{extra}")
    home, log = world.gateway(steps, config=config, env=env, strip=("TEAMS_",))
    return home, log, port


def _wait[T](probe: Callable[[], T], timeout: float = 30) -> T:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := probe():
            return found
        time.sleep(0.05)
    raise AssertionError("the stand-in never saw what the test waited for")


def test_a_direct_message_is_answered_once_in_markdown(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log, port = _start(gateway, standin, [{"text": "**Done.** See `notes.md`"}])
    log_says(home, "teams connected as")
    log_says(home, "Webhook server listening")
    first = activity("remind me at 5", message_id="1700000000100", service_url=standin.url)
    assert deliver(port, first, standin.bearer())[0] == 200
    _wait(standin.sent)
    assert deliver(port, first, standin.bearer())[0] == 200   # the Bot Framework's redelivery
    time.sleep(1.0)
    [(conversation, sent)] = standin.sent()
    assert conversation == "a:1personal;messageid=1700000000100"
    assert sent["text"] == "**Done.** See `notes.md`"
    assert sent["from"] == {"id": APP_ID} and sent["conversation"] == {"id": conversation}
    assert standin.sent("typing")
    assert user_texts(log) == ["remind me at 5"]
    keys = json.loads((home / "sessions" / "sessions.json").read_text())
    assert "agent:main:teams:dm:a:1personal" in keys


def test_an_activity_without_a_valid_token_is_refused(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log, port = _start(gateway, standin, [{"text": "never"}])
    log_says(home, "Webhook server listening")
    from cryptography.hazmat.primitives.asymmetric import rsa

    forged = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    body = activity("let me in", service_url=standin.url)
    assert deliver(port, body, None)[0] == 401
    assert deliver(port, body, standin.bearer(key=forged))[0] == 401
    assert deliver(port, body, standin.bearer(audience="someone-else"))[0] == 401
    assert deliver(port, body, standin.bearer(service_url="https://evil.example/"))[0] == 401
    assert deliver(port, body, standin.bearer(issuer="https://evil.example"))[0] == 401
    time.sleep(1.0)
    assert user_texts(log) == [] and standin.sent() == []
    assert "inbound activity rejected" in (home / "logs" / "gateway.log").read_text()


def test_group_mentions_and_channel_threads(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, log, port = _start(gateway, standin, [{"text": "group answer"}, {"text": "thread answer"}],
                             extra="    require_mention: true\n")
    log_says(home, "Webhook server listening")
    group = "19:group@thread.v2"
    plain = activity("just chatting", conversation=group, kind="groupChat", service_url=standin.url)
    assert deliver(port, plain, standin.bearer())[0] == 200
    mention = activity("<at>Hermes</at> what is up?", conversation=group, kind="groupChat", service_url=standin.url,
                       entities=[{"type": "mention", "mentioned": {"id": f"28:{APP_ID}", "name": "Hermes"},
                                  "text": "<at>Hermes</at>"}])
    assert deliver(port, mention, standin.bearer())[0] == 200
    _wait(standin.sent)
    channel = "19:chan@thread.tacv2;messageid=1700000000500"
    post = activity("<at>Hermes</at> summarize", conversation=channel, kind="channel", message_id="1700000000500",
                    service_url=standin.url)
    assert deliver(port, post, standin.bearer())[0] == 200
    _wait(lambda: len(standin.sent()) >= 2)
    time.sleep(0.5)
    assert user_texts(log) == ["what is up?", "summarize"]
    sent = standin.sent()
    assert sent[1][0] == "19:chan@thread.tacv2;messageid=1700000000500" and sent[1][1]["text"] == "thread answer"


def test_a_throttled_reply_is_waited_out_and_buttons_act(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log, port = _start(gateway, standin, [{"text": "after the wait"}])
    log_says(home, "Webhook server listening")
    standin.refuse(429, "TooManyRequests", "slow down", retry_after="1", when=lambda c: ";messageid=" in c)
    assert deliver(port, activity("hello", message_id="1700000000200", service_url=standin.url),
                   standin.bearer())[0] == 200
    _wait(standin.sent)
    time.sleep(1.0)
    assert [a["text"] for _c, a in standin.sent()] == ["after the wait"]
    assert standin.posts.count("a:1personal;messageid=1700000000200") == 2
    assert deliver(port, activity("/new", message_id="1700000000300", service_url=standin.url),
                   standin.bearer())[0] == 200
    card = _wait(lambda: [a for _c, a in standin.sent() if a.get("attachments")])[0]["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert [a["title"] for a in card["content"]["actions"]] == ["✅ Approve Once", "🔒 Always Approve", "❌ Cancel"]
    pressed = activity("", message_id="f:press-1", service_url=standin.url, type="invoke", name="adaptiveCard/action",
                       value={"action": {"type": "Action.Execute", "verb": "hermes",
                                         "data": card["content"]["actions"][0]["data"]}})
    status, answer = deliver(port, pressed, standin.bearer())
    assert status == 200 and json.loads(answer)["value"]["body"][0]["text"] == "✅ Approve Once"
    _wait(lambda: [a for _c, a in standin.sent() if str(a.get("text", "")).startswith("✨ Session reset!")])


def test_a_pressed_approval_card_is_answered_with_its_words_and_the_choice(world: tuple[World, StandIn],
                                                                            tmp_path: Path) -> None:
    """`main`'s Teams after a press (`_on_card_action`): the invoke is answered with the card's words (header,
    command, reason; no deadline, no buttons) and "✅ Allowed (once)" in bold under them; the command runs."""
    gateway, standin = world
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    home, _log, port = _start(gateway, standin, [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]}, {"text": "Removed."}])
    log_says(home, "Webhook server listening")
    assert deliver(port, activity("delete it", message_id="1700000000400", service_url=standin.url),
                   standin.bearer())[0] == 200
    card = _wait(lambda: [a for _c, a in standin.sent() if a.get("attachments")], timeout=60)[0]["attachments"][0]
    once = next(a for a in card["content"]["actions"] if a["data"]["hermes_data"].startswith("ea:once:"))
    pressed = activity("", message_id="f:press-2", service_url=standin.url, type="invoke", name="adaptiveCard/action",
                       value={"action": {"type": "Action.Execute", "verb": "hermes_approve", "data": once["data"]}})
    status, answer = deliver(port, pressed, standin.bearer())
    body = json.loads(answer)["value"]["body"]
    assert status == 200 and [b["text"] for b in body] == [
        "⚠️ Hermes wants to run a command that needs your OK", f"```\nrm -rf {target}\n```",
        card["content"]["body"][2]["text"], "✅ Allowed (once)"]
    assert body[3]["weight"] == "Bolder" and "actions" not in json.loads(answer)["value"]
    _wait(lambda: [a for _c, a in standin.sent() if a.get("text") == "Removed."], timeout=60)
    assert not target.exists()
    assert not [a for _c, a in standin.sent() if "Approved" in str(a.get("text", ""))]   # answered once, there


def test_a_press_after_the_approval_timed_out_is_told_so_in_the_chat(world: tuple[World, StandIn],
                                                                      tmp_path: Path) -> None:
    """The invoke is answered when the press arrives (REASONS), so a late press reads as its choice on the card;
    nothing runs, and the chat is told the approval expired (`main`'s platform.shared.approval_expired)."""
    gateway, standin = world
    target = tmp_path / "work" / "victim"
    target.mkdir(parents=True)
    home, _log, port = _start(gateway, standin, [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": f"rm -rf {target}"}}]},
        {"text": "Not removed."}], extra="approvals:\n  timeout: 2\n")
    log_says(home, "Webhook server listening")
    assert deliver(port, activity("delete it", message_id="1700000000500", service_url=standin.url),
                   standin.bearer())[0] == 200
    _wait(lambda: [a for _c, a in standin.sent() if a.get("text") == "Not removed."], timeout=60)
    card = next(a for _c, a in standin.sent() if a.get("attachments"))["attachments"][0]
    once = next(a for a in card["content"]["actions"] if a["data"]["hermes_data"].startswith("ea:once:"))
    pressed = activity("", message_id="f:press-3", service_url=standin.url, type="invoke", name="adaptiveCard/action",
                       value={"action": {"type": "Action.Execute", "verb": "hermes_approve", "data": once["data"]}})
    assert deliver(port, pressed, standin.bearer())[0] == 200
    expired = "⌛ Approval expired — the command was not run (it already timed out or was resolved elsewhere)."
    _wait(lambda: [a for _c, a in standin.sent() if a.get("text") == expired], timeout=30)
    assert target.exists()


def test_pictures_in_and_files_out(world: tuple[World, StandIn], tmp_path: Path) -> None:
    gateway, standin = world
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    home, _log, port = _start(gateway, standin, [{"text": "a cat"}, {"text": f"Here:\nMEDIA:{chart}"}])
    log_says(home, "Webhook server listening")
    standin.files["cat.jpg"] = b"\xff\xd8\xff\xe0jpeg"
    picture = activity("what?", service_url=standin.url, attachments=[
        {"contentType": "image/jpeg", "contentUrl": f"{standin.url}/files/cat.jpg", "name": "cat.jpg"},
        {"contentType": "text/html", "content": "<p>what?</p>"}])
    assert deliver(port, picture, standin.bearer())[0] == 200
    _wait(standin.sent)
    staged = list((home / "attachments").rglob("*.jpg"))
    assert len(staged) == 1 and staged[0].read_bytes() == b"\xff\xd8\xff\xe0jpeg"
    assert deliver(port, activity("draw one", service_url=standin.url), standin.bearer())[0] == 200
    files = _wait(lambda: [a for _c, a in standin.sent() if a.get("attachments")])
    attachment = files[0]["attachments"][0]
    assert attachment["contentType"] == "image/png"
    assert base64.b64decode(attachment["contentUrl"].split(",", 1)[1]) == b"\x89PNG\r\n\x1a\nfake"


def test_a_rejected_secret_keeps_teams_down(world: tuple[World, StandIn]) -> None:
    gateway, standin = world
    home, _log, port = _start(gateway, standin, [], secret="wrong")
    text = log_says(home, "teams stays down")
    assert "Azure AD rejected the Teams app credentials (AADSTS7000215: Invalid client secret provided." in text
    assert deliver(port, activity("hi", service_url=standin.url), standin.bearer())[0] == 0
