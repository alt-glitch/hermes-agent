"""A finished kanban task's files, sent to a subscribed chat after its notice (`main`'s
`gateway/kanban_watchers.py` `_deliver_kanban_artifacts`, called by its notifier on `completed` and
`review_requested`).

The files, in order: the event's `artifacts` (paths the worker staged), then local paths written in the event's
`summary` and in the task's `result` (`main`'s `extract_local_files`: absolute, `~/` or drive-letter paths with a
deliverable extension, outside code), a written path dropped when a staged file has its name (a staged copy and
its scratch original are one deliverable). Each must exist and pass the gateway's media policy
(`core.media_delivery.Policy`, `main`'s `filter_local_delivery_paths`). Pictures go out together as the
platform groups them (`images.send_all`; `main`'s one `send_multiple_images`), without captions; a video as a
video; anything else as a document. A file that cannot be sent is logged and the rest still go.
"""

import asyncio
import logging
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.gateway.delivery import images
from hermes.gateway.types import MediaKind, Outbound, Outcome, OutFile, ReplyTarget, SendResult

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.core.media_delivery import Policy
    from hermes.gateway.delivery.writes import Lane

log = logging.getLogger("hermes.gateway.artifacts")

KINDS = frozenset({"completed", "review_requested"})
PICTURES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
VIDEOS = frozenset({".mp4", ".mov", ".avi", ".mkv", ".webm", ".3gp"})
DELIVERABLE = (   # `main`'s MEDIA_DELIVERY_EXTS, in its order (gateway/platforms/base.py)
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".svg",
    ".mp4", ".mov", ".avi", ".mkv", ".webm", ".3gp",
    ".mp3", ".m2a", ".wav", ".ogg", ".opus", ".m4a", ".flac",
    ".pdf", ".docx", ".doc", ".odt", ".rtf", ".txt", ".md", ".epub",
    ".xlsx", ".xls", ".ods", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml",
    ".kmz", ".kml", ".geojson", ".gpx",
    ".pptx", ".ppt", ".odp", ".key",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".apk", ".ipa",
    ".html", ".htm")
_PATH = re.compile(r"(?<![/:\w.])(?:~/|/|[A-Za-z]:[/\\])(?:[\w.\-]+[/\\])*[\w.\-]+\.(?:"
                   + "|".join(e.lstrip(".") for e in DELIVERABLE) + r")\b", re.IGNORECASE)
_CODE = (re.compile(r"```[^\n]*\n.*?```", re.DOTALL), re.compile(r"`[^`\n]+`"))


def written(text: str) -> list[str]:
    """Local paths written in *text* outside code, as written, each once (`main`'s `extract_local_files`
    without its existence check, which `chosen` makes)."""
    code = [m.span() for pattern in _CODE for m in pattern.finditer(text)]
    found: list[str] = []
    for match in _PATH.finditer(text):
        if not any(start <= match.start() < end for start, end in code) and match.group(0) not in found:
            found.append(match.group(0))
    return found


def chosen(staged: Sequence[str], summary: str, result: str, home: Home, policy: Policy) -> list[Path]:
    """The files to send for one event, in `main`'s order (blocking: it reads the disk)."""
    prose = [*written(summary), *written(result)]
    names = {Path(p).name for p in staged}
    found: list[Path] = []
    for raw_path in [*staged, *(p for p in prose if Path(p).name not in names)]:
        path = policy.resolve(raw_path, home)
        if path is None:
            log.info("artifacts: skipping %s (no such file, or not one the gateway shares)", Path(raw_path).name)
        elif path not in found:
            found.append(path)
    return found


async def send(lane: Lane, target: ReplyTarget, paths: list[Path], fetcher: images.Fetcher) -> None:
    """*paths* to the chat: the pictures together, then each other file."""
    caps = lane.caps
    pictures = [p for p in paths if p.suffix.lower() in PICTURES] if MediaKind.IMAGE in caps.files else []

    async def write(out: Outbound) -> SendResult:
        return await lane.write(lambda: lane.adapter.send(out), target.chat)

    if pictures:
        fates = await images.send_all([OutFile(str(p), MediaKind.IMAGE) for p in pictures], target, caps, write,
                                      fetcher)
        for path, fate in zip(pictures, fates, strict=True):
            if fate is images.Sent.NOTHING:
                log.warning("artifacts: could not send %s", path.name)
    for path in paths:
        if path in pictures:
            continue
        kind = MediaKind.VIDEO if path.suffix.lower() in VIDEOS else MediaKind.DOCUMENT
        result = await lane.attach(target, str(path), kind, None)
        if result is None or result.outcome is not Outcome.OK:
            log.warning("artifacts: could not send %s: %s", path.name, result.error if result else "not sent")


async def deliver(lane: Lane, target: ReplyTarget, staged: Sequence[str], summary: str, result: str, home: Home,
                  policy: Policy, fetcher: images.Fetcher) -> None:
    """The event's files to the chat; nothing is raised (`main` logged and went on)."""
    try:
        paths = await asyncio.to_thread(chosen, staged, summary, result, home, policy)
        if paths:
            await send(lane, target, paths, fetcher)
    except (OSError, ValueError) as error:
        log.warning("artifacts: could not send a task's files: %s", error)
