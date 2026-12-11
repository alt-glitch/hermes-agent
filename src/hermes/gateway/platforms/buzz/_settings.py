"""Buzz's settings for one profile, read as `main` read them: the profile's environment first, then
the platform's block; the key from `BUZZ_PRIVATE_KEY` or a credentials file, checked here so a bad
one stops the platform at once with the reason."""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hermes.core.secret import Secret
from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms.buzz import _nostr

if TYPE_CHECKING:
    from hermes.gateway.config import PlatformSettings

_KEY_FIELDS = ("nsec", "private_key_hex", "private_key")


@dataclass(frozen=True, slots=True)
class Settings:
    relay: str
    key: Secret
    auth_tag: str
    cli_path: str
    channels: tuple[str, ...] = ()
    poll_interval: float = 4.0
    require_mention: bool = True
    transport: str = "auto"
    allowed: frozenset[str] = frozenset()
    reaction_only: frozenset[str] = frozenset()
    origins: frozenset[tuple[str, int]] = frozenset()
    flat: bool = False
    """Replies post at the channel level instead of under the message (`BUZZ_REPLY_IN_THREAD=false`)."""


def origin(value: str) -> tuple[str, int] | None:
    """A host or URL as the exact HTTPS origin an attachment may come from."""
    raw = str(value or "").strip()
    try:
        parts = urlsplit(raw if "://" in raw else f"//{raw}")
        host, port = (parts.hostname or "").lower().rstrip("."), parts.port or 443
    except ValueError:
        return None
    return (host, port) if host and parts.scheme in ("", "https", "wss") else None


def _csv(value: object) -> list[str]:
    items = value.split(",") if isinstance(value, str) else value if isinstance(value, list | tuple) else []
    return [str(item).strip() for item in items if str(item).strip()]


def _credentials(settings: PlatformSettings) -> dict[str, Any]:
    configured = settings.env("BUZZ_CREDENTIALS_FILE") or str(settings.extra.get("credentials_file") or "").strip()
    home = Path(settings.env("HOME") or Path.home())
    if configured:
        candidates = [Path(configured.replace("~", str(home), 1) if configured.startswith("~") else configured)]
    else:
        try:
            candidates = sorted((home / ".config" / "buzz").glob("*credentials*.json"))
        except OSError:
            candidates = []
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and any(isinstance(data.get(f), str) and data[f].strip() for f in _KEY_FIELDS):
            return data
    return {}


def _cli(settings: PlatformSettings) -> str:
    configured = settings.env("BUZZ_CLI_PATH") or str(settings.extra.get("cli_path") or "").strip()
    home = Path(settings.env("HOME") or Path.home())
    if configured:
        path = Path(str(home) + configured[1:] if configured.startswith("~") else configured)
        return str(path) if path.is_file() else ""
    found = shutil.which("buzz", path=settings.env("PATH"))
    return found or (str(home / "bin" / "buzz") if (home / "bin" / "buzz").is_file() else "")


def read(settings: PlatformSettings) -> Settings:
    extra = settings.extra

    def value(env: str, key: str, default: Any = None) -> Any:
        found = settings.env(env)
        return found if found is not None else extra.get(key, default)

    relay = str(value("BUZZ_RELAY_URL", "relay_url", "") or "").strip()
    if not relay:
        raise Fatal("Buzz: BUZZ_RELAY_URL must be set")
    cli = _cli(settings)
    if not cli:
        raise Fatal("Buzz: buzz CLI binary not found (set BUZZ_CLI_PATH or put 'buzz' on PATH)")
    key = settings.secret("BUZZ_PRIVATE_KEY")
    stored = _credentials(settings) if not key or settings.env("BUZZ_CREDENTIALS_FILE") or extra.get(
        "credentials_file") else {}
    key = key or next((Secret(str(stored[f]).strip()) for f in _KEY_FIELDS
                       if isinstance(stored.get(f), str) and stored[f].strip()), None)
    if not key:
        raise Fatal("Buzz: no private key (set BUZZ_PRIVATE_KEY or a credentials file)")
    try:
        _nostr.secret_key(key.reveal())   # checked here so a bad key is a clear `Fatal`
        raw_tag = settings.env("BUZZ_AUTH_TAG") or stored.get("auth_tag") or ""
        tag = json.dumps(_nostr.auth_tag(raw_tag), separators=(",", ":")) if raw_tag else ""
    except ValueError as error:
        raise Fatal(f"Buzz: invalid owner-auth configuration — {error}") from None
    try:
        interval = max(1.0, float(value("BUZZ_POLL_INTERVAL", "poll_interval", 4.0) or 4.0))
    except (TypeError, ValueError):
        interval = 4.0
    transport = str(value("BUZZ_TRANSPORT", "transport", "auto") or "auto").strip().lower()
    mode = str(settings.env("BUZZ_REPLY_TO_MODE") or settings.reply_to_mode or "first").strip().lower()
    in_thread = value("BUZZ_REPLY_IN_THREAD", "reply_in_thread")
    origins = {o for o in map(origin, [relay, *_csv(extra.get("attachment_hosts", []))]) if o is not None}
    return Settings(
        relay=relay, key=key, auth_tag=tag, cli_path=cli, channels=tuple(_csv(value("BUZZ_CHANNELS", "channels", []))),
        poll_interval=interval,
        require_mention=str(value("BUZZ_REQUIRE_MENTION", "require_mention", True)).strip().lower()
        not in ("false", "0", "no", "off"),
        transport=transport if transport in ("auto", "websocket", "poll") else "auto",
        allowed=_pubkeys(value("BUZZ_ALLOWED_USERS", "allowed_users", [])),
        reaction_only=_pubkeys(value("BUZZ_REACTION_ONLY_USERS", "reaction_only_users", [])),
        origins=frozenset(origins),
        flat=mode == "off" or (in_thread is not None and str(in_thread).strip().lower() in ("false", "0", "no", "off")))


def _pubkeys(value: object) -> frozenset[str]:
    return frozenset(k for k in map(_nostr.hex_pubkey, _csv(value)) if k)
