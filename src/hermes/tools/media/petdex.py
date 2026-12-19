"""Petdex gallery client. Every download, including the next redirect, must use a gallery host."""

import contextlib
import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image

from hermes.core import tls
from hermes.store.pets import MAX_BYTES, Pet, PetError, Pets, display_name, valid_name

MANIFEST = "https://petdex.dev/api/manifest"


@dataclass(frozen=True, slots=True)
class Entry:
    slug: str
    name: str
    kind: str = ""
    url: str = ""


def _download(url: str, environ: Mapping[str, str]) -> bytes:
    with httpx.Client(verify=tls.context(environ), timeout=15) as client:
        for _ in range(5):
            target = urlsplit(url)
            host = target.hostname or ""
            if (target.scheme != "https" or target.username is not None or target.port not in (None, 443)
                    or not (host == "petdex.dev" or host.endswith(".petdex.dev"))):
                raise PetError("Petdex returned an unsupported download address.")
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                response.raise_for_status()
                result = bytearray()
                for part in response.iter_bytes():
                    if len(result) + len(part) > MAX_BYTES:
                        raise PetError("Petdex response is too large.")
                    result.extend(part)
                return bytes(result)
    raise PetError("Petdex redirected too many times.")


def gallery(environ: Mapping[str, str]) -> tuple[Entry, ...]:
    raw = json.loads(_download(MANIFEST, environ))
    if not isinstance(raw, dict) or not isinstance(raw.get("pets"), list):
        raise PetError("Petdex returned no gallery.")
    result: dict[str, Entry] = {}
    for row in raw["pets"]:
        if not isinstance(row, dict):
            continue
        slug, url = row.get("slug"), row.get("spritesheetUrl")
        if isinstance(slug, str) and valid_name(slug) and isinstance(url, str):
            result[slug] = Entry(slug, display_name(row.get("displayName"), slug),
                                 display_name(row.get("kind"), ""), url)
    return tuple(result.values())


def install(store: Pets, slug: str, environ: Mapping[str, str], *, force: bool = False) -> Pet:
    if not force and (present := store.load(slug)):
        return present
    entry = next((pet for pet in gallery(environ) if pet.slug == slug), None)
    if not entry:
        raise PetError(f"pet '{slug}' is not in the petdex manifest")
    return store.install(slug, entry.name, _download(entry.url, environ), force=force)


THUMB_FRAME = (192, 208)
"""A petdex sheet's cell; the idle frame is the top-left one (main agent/pet/store.py _THUMB_FRAME_W/H)."""
THUMB_WIDTH = 96
"""Drawn at about 40 px; twice that keeps it crisp on HiDPI (main _THUMB_W)."""


def thumbnail(store: Pets, slug: str, url: str, environ: Mapping[str, str]) -> bytes | None:
    """The idle frame of `slug` as a small PNG for the picker (main store.thumbnail_png): from the installed sheet,
    else from `url` when it is a gallery download; cached under pets/.thumbs where main keeps it. None when there is
    no readable sheet."""
    if not valid_name(slug):
        return None
    cache = store.root / ".thumbs" / f"{slug}.png"
    with contextlib.suppress(OSError):
        return cache.read_bytes()
    try:
        pet = store.load(slug)
        sheet = pet.read_sheet() if pet else _download(url, environ) if url else None
    except (OSError, PetError, httpx.HTTPError):
        return None
    if not sheet:
        return None
    try:
        with Image.open(io.BytesIO(sheet)) as image:
            frame = image.convert("RGBA").crop((0, 0, min(THUMB_FRAME[0], image.width),
                                                min(THUMB_FRAME[1], image.height)))
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    frame = frame.resize((THUMB_WIDTH, round(THUMB_WIDTH * THUMB_FRAME[1] / THUMB_FRAME[0])), Image.Resampling.NEAREST)
    out = io.BytesIO()
    frame.save(out, format="PNG")
    with contextlib.suppress(OSError):
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(out.getvalue())
    return out.getvalue()
