"""Pictures a reply links, sent as pictures (`main`'s `BasePlatformAdapter.extract_images` and
`send_multiple_images`).

The model often answers with `![alt](https://...)` (an image tool's result URL) or `<img src=...>`.
`extract` takes those tags out of the reply's text when the URL looks like an image (an image
extension, or an image host `main` knew); the text goes as usual and each picture follows it, one
write each, in the platform's way (`AdapterCaps.image_links`):

- `TEXT`: a message with the alt text and the URL (`main`'s base `send_image`).
- `FILE`: the gateway downloads the picture (the SSRF guard on the URL and every redirect, the
  inbound media cap, `main`'s retries; a body that is not an image, such as an error page, is
  refused as `main`'s cache refused it) and sends it as an image file named as `main`'s Matrix and
  Mattermost named it: the URL's last path segment, else `image.<ext>` from the content type; a
  picture that cannot be fetched goes as `TEXT`.
- `NATIVE`: the adapter gets the picture as `Outbound.native` and the platform fetches the URL (Telegram); a
  refused write falls back to `FILE` where the platform takes images, then to `TEXT`.

A platform whose message carries several pictures (`AdapterCaps.pictures` above 1: `main`'s
`send_multiple_images` overrides) gets them in groups of that many (`send_all`), each group one
`OutPictures` write: linked pictures are downloaded (or kept as URLs where the platform takes them) a
group at a time, and one that cannot be fetched goes as its link before the group, as `main`'s Slack and
Mattermost sent it. `main`'s Telegram sent a reply's linked GIFs one by one ahead of its albums (an
animation cannot join one); so does this. A group the platform plainly refuses is sent one by one.

Only a plain refusal falls back (no wait asked, the chat not gone): a write whose fate is unknown may have
landed, and sending the picture again, then its link, would show it twice (`main` stopped on an unconfirmed
send).

Streaming previews hide what `extract` will take out (`hide`), and hold a frame back while the end
of the text may still become such a tag (`pending`), so no preview shows a tag it later retracts.
"""

import asyncio
import enum
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.config.store import Config
from hermes.core.image_bytes import sniff
from hermes.gateway.types import (
    AdapterCaps,
    ImageLinks,
    MediaKind,
    Outbound,
    Outcome,
    OutFile,
    OutImage,
    OutPictures,
    ReplyTarget,
    SendResult,
)
from hermes.tools.net import Blocked, Http, HttpError, TooLarge, UrlPolicy

log = logging.getLogger("hermes.gateway.images")

MD_TAG = r"!\[([^\]]*)\]\((https?://[^\s\)]+)\)"
HTML_TAG = r"""<img\s+src=["']?(https?://[^\s"'<>]+)["']?\s*/?>\s*(?:</img>)?"""
_LOOKS_LIKE_IMAGE = (".png", ".jpg", ".jpeg", ".gif", ".webp", "fal.media", "fal-cdn", "replicate.delivery")
# The end of the text is still a prefix of a tag `extract` could take out (`main`'s
# stream_consumer_directives._PENDING_IMAGE_RE): "!", "![alt" (the alt may span lines),
# "![alt](https://ho", "<img src=\"...", a closing "</img". Only a "!" right after a word, a closing
# bracket or quote, or "!", "?", "." streams on: that is how prose ends a sentence.
_PENDING = re.compile(
    r"""!\[[^\]]*(?:\](?:\([^)\s]*)?)?\Z|(?<![\w)\]"'\u201d\u2019!?.*_~`])!\Z"""
    r"""|<(?:i(?:m(?:g(?:\s+(?:s(?:r(?:c(?:=["']?[^\s"'<>]*["']?\s*/?)?)?)?)?)?)?)?)?\Z"""
    r"""|</(?:i(?:m(?:g)?)?)?\Z""")
LIMIT = 20 * 1024 * 1024      # `main`'s inbound media cap (gateway.platforms.base.get_inbound_media_max_bytes)
RETRIES = 2                   # `main`'s cache_image_from_url: timeouts, 429 and 5xx, 1.5 s then 3 s apart
TIMEOUT = 30.0
_ACCEPT = "image/*,*/*;q=0.8"
_USER_AGENT = "Mozilla/5.0 (compatible; HermesAgent/1.0)"


@dataclass(frozen=True, slots=True)
class Linked:
    url: str
    alt: str = ""

    @property
    def animated(self) -> bool:
        """A GIF by its URL's path (`main`'s `_is_animation_url`)."""
        return self.url.lower().split("?")[0].endswith(".gif")

    def text(self) -> str:
        """The picture as a message where it cannot go as one (`main`'s base `send_image`)."""
        return f"{self.alt}\n{self.url}" if self.alt else self.url


def extract(text: str) -> tuple[list[Linked], str]:
    """The pictures *text* links and the text without their tags (other image tags stay; runs of
    blank lines left behind close up)."""
    if "![" not in text and "<img" not in text:
        return [], text
    found = [Linked(m.group(2), m.group(1)) for m in re.finditer(MD_TAG, text)
             if any(marker in m.group(2).lower() for marker in _LOOKS_LIKE_IMAGE)]
    found += [Linked(m.group(1)) for m in re.finditer(HTML_TAG, text)]
    if not found:
        return found, text
    urls = {image.url for image in found}

    def drop(match: re.Match[str]) -> str:
        url = match.group(2) if match.lastindex and match.lastindex >= 2 else match.group(1)
        return "" if url in urls else match.group(0)

    cleaned = re.sub(HTML_TAG, drop, re.sub(MD_TAG, drop, text))
    return found, re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def hide(text: str) -> str:
    """*text* as a preview shows it: each tag `extract` takes out goes with up to two line breaks
    after it, and nothing else changes, so every frame stays a prefix of the next."""
    found, _ = extract(text)
    if not found:
        return text
    urls = {image.url for image in found}
    for pattern, group in ((MD_TAG, 2), (HTML_TAG, 1)):
        text = re.sub(f"(?:{pattern})(?:\\r?\\n){{0,2}}",
                      lambda m, g=group: "" if m.group(g) in urls else m.group(0), text)
    return text


def pending(shown: str) -> bool:
    """The end of a shown preview may still become a tag `extract` takes out: hold the frame."""
    return _PENDING.search(shown) is not None


type Write = Callable[[Outbound], Awaitable[SendResult]]


@dataclass(frozen=True, slots=True)
class Fetcher:
    """Downloads a linked picture into the profile's image cache."""

    cache: Path                    # <home>/cache/images
    environ: Mapping[str, str]
    policy: UrlPolicy
    pause: Callable[[float], Awaitable[None]] = asyncio.sleep

    @classmethod
    def of(cls, home: Path, config: Mapping[str, Any], environ: Mapping[str, str]) -> Fetcher:
        return cls(home / "cache" / "images", environ, UrlPolicy.from_settings(Config(config), environ))

    async def refused(self, image: Linked) -> bool:
        """The URL guard refuses *image*'s URL (logged)."""
        refusal = await asyncio.to_thread(self.policy.refusal, image.url)
        if refusal is not None:
            log.warning("linked image refused by the URL guard (%s)", refusal)
        return refusal is not None

    async def fetch(self, image: Linked) -> Path | None:
        """The picture on disk, or None (logged) when the guard refuses it or it cannot be had."""
        http = Http(self.environ, self.policy, timeout=TIMEOUT, user_agent=_USER_AGENT)
        for attempt in range(RETRIES + 1):
            try:
                response = await asyncio.to_thread(http.get, image.url, headers={"Accept": _ACCEPT},
                                                   max_bytes=LIMIT)
            except Blocked as error:
                log.warning("linked image refused by the URL guard (%s)", error)
                return None
            except HttpError as error:
                if error.status < 429 or attempt == RETRIES:
                    log.warning("linked image download failed: HTTP %s", error.status)
                    return None
            except TooLarge:
                log.warning("linked image is larger than %d bytes", LIMIT)
                return None
            except (OSError, ValueError) as error:
                if attempt == RETRIES:
                    log.warning("linked image download failed: %s", type(error).__name__)
                    return None
            else:
                if (kind := sniff(response.body)) is None:
                    log.warning("linked image is not an image (%d bytes)", len(response.body))
                    return None
                try:
                    return await asyncio.to_thread(self._keep, image, response.body, kind)
                except OSError as error:
                    log.warning("linked image could not be kept: %s", type(error).__name__)
                    return None
            await self.pause(1.5 * (attempt + 1))
        return None

    def _keep(self, image: Linked, data: bytes, mime: str) -> Path:
        directory = self.cache / f"link_{uuid.uuid4().hex[:12]}"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / file_name(image.url, mime)
        path.write_bytes(data)
        path.chmod(0o600)
        return path


_PICTURE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".avif", ".heic")
NAME_LIMIT = 128


def file_name(url: str, kind: str) -> str:
    """The name a downloaded picture is sent under: the URL's last path segment when it names a picture
    file (`main`'s Matrix and Mattermost `url.rsplit("/", 1)[-1].split("?")[0]`), else `image.<ext>` from
    the type its bytes declare (*kind*, as `main`'s Discord named one so it shows inline)."""
    name = url.rsplit("/", 1)[-1].split("?")[0]
    if (len(name) > NAME_LIMIT or not name.lower().endswith(_PICTURE_SUFFIXES)
            or any(c in name for c in "\\\x00")):
        return f"image.{extension(kind)}"
    return name


def extension(content_type: str) -> str:
    """A downloaded picture's extension (`main`'s Discord `_image_ext_from_content_type`)."""
    if "jpeg" in content_type or "jpg" in content_type:
        return "jpg"
    if "gif" in content_type:
        return "gif"
    if "webp" in content_type:
        return "webp"
    return "png"


class Sent(enum.Enum):
    PICTURE = "picture"     # the platform shows it as a picture (or animation)
    LINK = "link"           # its alt text and URL went as a message
    NOTHING = "nothing"


async def send(image: Linked, target: ReplyTarget, caps: AdapterCaps, write: Write, fetcher: Fetcher) -> Sent:
    """One linked picture to *target* in the platform's way."""
    caption = image.alt or None
    mode = caps.image_links
    if mode is ImageLinks.NATIVE and not image.animated and await fetcher.refused(image):
        mode = ImageLinks.TEXT       # `main`'s Telegram checked a photo's URL before handing it over
    if mode is ImageLinks.NATIVE:
        sent = await write(Outbound(target, key=f"image:{image.url}",
                                    native=OutImage(image.url, image.alt, image.animated)))
        if not _plainly_refused(sent):
            return _fate(sent)
        log.warning("%s: the platform refused the linked image: %s", target.chat.platform, sent.error)
        mode = ImageLinks.FILE if MediaKind.IMAGE in caps.files else ImageLinks.TEXT
    path = await fetcher.fetch(image) if mode is ImageLinks.FILE and MediaKind.IMAGE in caps.files else None
    if path is not None:
        file = OutFile(str(path), MediaKind.IMAGE, caption)
        sent = await write(Outbound(target, key=f"image:{image.url}", file=file))
        if not _plainly_refused(sent):
            return _fate(sent)
        log.warning("%s: sending the linked image failed: %s", target.chat.platform, sent.error)
    sent = await write(Outbound(target, image.text(), key=f"image-text:{image.url}"))
    return Sent.LINK if sent.outcome is not Outcome.REFUSED else Sent.NOTHING


def _plainly_refused(sent: SendResult) -> bool:
    return sent.outcome is Outcome.REFUSED and sent.retry_after is None and not sent.gone


def _fate(sent: SendResult) -> Sent:
    """A picture write that was not plainly refused: shown, or maybe shown (never sent again)."""
    return Sent.NOTHING if sent.outcome is Outcome.REFUSED else Sent.PICTURE


type Picture = Linked | OutFile
"""A picture a reply sends: one it links, or an image file it names (a `MEDIA:` directive)."""


async def send_all(pictures: Sequence[Picture], target: ReplyTarget, caps: AdapterCaps, write: Write,
                   fetcher: Fetcher) -> list[Sent]:
    """*pictures* to *target* in order, grouped as the platform's messages carry them; what became of
    each, in the same order."""
    fates: dict[int, Sent] = {}
    order = list(enumerate(pictures))
    if caps.image_links is ImageLinks.NATIVE:   # GIFs first, one by one (`main`'s Telegram)
        for at, picture in order:
            if isinstance(picture, Linked) and picture.animated:
                fates[at] = await send(picture, target, caps, write, fetcher)
        order = [(at, picture) for at, picture in order if at not in fates]
    if caps.pictures == 1 or MediaKind.IMAGE not in caps.files:
        for at, picture in order:
            fates[at] = await _one(picture, target, caps, write, fetcher)
        return [fates[at] for at in range(len(pictures))]
    for start in range(0, len(order), caps.pictures):
        chunk = order[start:start + caps.pictures]
        items: list[tuple[int, Picture, OutFile | OutImage]] = []
        for at, picture in chunk:
            item = await _ready(picture, caps, fetcher)
            if item is None:
                fates[at] = await _link(picture, target, write)
            else:
                items.append((at, picture, item))
        if len(items) == 1:
            at, picture, item = items[0]
            fates[at] = await _one(picture, target, caps, write, fetcher, ready=item)
            continue
        if not items:
            continue
        key = "pictures:" + "|".join(_key(picture) for _, picture, _ in items)
        sent = await write(Outbound(target, key=key, native=OutPictures(tuple(item for _, _, item in items))))
        if not _plainly_refused(sent):
            fates.update((at, _fate(sent)) for at, _, _ in items)
            continue
        log.warning("%s: the platform refused %d pictures as one message: %s", target.chat.platform, len(items),
                    sent.error)
        for at, picture, item in items:
            fates[at] = await _one(picture, target, caps, write, fetcher, ready=item)
    return [fates[at] for at in range(len(pictures))]


async def _ready(picture: Picture, caps: AdapterCaps, fetcher: Fetcher) -> OutFile | OutImage | None:
    """*picture* as one item of a group: a file (a linked one downloaded), or its URL where the platform
    fetches it; None when it can only go as its link."""
    if isinstance(picture, OutFile):
        return picture
    if caps.image_links is ImageLinks.NATIVE and not await fetcher.refused(picture):
        return OutImage(picture.url, picture.alt, picture.animated)
    if caps.image_links is ImageLinks.TEXT:
        return None
    path = await fetcher.fetch(picture)
    return None if path is None else OutFile(str(path), MediaKind.IMAGE, picture.alt or None, url=picture.url)


async def _one(picture: Picture, target: ReplyTarget, caps: AdapterCaps, write: Write, fetcher: Fetcher, *,
               ready: OutFile | OutImage | None = None) -> Sent:
    """One picture as its own message (a downloaded one is not fetched again)."""
    if isinstance(ready, OutFile):
        file = ready
    elif isinstance(picture, OutFile):
        file = picture
    else:
        return await send(picture, target, caps, write, fetcher)
    sent = await write(Outbound(target, key=f"image:{file.url}" if file.url else f"file:{file.path}", file=file))
    if not _plainly_refused(sent):
        return _fate(sent)
    log.warning("%s: sending the picture failed: %s", target.chat.platform, sent.error)
    return await _link(picture, target, write) if isinstance(picture, Linked) else Sent.NOTHING


async def _link(picture: Picture, target: ReplyTarget, write: Write) -> Sent:
    if not isinstance(picture, Linked):
        return Sent.NOTHING
    sent = await write(Outbound(target, picture.text(), key=f"image-text:{picture.url}"))
    return Sent.LINK if sent.outcome is not Outcome.REFUSED else Sent.NOTHING


def _key(picture: Picture) -> str:
    return picture.url if isinstance(picture, Linked) else picture.path
