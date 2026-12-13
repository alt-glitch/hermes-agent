"""Single relay-settings reader and per-profile pairing store for hermes-mobile-app-connector.

Precedence everywhere relay settings are read:
  1. Explicit PlatformConfig.extra values (the operator's ``platforms.push`` in config.yaml).
  2. Operator-configured environment / Hermes profile secret scope
     (HERMES_MOBILE_PUSH_RELAY_URL, HERMES_MOBILE_PUSH_INSTALL_KEY).
  3. The plugin's own stored pairing in
     <profile_home>/plugin-data/hermes-mobile-push/pairing.json (mode 0600).

Operator values (1 and 2) are used exactly as set and never replaced by pairing.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Protocol
from pathlib import Path
from urllib.parse import urlsplit

try:
    import fcntl
    msvcrt = None
except ImportError:  # Windows: no fcntl, lock with msvcrt instead.
    fcntl = None
    import msvcrt

logger = logging.getLogger(__name__)

# Legacy data dir name kept so paired installs keep using one push data directory.
LEGACY_DATA_DIR_NAME = "hermes-mobile-push"
PAIRING_FILENAME = "pairing.json"

RELAY_URL_ENV = "HERMES_MOBILE_PUSH_RELAY_URL"
INSTALL_KEY_ENV = "HERMES_MOBILE_PUSH_INSTALL_KEY"

# Plain HTTP only to a relay on this machine (a local test relay): the install key
# rides in every request's Authorization header.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
RELAY_URL_RULE = "The push relay URL must start with https:// (http:// only for localhost)."
RELAY_URL_USERINFO_RULE = "The push relay URL must not carry a user name or password (user:pass@)."
RELAY_URL_QUERY_RULE = "The push relay URL must not carry a query string (?) or fragment (#)."
RELAY_URL_PORT_RULE = "The push relay URL's port must be a number from 1 to 65535."
RELAY_URL_CHARACTERS_RULE = "The push relay URL must not contain spaces, tabs, line breaks or other control characters."

# URL-safe capability token (secrets.token_urlsafe(32) is 43 chars of [A-Za-z0-9_-]).
_INSTALL_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{32,256}\Z")
INSTALL_KEY_RULE = (
    "The install key must be 32 to 256 URL-safe characters (letters, digits, '-' or '_')."
)


class PairingError(Exception):
    """Base error for pairing operations."""


class PairingInvalidError(PairingError):
    """Caller supplied an invalid relay URL or install key (HTTP 400).

    ``field`` names the offending request field; the message never carries its value."""

    def __init__(self, message: str, field: str | None = None):
        super().__init__(message)
        self.field = field


class PairingConflictError(PairingError):
    """Install is already paired with a different install key (HTTP 409)."""


class PairingStorageError(PairingError):
    """Pairing or preview-key storage could not be read or written (HTTP 503)."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: urllib would repeat the install key's Authorization header to
    wherever the reply points. The 3xx reply surfaces as an ``HTTPError``."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_relay_request(request, *, timeout):
    """Open a request to the push relay, which carries the install key as a bearer token: redirects are
    refused, so the key is never repeated to wherever a reply points (the 3xx surfaces as an ``HTTPError``)."""
    return urllib.request.build_opener(_NoRedirectHandler()).open(request, timeout=timeout)


class Profile(Protocol):
    """The profile a call is for: its home, its secrets and its ``platforms.push`` settings."""

    path: Path

    def secret(self, name: str) -> str: ...

    def push_config(self) -> dict: ...


@dataclass(frozen=True)
class RelaySettings:
    relay_url: str
    raw_relay_url: str
    install_key: str
    url_refused: bool
    source: str | None
    env_has_url: bool
    env_has_key: bool


@contextmanager
def _exclusive_lock(path: str | Path):
    """Hold an exclusive lock on *path* (created if missing) across processes."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
            return
        while True:
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)  # type: ignore[union-attr,attr-defined]
                break
            except OSError:
                continue
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[union-attr,attr-defined]


def relay_url_allowed(relay_url) -> bool:
    try:
        parts = urlsplit(str(relay_url or "").strip())
        host = parts.hostname
    except ValueError:
        return False
    return bool(host) and (parts.scheme == "https" or (parts.scheme == "http" and host in _LOOPBACK_HOSTS))


def relay_url_has_userinfo(relay_url) -> bool:
    """Whether *relay_url* carries ``user[:password]@`` credentials in its authority."""
    try:
        return "@" in urlsplit(str(relay_url or "").strip()).netloc
    except ValueError:
        return False


def relay_url_problem(relay_url) -> str | None:
    """Why *relay_url* cannot be paired, as a rule to show; None when it can.

    Stricter than :func:`relay_url_allowed`, which still decides whether an operator-configured
    URL is used: a URL the app sends must be plain ``scheme://host[:port][/path]``, so nothing
    the relay or a proxy would read differently is stored and reported ready."""
    if not isinstance(relay_url, str) or not relay_url:
        return RELAY_URL_RULE
    if any(char.isspace() or ord(char) < 0x20 or ord(char) >= 0x7F for char in relay_url):
        return RELAY_URL_CHARACTERS_RULE
    try:
        parts = urlsplit(relay_url)
    except ValueError:
        return RELAY_URL_RULE
    try:
        port = parts.port
    except ValueError:
        return RELAY_URL_PORT_RULE
    if not relay_url_allowed(relay_url):
        return RELAY_URL_RULE
    if relay_url_has_userinfo(relay_url):
        return RELAY_URL_USERINFO_RULE
    if "?" in relay_url or "#" in relay_url:
        return RELAY_URL_QUERY_RULE
    if port == 0 or parts.netloc.endswith(":"):
        return RELAY_URL_PORT_RULE
    return None


def public_relay_url(relay_url: str) -> str:
    """*relay_url* as shown in responses: scheme, host and path only. Any ``user[:password]@``, query
    string and fragment are removed, since an operator-configured URL can carry a token in either."""
    try:
        parts = urlsplit(relay_url)
    except ValueError:
        return ""
    return parts._replace(netloc=parts.netloc.rpartition("@")[2], query="", fragment="").geturl()


def install_key_valid(install_key) -> bool:
    return isinstance(install_key, str) and bool(_INSTALL_KEY_RE.fullmatch(install_key))


def install_id_for_key(install_key: str) -> str:
    """Lowercase SHA-256 hex digest of *install_key* (matches the relay and privacy.py)."""
    return hashlib.sha256(install_key.encode("utf-8")).hexdigest()


def pairing_path(home: Profile) -> Path:
    """Path to the profile's stored pairing file; never creates directories."""
    return home.path / "plugin-data" / LEGACY_DATA_DIR_NAME / PAIRING_FILENAME


def read_stored_pairing(home: Profile, *, strict: bool = False) -> dict[str, str]:
    """Read the profile's pairing.json without creating directories or logging secrets."""
    try:
        path = pairing_path(home)
    except Exception:
        if strict:
            raise
        # No profile home to read from (Hermes names none here): no stored pairing.
        logger.debug("No Hermes home for the stored push pairing", exc_info=True)
        return {}
    if not path.exists():
        return {}
    if not path.is_file():
        if strict:
            raise PairingStorageError("Stored pairing path is not a regular file.")
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if strict:
            raise PairingStorageError("Stored pairing file could not be read.") from None
        logger.debug("Could not read stored push pairing file")
        return {}
    if not isinstance(raw, dict):
        if strict:
            raise PairingStorageError("Stored pairing file has an unexpected format.")
        logger.debug("Stored push pairing file has an unexpected format")
        return {}
    result: dict[str, str] = {}
    for field in ("relay_url", "install_key"):
        value = raw.get(field)
        if value is None:
            continue
        if not isinstance(value, str):
            if strict:
                raise PairingStorageError("Stored pairing file has an invalid field.")
            continue
        cleaned = value.strip()
        if cleaned:
            result[field] = cleaned
    return result


def _write_json_atomic(path: Path, data: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
        except (AttributeError, OSError):
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(data, output, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def resolve_relay_settings(home: Profile, extra=None) -> RelaySettings:
    """Resolve relay URL and install key from extra, env/secret scope, then pairing.json.

    Operator values (extra, env, secrets) keep their bytes: only a URL's trailing ``/`` is dropped."""
    extra = extra or {}
    extra_url = _operator_value(extra.get("relay_url"))
    extra_key = _operator_value(extra.get("install_key"))
    # An explicit value wins outright: read the secret scope only for what extra lacks.
    env_url = "" if extra_url else home.secret(RELAY_URL_ENV)
    env_key = "" if extra_key else home.secret(INSTALL_KEY_ENV)

    stored: dict[str, str] = {}
    if not ((extra_url or env_url) and (extra_key or env_key)):
        stored = read_stored_pairing(home)
    stored_url = stored.get("relay_url", "")
    stored_key = stored.get("install_key", "")

    raw_relay_url = (extra_url or env_url or stored_url).rstrip("/")
    install_key = extra_key or env_key or stored_key
    url_refused = bool(raw_relay_url) and not relay_url_allowed(raw_relay_url)
    relay_url = "" if url_refused else raw_relay_url

    if env_url or env_key:
        source: str | None = "environment"
    elif stored_url or stored_key:
        source = "plugin"
    else:
        source = None

    return RelaySettings(
        relay_url=relay_url,
        raw_relay_url=raw_relay_url,
        install_key=install_key,
        url_refused=url_refused,
        source=source,
        env_has_url=bool(env_url),
        env_has_key=bool(env_key),
    )


def relay_settings(home: Profile, extra=None) -> tuple[str, str]:
    """Return ``(relay_url, install_key)`` with invalid URLs filtered out."""
    resolved = resolve_relay_settings(home, extra=extra)
    return resolved.relay_url, resolved.install_key


def _operator_value(value) -> str:
    """An operator-set value as text, bytes unchanged; "" when unset (as ``value or ...`` reads it)."""
    if not value:
        return ""
    return value if isinstance(value, str) else str(value)


def configured_extra(home: Profile) -> dict[str, str]:
    """The relay fields the operator set in ``platforms.push`` of the profile's config.yaml (top level or
    under ``extra:``, the explicit ``extra:`` value winning, as the gateway reads a platform's settings).
    A value equal to the environment's is the environment's, so it is left out here."""
    extra = home.push_config()
    result: dict[str, str] = {}
    for field, env_name in (("relay_url", RELAY_URL_ENV), ("install_key", INSTALL_KEY_ENV)):
        value = _operator_value(extra.get(field))
        if not value:
            continue
        env_value = home.secret(env_name)
        seeded = env_value.rstrip("/") if field == "relay_url" else env_value
        if env_value and value == seeded:
            continue
        result[field] = value
    return result


def _source(config: dict, env_url: str, env_key: str, stored_url: str = "", stored_key: str = "") -> str | None:
    if config:
        return "config"
    if env_url or env_key:
        return "environment"
    if stored_url or stored_key:
        return "plugin"
    return None


def pairing_status(home: Profile) -> dict:
    """Public pairing status for GET /pair and DELETE /pair (never includes secrets)."""
    config = configured_extra(home)
    resolved = resolve_relay_settings(home, extra=config)
    ready = bool(resolved.relay_url and resolved.install_key)
    source = "config" if config else resolved.source
    return {
        "paired": ready,
        "install_id": install_id_for_key(resolved.install_key) if resolved.install_key else None,
        "relay_url": public_relay_url(resolved.relay_url) or None,
        "source": source,
        "notifications_ready": ready,
    }


def _keys_match(supplied: str, current: str) -> bool:
    """Constant-time comparison; *supplied* is a valid ASCII key, *current* may be any operator text."""
    return hmac.compare_digest(supplied.encode("utf-8"), current.encode("utf-8"))


def pair_install(
    relay_url: str,
    install_key: str | None = None,
    *,
    home: Profile,
    load_preview_key=None,
) -> dict:
    """Pair this profile with the push relay, minting or adopting an install key as needed.

    Values the operator set (``platforms.push`` in config.yaml, environment, scoped secrets) win:
    they are returned as they are, never written to pairing.json, and a different supplied key is a
    conflict."""
    if not isinstance(relay_url, str):
        raise PairingInvalidError(RELAY_URL_RULE, field="relay_url")
    requested_url = relay_url.rstrip("/")
    problem = relay_url_problem(requested_url)
    if problem:
        raise PairingInvalidError(problem, field="relay_url")

    provided_key: str | None = None
    if install_key is not None:
        # The key's shape first: only a valid ASCII key is ever compared.
        if not install_key_valid(install_key):
            raise PairingInvalidError(INSTALL_KEY_RULE, field="install_key")
        provided_key = install_key

    target_home = home
    config = configured_extra(target_home)
    config_url = config.get("relay_url", "")
    config_key = config.get("install_key", "")
    env_url = "" if config_url else target_home.secret(RELAY_URL_ENV)
    env_key = "" if config_key else target_home.secret(INSTALL_KEY_ENV)
    operator_url = (config_url or env_url).rstrip("/")
    operator_key = config_key or env_key
    source = _source(config, env_url, env_key) or "plugin"

    def _ensure_preview_key() -> bytes:
        if load_preview_key is None:
            raise PairingStorageError("Preview key loader unavailable.")
        try:
            return load_preview_key(target_home.path, create=True)
        except Exception:
            logger.warning("Preview key unavailable during pairing")
            raise PairingStorageError(
                "Notification preview key could not be created or read; check cryptography and key file permissions."
            ) from None

    def _shown_url(url: str) -> str:
        return public_relay_url(url) if relay_url_allowed(url) else ""

    if operator_url and operator_key:
        if provided_key is not None and not _keys_match(provided_key, operator_key):
            raise PairingConflictError("This install is already paired with another install key.")
        preview_bytes = _ensure_preview_key()
        final_url = _shown_url(operator_url)
        return {
            "install_key": operator_key,
            "install_id": install_id_for_key(operator_key),
            "preview_key": base64.b64encode(preview_bytes).decode("ascii"),
            "relay_url": final_url,
            "source": source,
            "notifications_ready": bool(final_url and operator_key),
        }

    path = pairing_path(target_home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _exclusive_lock(str(path) + ".lock"):
        stored = read_stored_pairing(target_home, strict=True)
        current_key = operator_key or stored.get("install_key") or ""
        if provided_key is not None:
            if current_key:
                if not _keys_match(provided_key, current_key):
                    raise PairingConflictError("This install is already paired with another install key.")
                final_key = current_key
            else:
                final_key = provided_key
        else:
            final_key = current_key or secrets.token_urlsafe(32)

        preview_bytes = _ensure_preview_key()

        to_write: dict[str, str] = {}
        if not operator_url:
            to_write["relay_url"] = requested_url
        if not operator_key:
            to_write["install_key"] = final_key
        if to_write:
            try:
                _write_json_atomic(path, to_write)
            except OSError:
                logger.warning("Could not write push pairing file")
                raise PairingStorageError("Could not save pairing state.") from None

    final_url = _shown_url(operator_url) if operator_url else public_relay_url(requested_url)
    return {
        "install_key": final_key,
        "install_id": install_id_for_key(final_key),
        "preview_key": base64.b64encode(preview_bytes).decode("ascii"),
        "relay_url": final_url,
        "source": source,
        "notifications_ready": bool(final_url and final_key),
    }


def unpair_install(home: Profile) -> dict:
    """Remove only the plugin's stored pairing.json; never touch env values or the preview key."""
    target_home = home
    path = pairing_path(target_home)
    if path.parent.is_dir():
        with _exclusive_lock(str(path) + ".lock"):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                logger.warning("Could not remove push pairing file")
                raise PairingStorageError("Could not remove stored pairing.") from None
    return pairing_status(target_home)
