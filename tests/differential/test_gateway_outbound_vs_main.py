"""`hermes send`'s delivery path (`hermes.gateway.outbound.send`) against `main`'s (`hermes send --json`, which calls
`gateway/outbound/send.py` `send_message_tool`): the same profile (credentials in `.env`, Telegram pointed at one
Bot API stand-in per side) and the same target and text; what reached Telegram and the result must agree. No
gateway runs on either side: the send must not need one."""

import asyncio
import json
import os
from collections import deque
from pathlib import Path
from typing import Any

import pytest
from main_home import Gateway as MainGateway
from main_home import TelegramStandIn, ensure_sites
from telegram_parse import render

from hermes.core.home import Home
from hermes.gateway import outbound

pytestmark = pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set")

TOKEN = "123456:" + "A" * 35


class StandIn(TelegramStandIn):
    """`main_home`'s Bot API stand-in (the `Message` fields PTB requires) reading every body as Telegram does, uploads
    included (`telegram_standin`'s own handler): a file part is kept as (filename, bytes)."""

    def _handler(self) -> Any:
        return super(TelegramStandIn, self)._handler()


def _home(base: Path, standin: TelegramStandIn, main: bool, env: str, files: dict[str, object] | None) -> Path:
    home = base / "home"
    home.mkdir(parents=True)
    for name, body in (files or {}).items():   # left in the home as the gateway (or the person) left them
        (home / name).write_text(json.dumps(body))
    telegram = ({"platforms": {"telegram": {"enabled": True, "extra": {
        "base_url": f"{standin.url}/bot", "base_file_url": f"{standin.url}/file/bot"}}}} if main
        else {"telegram": {"base_url": standin.url}})
    (home / "config.yaml").write_text(json.dumps(telegram) + "\n")
    (home / ".env").write_text(env + "HERMES_TELEGRAM_DISABLE_FALLBACK_IPS=1\n")
    return home


def _sides(tmp_path: Path, target: str, message: str, env: str, *, refuse: dict[str, Any] | None = None,
           files: dict[str, object] | None = None) -> dict[bool, tuple[dict[str, Any], list[Any]]]:
    """Per side: (the result, the Bot API calls other than getMe). *refuse*: Telegram's answer to every
    `sendMessage`."""
    ensure_sites()
    seen: dict[bool, tuple[dict[str, Any], list[Any]]] = {}
    for main in (True, False):
        base = tmp_path / ("main" if main else "new")
        standin = StandIn(TOKEN)
        if refuse is not None:
            standin.refusals["sendMessage"] = deque([refuse] * 8)
        try:
            home = _home(base, standin, main, env, files)
            if main:
                proc = MainGateway(base, home, {}).hermes("send", "--to", target, "--json", message)
                result = json.loads(proc.stdout)
            else:
                result = _ours(home, target, message)
            seen[main] = (result, [(name, _without_ids(params)) for name, params in standin.calls
                                   if name not in ("getMe",)])
        finally:
            standin.close()
    return seen


def _ours(home: Path, target: str, message: str) -> dict[str, Any]:
    """The rewrite's result in `main`'s JSON shape (what `hermes send --json` prints)."""
    environ = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "TELEGRAM_", "BENCH_"))}
    sent = asyncio.run(outbound.send(Home.at(home), environ, target, message))
    if isinstance(sent, outbound.Refused):
        failed: dict[str, Any] = {"error": sent.error}
        if sent.delivery is not None:
            failed["delivery"] = sent.delivery
        if sent.delivered:
            failed["delivered_message_ids"] = list(sent.delivered)
        return {**failed, "retryable": True} if sent.retryable else failed
    result: dict[str, Any] = {"success": True, "platform": sent.platform, "chat_id": sent.chat_id,
                              "message_id": sent.message_id}
    if (note := sent.note()) is not None:
        result["note"] = note
    return result


def _without_ids(params: dict[str, Any]) -> dict[str, Any]:
    """A call's parameters with its text as Telegram shows it (text and entities): the rewrite writes HTML where
    `main` wrote MarkdownV2 (REASONS.md: the same text and entities, test_gateway_telegram_render_vs_main.py)."""
    shown = {key: value for key, value in params.items() if key not in ("reply_parameters", "text", "parse_mode")}
    if "text" in params:
        shown["shown"] = render(params["text"], params.get("parse_mode"))
    if "caption" in params:
        shown["caption"] = render(params["caption"], params.get("parse_mode"))
    if shown.get("disable_notification") is False:   # the Bot API's default when it is left out
        del shown["disable_notification"]
    return shown


def _masked(result: dict[str, Any], tmp_path: Path, main: bool) -> dict[str, Any]:
    text = json.dumps(result).replace(str(tmp_path / ("main" if main else "new")), "<base>")
    return json.loads(text)


@pytest.mark.parametrize("target", ["telegram:4242", "telegram:-1001234567890:17"])
def test_a_message_to_a_chat_reaches_telegram_as_mains(tmp_path: Path, target: str) -> None:
    seen = _sides(tmp_path, target, "Deploy **finished** in 3m.", f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    assert seen[True][0]["success"] is True
    assert seen[False][1] == seen[True][1]
    assert seen[False][0] == seen[True][0]


def test_a_send_rings_when_the_profile_asks_for_every_notification(tmp_path: Path) -> None:
    """`main`'s Telegram push mode: a one-off send is silent under `important` (the default) and rings under
    `all` (`HERMES_TELEGRAM_NOTIFICATIONS`, else `display.platforms.telegram.notifications`)."""
    seen = _sides(tmp_path, "telegram:4242", "Backup done.",
                  f"TELEGRAM_BOT_TOKEN={TOKEN}\nHERMES_TELEGRAM_NOTIFICATIONS=all\n")
    assert seen[False][1] == seen[True][1]
    assert "disable_notification" not in seen[True][1][0][1]


def test_no_chat_goes_to_the_home_channel_with_mains_note(tmp_path: Path) -> None:
    """Silent, as `main`'s default `important` mode sends it."""
    seen = _sides(tmp_path, "telegram", "RAM 92%", f"TELEGRAM_BOT_TOKEN={TOKEN}\nTELEGRAM_HOME_CHANNEL=777\n")
    assert seen[True][0]["note"] == "Sent to telegram home channel (chat_id: 777)"
    assert seen[False][0]["note"] == seen[True][0]["note"]
    assert seen[False][1] == seen[True][1]
    assert seen[True][1][0][1]["disable_notification"] is True


@pytest.mark.parametrize("target", [
    "telegram",                     # no home channel
    "telegram:#ops",                # a name: no channel directory entry
    "nosuchplatform:1",
    "discord:123456789012345678",   # not configured
])
def test_a_send_that_cannot_go_says_why_as_main_does(tmp_path: Path, target: str) -> None:
    seen = _sides(tmp_path, target, "hello", f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    assert "error" in seen[True][0], seen[True][0]
    assert _masked(seen[False][0], tmp_path, False) == _masked(seen[True][0], tmp_path, True)
    assert seen[False][1] == seen[True][1] == []


@pytest.mark.parametrize("words", ["Here is the chart.", "Here is the **weekly** chart."])
def test_a_file_named_in_the_message_goes_as_mains(tmp_path: Path, words: str) -> None:
    """`MEDIA:<path>`: the file is sent as the platform's kind for it, with the words as its caption (formatted as
    Telegram shows a reply)."""
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    seen = _sides(tmp_path, "telegram:4242", f"{words}\nMEDIA:{chart}", f"TELEGRAM_BOT_TOKEN={TOKEN}\n")
    assert seen[True][0]["success"] is True, seen[True][0]
    assert [name for name, _ in seen[False][1]] == [name for name, _ in seen[True][1]]
    assert seen[False][1] == seen[True][1]


def test_a_refused_send_says_what_telegram_said(tmp_path: Path) -> None:
    """The platform's own reason reaches the caller (a script reading `error`)."""
    refused = {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
    seen = _sides(tmp_path, "telegram:4242", "hello", f"TELEGRAM_BOT_TOKEN={TOKEN}\n", refuse=refused)
    assert "error" in seen[True][0], seen[True][0]
    assert seen[False][0] == seen[True][0]


DIRECTORY = {"updated_at": "2026-12-19T10:00:00", "platforms": {"telegram": [
    {"id": "4242", "name": "Alice", "type": "dm", "thread_id": None},
    {"id": "-1001234567890:17", "name": "Ops / deploys", "type": "group", "thread_id": "17"},
    {"id": "-1009876", "name": "Ops lounge", "type": "group", "thread_id": None}]}}
ALIASES = {"telegram": {"-1009876": "Lounge", "-100555": "New team"}}


@pytest.mark.parametrize("target", [
    "telegram:Alice", "telegram:alice (dm)", "telegram:Ops / deploys", "telegram:Lounge", "telegram:New team",
    "telegram:Al", "telegram:Ops", "telegram:Nobody"])
def test_a_name_resolves_through_the_channel_directory_as_mains(tmp_path: Path, target: str) -> None:
    """A name is looked up in the channel directory the gateway keeps, with the person's aliases over it: an exact
    name or listed label in any case, an alias (also for a chat not listed yet), a unique prefix; an ambiguous
    prefix or an unknown name is refused in main's words."""
    seen = _sides(tmp_path, target, "hello", f"TELEGRAM_BOT_TOKEN={TOKEN}\n",
                  files={"channel_directory.json": DIRECTORY, "channel_aliases.json": ALIASES})
    assert seen[False][0] == seen[True][0]
    assert seen[False][1] == seen[True][1]
