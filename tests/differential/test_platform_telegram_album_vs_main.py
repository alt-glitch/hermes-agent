"""A Telegram album against `main`'s gateway: one album, one turn.

Telegram sends each picture of an album as its own message, sharing a `media_group_id`. `main`
(`plugins/platforms/telegram/telegram_media_group.py`) holds the items until 1.5 s after the last one arrived
(`platforms.telegram.extra.media_group_wait_seconds`) and the turn gets every picture and the album's caption
(captions merged, a repeated one once: `BasePlatformAdapter._merge_caption`); a slow download of one item never
splits the album (#74965, #150720).

Each side is its real gateway with the Telegram stand-in and the fake model (the harness of
`test_slash_gateway_vs_main.py`). Compared: how many turns the model was asked for, and per turn the text it was
given and how many pictures.
"""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from main_tree import requires_main
from test_slash_gateway_vs_main import USER, Chat, started
from tests.e2e import fake_provider
from tests.integration.waiting import until

pytestmark = [requires_main, pytest.mark.platforms("posix")]

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02\x08\x02\x00\x00\x00\xfd\xd4\x9as"
       b"\x00\x00\x00\x16IDATx\x9cc<!'\xc7\xc0\xc0\xc0\xc4\xc0\xc0\xc0\xc0\xc0\x00\x00\r\x04\x01\x08}q\xcaf"
       b"\x00\x00\x00\x00IEND\xaeB`\x82")   # decodable: the vision step describes it on both sides
# The first-contact note after a profile's very first DM, cut from both sides: main's bracketed one here, the
# rewrite's envelope by `fake_provider.words` (the note itself is compared in test_gateway_first_contact_vs_main.py).
FIRST_CONTACT = "\n\n[System note: This is the user's very first message ever."
_CACHED = re.compile(r"image_url: \S+/img_[0-9a-f]+\.\w+ ~\]")
SCRIPT = [{"text": "Nice pictures."}, {"text": "Second answer."}, {"text": "Third answer."}]
SEEN = {"onboarding": {"seen": {"busy_input_prompt": True, "profile_build_offered": True}}}

Turn = tuple[str, int]


def _turns(chat: Chat) -> list[Turn]:
    """Per turn the model was asked for: the newest user message's text (each cached picture's path as
    `<cache>/img`: each side names its cache file, `main` by the bytes' type, the rewrite by the type Telegram
    declares, JPEG for a photo; `main`'s first-contact note cut) and how many pictures it carries. The fake model has no
    vision, so both describe each picture in the text (`vision_analyze`) and attach none."""
    log = chat.log
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()] if log.exists() else []
    out = []
    for body in bodies:
        if not body.get("tools"):
            continue
        content = next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        parts = content if isinstance(content, list) else [{"type": "text", "text": content}]
        text = "\n".join(p.get("text", "") for p in parts if p.get("type") == "text").strip()
        text = _CACHED.sub("image_url: <cache>/img ~]", fake_provider.words(text.split(FIRST_CONTACT)[0]))
        pictures = sum(1 for p in parts if p.get("type") in ("image_url", "input_image", "image"))
        out.append((text, pictures))
    return out


def _album(chat: Chat, captions: list[str], group: str) -> None:
    for caption in captions:
        chat.standin.user_says(caption, chat=USER, user=USER, photo=PNG, album=group)


def _run(start: Callable[..., Chat], main: bool, send: Callable[[Chat], None], answers: int) -> list[Turn]:
    chat = start(main, SCRIPT, SEEN)
    send(chat)
    until(lambda: len(chat.shown()) >= answers, timeout=120, why="the album was never answered")
    chat.idle()
    return _turns(chat)


@pytest.fixture
def both(tmp_path: Path) -> Callable[[Callable[[Chat], None], int], dict[bool, list[Turn]]]:
    def run(send: Callable[[Chat], None], answers: int = 1) -> dict[bool, list[Turn]]:
        out = {}
        for main in (True, False):
            with started(tmp_path / ("main" if main else "new")) as start:
                out[main] = _run(start, main, send, answers)
        return out
    return run


def test_an_album_is_one_turn_with_every_picture_as_in_main(both: Any) -> None:
    turns = both(lambda chat: _album(chat, ["look at these", "", ""], "album-1"))
    assert turns[False] == turns[True]
    assert len(turns[True]) == 1 and turns[True][0][0].count("[The user sent an image") == 3


def test_an_album_whose_downloads_are_slow_is_still_one_turn_as_in_main(both: Any) -> None:
    """main #74965 / #150720: each picture takes 0.6 s to download (longer than the gateway's text settle, shorter
    than the album's 1.5 s), and the album is still one turn."""
    def slow(chat: Chat) -> None:
        chat.standin.download_seconds = 0.6
        _album(chat, ["look at these", "", ""], "album-3")
    turns = both(slow)
    assert turns[False] == turns[True]
    assert len(turns[True]) == 1


def test_an_albums_captions_are_merged_once_each_as_in_main(both: Any) -> None:
    turns = both(lambda chat: _album(chat, ["the beach", "the beach", "sunset"], "album-2"))
    assert turns[False] == turns[True]
