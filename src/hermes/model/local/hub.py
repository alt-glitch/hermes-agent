"""Hugging Face, behind the curated catalog: search GGUF repositories and list the builds one offers.

Acquisition only. A browsed download lands in the models directory and from then on is a model like any
other. Fit here is a coarse verdict from file size (a GGUF's size is close to its weights in memory).
"""

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Final, Literal
from urllib.parse import quote

import httpx

from hermes.model.local.catalog import LocalModelId
from hermes.model.local.fit import GIB, Budget

DEFAULT_ENDPOINT: Final = "https://huggingface.co"
_ROUGH_KV_AND_OVERHEAD: Final = 4 * GIB
_CACHE_TTL_S: Final = 300.0
_CACHE_MAX: Final = 128
_QUANT: Final = re.compile(r"(?:IQ|Q)\d[_A-Z0-9]*|F16|BF16|F32", re.IGNORECASE)
_SPLIT: Final = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.IGNORECASE)

type Fit = Literal["fits-gpu", "needs-ram", "too-big", "unknown"]


class HubError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Hit:
    repo: str
    downloads: int
    likes: int
    updated: str
    gated: bool


@dataclass(frozen=True, slots=True)
class FileGroup:
    """One downloadable build: a single GGUF or every part of a split one, in order."""

    label: str
    paths: tuple[str, ...]
    total_bytes: int
    fit: Fit = "unknown"


def rough_fit(group: FileGroup, budget: Budget) -> Fit:
    need = group.total_bytes + _ROUGH_KV_AND_OVERHEAD
    if need <= budget.usable_vram:
        return "fits-gpu"
    if need <= budget.usable_vram + budget.ram_available:
        return "needs-ram"
    return "too-big"


def _label(name: str) -> str:
    match = _QUANT.search(name)
    return match.group(0).upper() if match else name


def group_files(listing: object) -> list[FileGroup]:
    """Servable GGUFs of a repository tree, largest first: split parts collapse into one build;
    projectors, drafts and MTP heads are left out (they cannot serve)."""
    singles: list[FileGroup] = []
    splits: dict[str, list[tuple[int, str, int]]] = {}
    for row in listing if isinstance(listing, list) else []:
        path = str(row.get("path", "")) if isinstance(row, dict) else ""
        name = path.rsplit("/", 1)[-1].lower()
        if not name.endswith(".gguf") or name.startswith(("mmproj", "dspark", "mtp-")) or "draft" in name:
            continue
        size = int(row.get("size") or 0) if isinstance(row, dict) else 0
        match = _SPLIT.search(path)
        if match:
            splits.setdefault(path[: match.start()], []).append((int(match.group(1)), path, size))
        else:
            singles.append(FileGroup(_label(path), (path,), size))
    for stem, parts in splits.items():
        parts.sort()
        singles.append(FileGroup(_label(stem), tuple(p for _, p, _ in parts), sum(s for _, _, s in parts)))
    return sorted(singles, key=lambda g: g.total_bytes, reverse=True)


def browsed_model_id(paths: tuple[str, ...] | list[str]) -> LocalModelId:
    """The id a browsed download is staged under: the first file's name without its split suffix."""
    name = paths[0].rsplit("/", 1)[-1]
    return LocalModelId(re.sub(r"(?:-\d{5}-of-\d{5})?\.gguf$", "", name, flags=re.IGNORECASE))


class Hub:
    def __init__(self, client: httpx.Client, endpoint: str = DEFAULT_ENDPOINT, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.endpoint = endpoint.rstrip("/")
        self._client = client
        self._clock = clock
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, object]] = {}

    def file_url(self, repo: str, file: PurePosixPath, revision: str = "main") -> str:
        return f"{self.endpoint}/{repo}/resolve/{revision}/{quote(str(file))}"

    def _json(self, url: str) -> object:
        now = self._clock()
        with self._lock:
            hit = self._cache.get(url)
            if hit is not None and now - hit[0] < _CACHE_TTL_S:
                return hit[1]
        try:
            response = self._client.get(url, timeout=15, follow_redirects=True,
                                        headers={"User-Agent": "hermes-local-models"})
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise HubError(str(error)) from None
        with self._lock:
            if len(self._cache) >= _CACHE_MAX:
                self._cache.pop(min(self._cache, key=lambda key: self._cache[key][0]))
            self._cache[url] = (now, data)
        return data

    def search(self, query: str, limit: int = 20) -> list[Hit]:
        if not query.strip():
            return []
        bounded = max(1, min(limit, 50))
        url = (f"{self.endpoint}/api/models?search={quote(query.strip())}&filter=gguf&sort=downloads"
               f"&direction=-1&limit={bounded}")
        rows = self._json(url)
        return [Hit(repo=str(m.get("id", "")), downloads=int(m.get("downloads") or 0), likes=int(m.get("likes") or 0),
                    updated=str(m.get("lastModified") or ""), gated=bool(m.get("gated")))
                for m in (rows if isinstance(rows, list) else []) if isinstance(m, dict)]

    def files(self, repo: str, budget: Budget) -> list[FileGroup]:
        listing = self._json(f"{self.endpoint}/api/models/{quote(repo)}/tree/main?recursive=true")
        return [replace(g, fit=rough_fit(g, budget)) for g in group_files(listing)]
