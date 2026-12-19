"""The runtime footer under a reply that sends a picture, against `main`'s gateway (#74547,
gateway/runtime_footer.py): where the footer would be a message of its own it rides the last photo's caption
when it fits the platform's caption (Telegram: 1024).

Each side is its real gateway with the Telegram stand-in and the fake model (the harness of
`test_slash_gateway_vs_main.py`); the model answers with a picture (a `MEDIA:` line), with and without words.
What the chat received, in order (a message's text, a photo's caption), is compared.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from telegram_parse import Rejected, render
from test_slash_gateway_vs_main import USER, Chat, started
from tests.integration.test_gateway_telegram import PNG
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

SEEN = {"onboarding": {"seen": {"busy_input_prompt": True, "profile_build_offered": True}}}
FOOTER = {"display": {"runtime_footer": {"enabled": True, "fields": ["model"]}}}


def _received(chat: Chat) -> list[tuple[str, str]]:
    """What the private chat got: ("text", words) per message, ("photo", caption) per picture."""
    got = []
    for name, params in chat.standin.calls:
        if str(params.get("chat_id")) != str(USER):
            continue
        if name == "sendMediaGroup":   # `main`'s pictures go as an album (`send_multiple_images`)
            media = params["media"] if isinstance(params["media"], list) else json.loads(params["media"])
            got += [(item["type"], _words(item.get("caption") or "", item.get("parse_mode"))) for item in media]
        elif name in ("sendMessage", "sendPhoto", "sendDocument"):
            raw = params.get("text") if name == "sendMessage" else params.get("caption") or ""
            got.append(("text" if name == "sendMessage" else name.removeprefix("send").lower(),
                        _words(str(raw), params.get("parse_mode"))))
    return got


def _words(raw: str, parse_mode: str | None) -> str:
    if not raw:
        return ""
    rendered = render(raw, parse_mode)
    return f"REJECTED: {rendered.reason}" if isinstance(rendered, Rejected) else rendered.text


def _run(tmp_path: Path, main: bool, words: str, picture: bool, streaming: bool) -> list[tuple[str, str]]:
    base = tmp_path / ("main" if main else "new")
    dot = base / "dot.png"
    base.mkdir(parents=True, exist_ok=True)
    dot.write_bytes(PNG)
    reply = "\n\n".join(part for part in (words, f"MEDIA:{dot}" if picture else "") if part)
    config: dict[str, Any] = {**FOOTER, **SEEN, "streaming": {"enabled": streaming}}
    with started(tmp_path) as start:
        chat = start(main, [{"text": reply}, {"text": "Second answer."}], config)
        before = len(_received(chat))
        chat.standin.user_says("send me a dot", chat=USER, user=USER)
        # the answer first: a /status sent while `main` sends a footer-captioned album can go unanswered
        until(lambda: any(kind == ("photo" if picture else "text") for kind, _ in _received(chat)[before:]),
              timeout=120, why="no answer")
        chat.idle()
        return [entry for entry in _received(chat)[before:] if "Agent Running" not in entry[1]]


@pytest.mark.parametrize(("words", "picture", "streaming"), [
    ("", True, False), ("Here is the dot.", True, False), ("Here is the dot.", True, True),
    ("Just words.", False, True), ("Just words.", False, False)])
def test_the_footer_under_a_picture_reply_is_mains(tmp_path: Path, words: str, picture: bool,
                                                   streaming: bool) -> None:
    seen = {main: _run(tmp_path / ("m" if main else "n"), main, words, picture, streaming) for main in (True, False)}
    assert seen[False] == seen[True], seen
