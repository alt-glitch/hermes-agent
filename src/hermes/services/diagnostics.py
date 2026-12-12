"""Public debug summaries. Only known setting names and counters enter the upload body."""

import json
import platform
import re
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx

from hermes.core import fs, tls
from hermes.core.config import schema
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.log_tail import Filters, path_of, tail

_PASTE = re.compile(r"https://paste\.rs/[a-zA-Z0-9_-]+")
_FALLBACK = re.compile(r"https://dpaste\.com/[a-zA-Z0-9_-]+/?")
_LIFETIME = 6 * 3600


def summary(home: Home, version: str) -> str:
    config = ConfigStore(home.path).document().data
    counts = {}
    for name in ("agent", "gateway", "errors"):
        path = path_of(name, home)
        try:
            lines = tail(path, 200, Filters())
        except OSError:
            # A missing or rotating log must not prevent the rest of the report.
            continue
        counts[name] = {level: sum(f" {level} " in line for line in lines) for level in ("WARNING", "ERROR")}
    sections = {field.path[0] for field in schema.fields()}
    return json.dumps({"hermes": version, "python": platform.python_version(), "os": platform.system(),
                       "config_sections": sorted(sections.intersection(config)), "recent_counts": counts}, indent=2)


def _read(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError("Invalid paste queue.")
    return data


def _client(environ: Mapping[str, str]) -> httpx.Client:
    return httpx.Client(timeout=12, verify=tls.context(environ), headers={"User-Agent": "hermes-agent/debug-share"})


def share(home: Home, version: str, environ: Mapping[str, str]) -> str:
    body = summary(home, version)
    path = home.mkdir("pastes") / "pending.json"
    with _client(environ) as client:
        try:
            response = client.post("https://paste.rs/", content=body, headers={"Content-Type": "text/plain"})
            url = response.raise_for_status().text.strip()
        except httpx.HTTPError:
            try:
                response = client.post("https://dpaste.com/api/", data={"content": body, "expiry_days": "1"})
                url = response.raise_for_status().text.strip()
            except httpx.HTTPError:
                raise ValueError("Could not upload the debug summary.") from None
            if not _FALLBACK.fullmatch(url):
                raise ValueError("Unexpected paste service URL.") from None
            return url
        if not _PASTE.fullmatch(url):
            raise ValueError("Unexpected paste service URL.")
        try:
            with fs.FileLock.beside(path):
                queue = _read(path)
                queue.append({"url": url, "expire_at": time.time() + _LIFETIME})
                fs.write_secret(path, json.dumps(queue))
        except (ValueError, OSError):
            with suppress(httpx.HTTPError):
                client.delete(url)
            raise
        return url


def expire(home: Home, environ: Mapping[str, str]) -> None:
    """Retry failed deletions on the next sweep. Never send an arbitrary URL from disk."""
    path = home.path / "pastes" / "pending.json"
    if not path.is_file() or path.is_symlink() or path.parent.is_symlink():
        return
    now = time.time()
    with fs.FileLock.beside(path):
        expired = {row["url"] for row in _read(path) if isinstance(row.get("url"), str)
                   and _PASTE.fullmatch(row["url"]) and isinstance(row.get("expire_at"), int | float)
                   and row["expire_at"] <= now}
    if not expired:
        return
    done = set()
    with _client(environ) as client:
        for url in expired:
            try:
                response = client.delete(url)
                if response.is_success or response.status_code in (404, 410):
                    done.add(url)
            except httpx.HTTPError:
                continue
    if done:
        with fs.FileLock.beside(path):
            kept = [row for row in _read(path) if row.get("url") not in done or row.get("expire_at", 0) > now]
            fs.write_secret(path, json.dumps(kept))
