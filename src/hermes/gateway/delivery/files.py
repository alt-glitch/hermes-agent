"""One file to a chat, as the gateway sends a reply's `MEDIA:` files: shared by the conversation feed and one-off
deliveries (`hermes.gateway.outbound`)."""

import asyncio
import logging
import time

from hermes.core.media_delivery import Checked
from hermes.gateway import texts
from hermes.gateway.delivery.writes import Lane, Reply
from hermes.gateway.inbound import media
from hermes.gateway.types import MediaKind, Outbound, Outcome, OutFile, ReplyTarget, SendResult

log = logging.getLogger("hermes.gateway.feed")


async def attach(lane: Lane, target: ReplyTarget, directive: media.Directive, caption: str | None, *,
                 tell: bool = True, silent: bool = False) -> str | None:
    """Send one file as the platform sends that kind (a document where it has no such kind), and only as it was
    when it was checked: a retry after a refusal re-checks it, and a file rewritten meanwhile is not sent (harness
    item 65; `main` reopens the path on each attempt and sends whatever is there). None when it was sent, else why
    not; with *tell* the chat is told it could not be delivered (`main`'s gateway words). *silent*: no
    notification (`Outbound.silent`)."""
    caps = lane.caps
    kind = directive.kind if directive.kind in caps.files else MediaKind.DOCUMENT

    async def failed(why: str) -> str:
        if tell:
            await Reply(lane, target, key=f"say:{time.monotonic_ns()}").show(
                texts.MEDIA_FAILED.format(kind=kind.value if kind in caps.files else directive.kind.value), final=True)
        return why

    if kind not in caps.files:
        return await failed(f"{target.chat.platform} cannot send files")
    try:
        checked = directive.checked or await asyncio.to_thread(Checked.of, directive.path)
    except OSError as error:
        log.warning("%s: reading %s to send it failed: %s", target.chat.platform, directive.path, error)
        return await failed(f"{directive.path} could not be read: {error}")
    out = Outbound(target, key=f"file:{directive.path}", native=OutFile(str(directive.path), kind, caption),
                   silent=silent)

    async def send() -> SendResult:
        if not await asyncio.to_thread(checked.unchanged):
            return SendResult.refused("the file changed after it was checked")
        return await lane.adapter.send(out)

    result = await lane.write(send, target.chat)
    if result.outcome is not Outcome.OK:
        log.warning("%s: sending %s failed: %s", target.chat.platform, directive.path, result.error)
        return await failed(result.error or "the platform refused the file")
    return None
