"""Result caches. Both sit after every safety gate: a hit skips only the vendor call.

- The search memo lives with the conversation: a TTL entry per (vendor, folded query, limit bucket),
  single-flighted so concurrent identical calls make one paid request. Only successful, non-rescued
  replies are kept.
- The extract cache is on disk under `cache/web/` (shared across processes): one body file per
  (url, format, vendor) and an index of at most 500 entries recording when each was fetched, a digest
  of its body and the URL it was really fetched from (a hit is judged again under that URL).
  Loopback, LAN and `web.cache_exempt_hosts` URLs are never cached.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import re
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from hermes.core.fs import FileLock, write_json
from hermes.tools.web._pages import MAX_STORED_CHARS, host_slug, write_private
from hermes.tools.web._settings import WebSettings

_BUCKETS = (10, 20, 50, 100)
_INDEX = "extract-index.json"
_MAX_ENTRIES = 500


def bucket(limit: int) -> int:
    return next((b for b in _BUCKETS if limit <= b), _BUCKETS[-1])


def fold(query: str) -> str:
    return re.sub(r"\s+", " ", (query or "").strip().lower())


@dataclass
class SearchMemo:
    entries: dict[tuple[str, str, int], tuple[float, dict[str, Any]]] = field(default_factory=dict)
    flights: dict[tuple[str, str, int], threading.Lock] = field(default_factory=dict)
    guard: threading.Lock = field(default_factory=threading.Lock)

    def lookup(self, key: tuple[str, str, int]) -> dict[str, Any] | None:
        with self.guard:
            hit = self.entries.get(key)
            if hit is None or time.monotonic() >= hit[0]:
                self.entries.pop(key, None)
                return None
            return copy.deepcopy(hit[1])

    def store(self, key: tuple[str, str, int], reply: dict[str, Any], ttl: float) -> None:
        if not reply.get("success"):
            return
        with self.guard:
            now = time.monotonic()
            for stale in [k for k, (expiry, _) in self.entries.items() if now >= expiry]:
                del self.entries[stale]
            self.entries[key] = (now + ttl, copy.deepcopy(reply))

    @contextmanager
    def flight(self, key: tuple[str, str, int]) -> Generator[None]:
        with self.guard:
            lock = self.flights.setdefault(key, threading.Lock())
            if len(self.flights) > 256:  # never drop a held lock: its holder's waiters need it
                self.flights = {k: v for k, v in self.flights.items() if v.locked() or k == key}
        with lock:
            yield


def _local(url: str) -> bool:
    host = (urlparse(url).hostname or "").strip("[]").lower()
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        return True
    if "." not in host and ":" not in host:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_unspecified


def _exempt(url: str, patterns: tuple[str, ...]) -> bool:
    host = (urlparse(url).hostname or "").strip("[]").lower().strip(".")
    for raw in patterns:
        pattern = raw.lower().strip().strip(".").removeprefix("*.")
        if host and pattern and (host == pattern or host.endswith("." + pattern)):
            return True
    return False


def _sha(content: str) -> str:
    text = content.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ExtractCache:
    s: WebSettings
    root: Path

    @classmethod
    def at(cls, s: WebSettings) -> ExtractCache:
        return cls(s, s.home / "cache" / "web")

    def _cacheable(self, url: str) -> bool:
        return self.s.cache_enabled and not _local(url) and not _exempt(url, self.s.cache_exempt_hosts)

    def _digest(self, url: str, fmt: str | None, vendor: str) -> str:
        return hashlib.sha256(f"{url}\n{fmt or 'markdown'}\n{vendor}".encode()).hexdigest()[:16]

    def _index(self) -> dict[str, Any]:
        try:
            data = json.loads((self.root / _INDEX).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, index: dict[str, Any]) -> None:
        if len(index) > _MAX_ENTRIES:
            newest = sorted(index.items(), key=lambda kv: kv[1].get("fetched_at", 0), reverse=True)
            index = dict(newest[:_MAX_ENTRIES])
        write_json(self.root / _INDEX, index)

    def get(self, url: str, fmt: str | None, vendor: str) -> dict[str, Any] | None:
        if not self._cacheable(url):
            return None
        entry = self._index().get(self._digest(url, fmt, vendor))
        if not isinstance(entry, dict) or time.time() - float(entry.get("fetched_at", 0)) >= self.s.cache_ttl:
            return None
        try:
            path = Path(entry["file"])
            if self.root.resolve() not in path.resolve().parents:
                return None
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, KeyError, TypeError):
            return None
        if ("content_sha256" in entry or "final_url" in entry) and entry.get("content_sha256") != _sha(content):
            return None
        return {"url": url, "title": entry.get("title", ""), "content": content, "error": None, "cached": True,
                "final_url": entry.get("final_url") or url}

    def put(self, url: str, content: str, title: str, fmt: str | None, vendor: str, final_url: str = "") -> None:
        if not content or not self._cacheable(url) or len(content) > MAX_STORED_CHARS:
            return
        path = self.root / f"{host_slug(url)}-{self._digest(url, fmt, vendor)}.cache.md"
        try:
            write_private(path, content)
            with FileLock(self.root / f"{_INDEX}.lock"):
                index = self._index()
                entry = {"url": url, "file": str(path), "title": title or "", "fetched_at": time.time(),
                         "content_sha256": _sha(content)}
                if final_url and final_url != url:
                    entry["final_url"] = final_url
                index[self._digest(url, fmt, vendor)] = entry
                self._save(index)
        except OSError:
            return
