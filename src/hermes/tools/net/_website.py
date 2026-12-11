"""The user's website blocklist (`security.website_blocklist`): config domains plus shared list files.

Read from the profile's own config file tree (as `main` reads the raw file, so a section that names
`domains` without `enabled` is on). A malformed section fails open with a warning: a typo must not
take every URL tool down. Shared-file paths are relative to the profile home.
"""
from __future__ import annotations

import fnmatch
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Block:
    url: str
    host: str
    rule: str
    source: str

    @property
    def message(self) -> str:
        return f"Blocked by website policy: '{self.host}' matched rule '{self.rule}' from {self.source}"

    def as_dict(self) -> dict[str, str]:
        return {"url": self.url, "host": self.host, "rule": self.rule, "source": self.source,
                "message": self.message}


def _rule(raw: Any) -> str | None:
    if not isinstance(raw, str) or not (value := raw.strip().lower()) or value.startswith("#"):
        return None
    if "://" in value:
        parsed = urlparse(value)
        value = parsed.netloc or parsed.path
    return value.split("/", 1)[0].strip().rstrip(".").removeprefix("www.") or None


def _file_rules(path: Path) -> list[str]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        logger.warning("Shared blocklist file not found (skipping): %s", path)
        return []
    except (OSError, UnicodeDecodeError) as error:
        logger.warning("Failed to read shared blocklist file %s (skipping): %s", path, error)
        return []
    return [r for r in map(_rule, raw.splitlines()) if r]


def _host(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or parsed.netloc or "").strip().lower().rstrip(".")
    if not host and "://" not in url:
        parsed = urlparse(f"//{url}")
        host = (parsed.hostname or parsed.netloc or "").strip().lower().rstrip(".")
    return host


def _matches(host: str, pattern: str) -> bool:
    if pattern.startswith("*."):
        return fnmatch.fnmatch(host, pattern)
    return host == pattern or host.endswith(f".{pattern}")


@dataclass(frozen=True, slots=True)
class WebsitePolicy:
    enabled: bool = False
    rules: tuple[tuple[str, str], ...] = ()      # (pattern, source)

    @classmethod
    def load(cls, user_config: Mapping[str, Any], home: Path) -> WebsitePolicy:
        try:
            return cls._parse(user_config, home)
        except ValueError as error:
            logger.warning("Website policy config error (failing open): %s", error)
            return cls()

    @classmethod
    def _parse(cls, user_config: Mapping[str, Any], home: Path) -> WebsitePolicy:
        security = user_config.get("security")
        if security is not None and not isinstance(security, Mapping):
            raise ValueError("security must be a mapping")
        section = (security or {}).get("website_blocklist")
        if section is not None and not isinstance(section, Mapping):
            raise ValueError("security.website_blocklist must be a mapping")
        section = section or {}
        enabled, domains, files = section.get("enabled", False), section.get("domains") or [], \
            section.get("shared_files") or []
        if not isinstance(enabled, bool):
            raise ValueError("security.website_blocklist.enabled must be a boolean")
        if not isinstance(domains, list) or not isinstance(files, list):
            raise ValueError("security.website_blocklist.domains must be a list")
        pairs = [(r, "config") for r in map(_rule, domains) if r]
        for entry in files:
            if isinstance(entry, str) and entry.strip():
                path = Path(entry).expanduser()
                path = path if path.is_absolute() else (home / path).resolve()
                pairs += [(r, str(path)) for r in _file_rules(path)]
        return cls(enabled, tuple(dict.fromkeys(pairs)))

    def check(self, url: str) -> Block | None:
        if not self.enabled or not self.rules:
            return None
        host = _host(url)
        if not host:
            return None
        for pattern, source in self.rules:
            if _matches(host, pattern):
                logger.info("Blocked URL %s — matched rule '%s' from %s", url, pattern, source)
                return Block(url, host, pattern, source)
        return None
