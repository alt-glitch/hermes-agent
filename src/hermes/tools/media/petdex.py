"""Petdex gallery client. Every download, including the next redirect, must use a gallery host."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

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
