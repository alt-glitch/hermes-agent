"""A Telegram album reaches the gateway as one message, in polling and in webhook mode (main's
`telegram_media_group.py`; the differential `test_platform_telegram_album_vs_main.py` compares the turn with
`main`'s gateway).

The adapter itself against the Bot API stand-in: polling acknowledges an album's updates only once the album was
given (a crash before that gets every item again); a pushed item is answered only once its album was given.
"""

import asyncio
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from telegram_standin import StandIn
from waiting import until_async

from hermes.core.home import Home
from hermes.core.secret import Secret
from hermes.gateway import Inbound, PlatformSettings
from hermes.gateway.platforms.telegram import create

TOKEN = "123456:album"
PHOTO = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
SECRET = "album-secret"


def _adapter(standin: StandIn, tmp: Path, **secrets: str) -> Any:
    settings = PlatformSettings("telegram", token=Secret(TOKEN),
                                extra={"base_url": standin.url, "media_group_wait_seconds": 0.3}, secrets=secrets)
    return create(settings, Home.at(tmp))


async def _listen_until(adapter: Any, count: int, push: Any = None) -> list[Inbound]:
    got: list[Inbound] = []
    enough = asyncio.Event()

    async def sink(inbound: Inbound) -> None:
        got.append(inbound)
        if len(got) >= count:
            enough.set()

    await adapter.connect()
    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        if push is not None:
            await push()
        await asyncio.wait_for(enough.wait(), 30)
    finally:
        await adapter.close()
        await asyncio.gather(listening, return_exceptions=True)
    return got


def test_polling_gives_an_album_as_one_message_and_acknowledges_it_after(tmp_path: Path) -> None:
    standin = StandIn(TOKEN)
    try:
        first = standin.user_says("the beach", photo=PHOTO, album="g1")
        standin.user_says("the beach", photo=PHOTO, album="g1")
        standin.user_says("sunset", photo=PHOTO, album="g1")
        adapter = _adapter(standin, tmp_path)
        got = asyncio.run(_listen_until(adapter, 1))
        assert [(g.message_id, g.text, len(g.media)) for g in got] == [(str(first), "the beach\n\nsunset", 3)]
        album = [u["update_id"] for u in standin.delivered]
        offsets = [int(p.get("offset") or 0) for name, p in standin.calls if name == "getUpdates"]
        assert len(offsets) > 1 and all(o <= min(album) for o in offsets)   # nothing acknowledged while held
        assert adapter.offset == max(album) + 1   # acknowledged once given
    finally:
        standin.close()


def test_a_message_after_an_album_comes_after_it(tmp_path: Path) -> None:
    standin = StandIn(TOKEN)
    try:
        for caption in ("one", "two"):
            standin.user_says(caption, photo=PHOTO, album="g3")
        standin.user_says("and a question")
        got = asyncio.run(_listen_until(_adapter(standin, tmp_path), 2))
        assert [(g.text, len(g.media)) for g in got] == [("one\n\ntwo", 2), ("and a question", 0)]
    finally:
        standin.close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _bound(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _push(port: int, update: dict[str, Any]) -> int:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/telegram", data=json.dumps(update).encode(),
                                     headers={"Content-Type": "application/json",
                                              "X-Telegram-Bot-Api-Secret-Token": SECRET}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return answer.status
    except urllib.error.HTTPError as refused:
        return refused.code


def test_a_pushed_album_is_one_message_and_each_push_is_answered_after_it(tmp_path: Path) -> None:
    standin, port = StandIn(TOKEN), _free_port()
    try:
        for caption in ("look", "", "look"):
            standin.user_says(caption, photo=PHOTO, album="g2")
        updates = list(standin.updates)
        standin.updates.clear()
        adapter = _adapter(standin, tmp_path, TELEGRAM_WEBHOOK_URL="https://bot.example/telegram",
                           TELEGRAM_WEBHOOK_SECRET=SECRET, TELEGRAM_WEBHOOK_PORT=str(port),
                           TELEGRAM_WEBHOOK_HOST="127.0.0.1")
        statuses: list[int] = []

        async def push() -> None:
            await until_async(lambda: _bound(port), why="the webhook server never bound its port")
            statuses.extend(await asyncio.gather(*(asyncio.to_thread(_push, port, u) for u in updates)))

        got = asyncio.run(_listen_until(adapter, 1, push))
        assert statuses == [200, 200, 200]
        assert [(g.text, len(g.media)) for g in got] == [("look", 3)]
    finally:
        standin.close()
