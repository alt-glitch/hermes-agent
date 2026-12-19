"""What a Telegram 400 means for a write, through the adapter against the Bot API stand-in (`telegram_standin.py`).

Telegram answers a request it will not carry out with HTTP 400 (python-telegram-bot's `BadRequest`, which the
library derives from `NetworkError`). The request reached Telegram and nothing was sent, so the write is refused,
not of unknown fate: a photo Telegram will not take as a photo (`PHOTO_INVALID_DIMENSIONS`) goes again as a
document, as `main`'s `send_image_file` did, and "chat not found" marks the chat gone (`main`'s `_GONE` reasons).
"""

import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from telegram_standin import StandIn

from hermes.core.home import Home
from hermes.core.secret import Secret
from hermes.gateway import ChatRef, ChatType, MediaKind, Outbound, Outcome, OutFile, PlatformSettings, ReplyTarget
from hermes.gateway.platforms.telegram import create
from hermes.gateway.types import ids

TOKEN = "123456:refusals"
PHOTO = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
DM = ReplyTarget(ChatRef("telegram", ids.chat_id("111"), ChatType.DM))


def _send(standin: StandIn, tmp: Path, out: Outbound) -> Any:
    adapter = create(PlatformSettings("telegram", token=Secret(TOKEN), extra={"base_url": standin.url}),
                     Home.at(tmp))

    async def run() -> Any:
        await adapter.connect()
        try:
            return await adapter.send(out)
        finally:
            await adapter.close()

    return asyncio.run(run())


def test_a_photo_telegram_will_not_take_as_a_photo_goes_as_a_document(tmp_path: Path) -> None:
    standin = StandIn(TOKEN)
    try:
        photo = tmp_path / "wide.png"
        photo.write_bytes(PHOTO)
        standin.refuse("sendPhoto", 400, "Bad Request: PHOTO_INVALID_DIMENSIONS")
        result = _send(standin, tmp_path, Outbound(DM, native=OutFile(str(photo), MediaKind.IMAGE, "a wide one")))
        assert result.outcome is Outcome.OK
        [document] = standin.sent("sendDocument")
        assert document["document"][0] == "wide.png" and document["caption"] == "a wide one"
    finally:
        standin.close()


def test_a_chat_telegram_cannot_find_is_gone_and_the_write_refused(tmp_path: Path) -> None:
    standin = StandIn(TOKEN)
    try:
        standin.refuse("sendMessage", 400, "Bad Request: chat not found")
        result = _send(standin, tmp_path, Outbound(DM, "hello"))
        assert (result.outcome, result.gone) == (Outcome.REFUSED, True)
    finally:
        standin.close()
