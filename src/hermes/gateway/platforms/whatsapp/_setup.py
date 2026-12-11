"""The WhatsApp settings a profile has, read once, each with `main`'s precedence between the platform's
block and the profile's environment (they differ from key to key, and users' files depend on it)."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.platform import Search, which
from hermes.core.scalars import parse_bool
from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms.whatsapp._bridge import Layout, port_free
from hermes.gateway.platforms.whatsapp._inbound import Gate, Where
from hermes.gateway.types import Settle

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.whatsapp")

DEFAULT_PREFIX = "☤ *Hermes Agent*\n────────────\n"
DEFAULT_PORT = 3000
_TRUE = frozenset({"true", "1", "yes", "on"})
_WEB_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_CHILD_ENV = re.compile(r"PATH|HOME|USER|LOGNAME|SHELL|LANG|LANGUAGE|LC_\w+|TZ|TMPDIR|TEMP|TMP|SYSTEMROOT|WINDIR|"
                        r"COMSPEC|PATHEXT|APPDATA|LOCALAPPDATA|USERPROFILE|PROGRAMDATA|XDG_\w+|NODE_OPTIONS|"
                        r"NODE_EXTRA_CA_CERTS|NODE_PATH|NPM_CONFIG_\w+|SSL_CERT_FILE|SSL_CERT_DIR|"
                        r"(?:HTTPS?|NO|ALL)_PROXY|(?:https?|no|all)_proxy")
# What the bridge reads once at start besides what is resolved below (`main`'s passthrough list).
_PASSTHROUGH = ("WHATSAPP_DEBUG", "WHATSAPP_FORWARD_OWNER_MESSAGES", "WHATSAPP_MAX_MESSAGE_LENGTH",
                "WHATSAPP_CHUNK_DELAY_MS", "WHATSAPP_SEND_TIMEOUT_MS", "WHATSAPP_REQUIRE_MENTION",
                "WHATSAPP_MENTION_PATTERNS", "WHATSAPP_FREE_RESPONSE_CHATS", "WHATSAPP_ALLOW_FROM",
                "WHATSAPP_GROUP_ALLOW_FROM")


@dataclass(frozen=True, slots=True)
class Setup:
    layout: Layout
    gate: Gate
    where: Where
    prefix: str
    receipts: bool
    settle: Settle | None


def ids(raw: object) -> frozenset[str]:
    """A list as users write it: a YAML list, a JSON list in a string, or CSV."""
    if raw is None:
        return frozenset()
    if isinstance(raw, str) and raw.lstrip().startswith("["):
        with contextlib.suppress(ValueError):
            raw = json.loads(raw)
    parts = raw if isinstance(raw, list | tuple) else str(raw).split(",")
    return frozenset(text for part in parts if (text := str(part).strip()))


def _flag(value: object) -> bool:
    return value if isinstance(value, bool) else str(value or "").strip().lower() in _TRUE


def _env_first(settings: PlatformSettings, key: str, env: str, default: str) -> str:
    """The environment wins, then the block (a blank value is unset), then *default*."""
    found = settings.env(env)
    if found is not None and found.strip():
        return found
    value = settings.extra.get(key)
    return default if value is None or (isinstance(value, str) and not value.strip()) else str(value)


def _listed(settings: PlatformSettings, keys: tuple[str, ...], envs: tuple[str, ...]) -> frozenset[str]:
    """An allowlist: a block key, when present even empty, wins over the environment."""
    for key in keys:
        if key in settings.extra:
            return ids(settings.extra.get(key))
    for env in envs:
        if raw := settings.env(env):
            return ids(raw)
    return frozenset()


def _patterns(settings: PlatformSettings) -> tuple[re.Pattern[str], ...]:
    raw: Any = settings.extra.get("mention_patterns")
    if raw is None and (text := (settings.env("WHATSAPP_MENTION_PATTERNS") or "").strip()):
        try:
            raw = json.loads(text)
        except ValueError:
            raw = [line.strip() for line in text.splitlines() if line.strip()] or [
                part.strip() for part in text.split(",") if part.strip()]
    raw = [raw] if isinstance(raw, str) else raw
    compiled: list[re.Pattern[str]] = []
    for pattern in raw if isinstance(raw, list) else ():
        if isinstance(pattern, str) and pattern.strip():
            try:
                compiled.append(re.compile(pattern, re.IGNORECASE))
            except re.error as error:
                log.warning("Invalid WhatsApp mention pattern %r: %s", pattern, error)
    return tuple(compiled)


def web_version(value: object) -> str:
    """`whatsapp.web_version`, three dot-separated numbers within uint32, or "" (automatic)."""
    if value is None:
        return ""
    if isinstance(value, list | tuple):
        whole = all(isinstance(part, int) and not isinstance(part, bool) for part in value)
        text = ".".join(str(part) for part in value) if whole else repr(value)
    else:
        text = str(value).strip()
    if text and (not _WEB_VERSION.fullmatch(text) or any(int(part) > 2**32 - 1 for part in text.split("."))):
        raise Fatal(f"whatsapp.web_version must be three dot-separated numbers such as 2.3000.1023456789; got "
                    f"{text!r}. Fix it in config.yaml, or remove it to use automatic version resolution.")
    return text


def _session(settings: PlatformSettings, home: Home) -> Path:
    given = settings.extra.get("session_path")
    if given:
        return Path(os.path.abspath(os.path.expanduser(str(given))))
    legacy = home / "whatsapp" / "session"
    with_content = legacy.is_dir() and any(legacy.iterdir())
    return Path(os.path.abspath(legacy if with_content else home / "platforms" / "whatsapp" / "session"))


def _port(settings: PlatformSettings, home: Home) -> int:
    """`bridge_port`, else the profile's recorded port, else 3000 for the default profile; a named
    profile (served by the same gateway) is given the first free port in 3001..3999 no sibling has
    recorded, and keeps it in its record, as `main` allocated secondaries."""
    raw: Any = settings.extra.get("bridge_port")
    record = home / "platforms" / "whatsapp" / "bridge_port"
    try:
        if raw is None and record.exists():
            raw = record.read_text(encoding="utf-8-sig").strip()
        if raw is None and not home.profile.is_default:
            return _allocate(home, record)
        port = int(raw) if raw is not None else DEFAULT_PORT
    except (OSError, ValueError):
        log.warning("WhatsApp bridge port %r is not a port number; using %d", raw, DEFAULT_PORT)
        return DEFAULT_PORT
    return port if 1 <= port <= 65535 else DEFAULT_PORT


def _allocate(home: Home, record: Path) -> int:
    claimed: set[int] = set()
    for other in home.path.parent.glob("*/platforms/whatsapp/bridge_port"):
        if other != record:
            with contextlib.suppress(OSError, ValueError):
                claimed.add(int(other.read_text(encoding="utf-8-sig").strip()))
    for port in range(DEFAULT_PORT + 1, 4000):
        if port not in claimed and port_free(port):
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(str(port), encoding="utf-8")
            return port
    raise Fatal(f"No free WhatsApp bridge port in {DEFAULT_PORT + 1}..3999; set platforms.whatsapp.extra.bridge_port")


def _script(settings: PlatformSettings, home: Home) -> tuple[Path, Path | None]:
    """The bridge to run, and the install dir to mirror it from when the install is read-only."""
    if given := settings.extra.get("bridge_script"):
        return Path(os.path.expanduser(str(given))), None
    installed = Path(__file__).resolve().parents[5] / "scripts" / "whatsapp-bridge"
    if os.access(installed, os.W_OK) or not installed.is_dir():
        return installed / "bridge.js", None
    return home / "scripts" / "whatsapp-bridge" / "bridge.js", installed


def _prefix(settings: PlatformSettings, mode: str) -> str | None:
    """What the bridge puts before each reply: only in self-chat mode, the environment's non-empty
    value first, then the block's (`\\n` written as two characters means a line break)."""
    if mode != "self-chat":
        return None
    env = settings.env("WHATSAPP_REPLY_PREFIX")
    if env:
        return env
    configured = settings.extra.get("reply_prefix")
    return None if configured is None else str(configured)


def _bridge_env(settings: PlatformSettings, home: Home, mode: str, gate: Gate, receipts: bool,
                prefix: str | None, pin: str) -> dict[str, str]:
    """The bridge's environment: the basics a Node process needs, never the profile's credentials (it runs
    third-party code that parses messages from strangers), and the WhatsApp settings it reads at start."""
    env = {name: value for name, value in settings.secrets.items() if _CHILD_ENV.fullmatch(name)}
    env |= {name: value for name in _PASSTHROUGH if (value := settings.env(name))}
    env |= {"WHATSAPP_MODE": mode, "WHATSAPP_SEND_READ_RECEIPTS": "true" if receipts else "false",
            "WHATSAPP_DM_POLICY": gate.dm_policy, "WHATSAPP_GROUP_POLICY": gate.group_policy,
            "HERMES_IMAGE_CACHE_DIR": str(home / "cache" / "images"),
            "HERMES_AUDIO_CACHE_DIR": str(home / "cache" / "audio"),
            "HERMES_DOCUMENT_CACHE_DIR": str(home / "cache" / "documents")}
    for name, value in (("WHATSAPP_REPLY_PREFIX", prefix), ("WHATSAPP_WEB_VERSION", pin or None),
                        ("WHATSAPP_ALLOWED_USERS", ",".join(sorted(gate.allow)) or None),
                        ("WHATSAPP_GROUP_ALLOWED_USERS", ",".join(sorted(gate.group_allow)) or None)):
        if value is not None:
            env[name] = value
    return env


def _settle(settings: PlatformSettings) -> Settle | None:
    """`main`'s text batching: a quiet period (0.3 s, at most 2), longer (1 s, at most 4) after a part
    of 6000 characters or more; 0 sends each message at once."""
    def seconds(key: str, default: float, low: float, high: float) -> float:
        try:
            value = float(settings.extra.get(key, default))
        except (TypeError, ValueError):
            value = default
        return min(max(value, low), high) if value == value else default

    quiet = seconds("text_batch_delay_seconds", 0.3, 0.0, 2.0)
    split = seconds("text_batch_split_delay_seconds", 1.0, quiet, 4.0)
    if quiet <= 0:
        return None
    return Settle(fast=quiet, fast_len=1 << 30, short=quiet, short_len=1 << 30, long=quiet, split=split,
                  split_len=6000)


def setup(settings: PlatformSettings, home: Home) -> Setup:
    enabled = settings.env("WHATSAPP_ENABLED")
    if enabled is not None and not parse_bool(enabled, default=True):
        raise Fatal("WhatsApp is turned off by WHATSAPP_ENABLED")
    mode = settings.env("WHATSAPP_MODE") or "self-chat"
    require = settings.extra.get("require_mention")
    gate = Gate(
        dm_policy=_env_first(settings, "dm_policy", "WHATSAPP_DM_POLICY", "pairing").strip().lower(),
        group_policy=_env_first(settings, "group_policy", "WHATSAPP_GROUP_POLICY", "pairing").strip().lower(),
        allow=_listed(settings, ("allow_from", "allowFrom"), ("WHATSAPP_ALLOWED_USERS",)),
        group_allow=_listed(settings, ("group_allow_from", "groupAllowFrom"),
                            ("WHATSAPP_GROUP_ALLOW_FROM", "WHATSAPP_GROUP_ALLOWED_USERS")),
        open_dms=any((settings.env(name) or "").strip().lower() in ("true", "1", "yes")
                     for name in ("GATEWAY_ALLOW_ALL_USERS", "WHATSAPP_ALLOW_ALL_USERS")),
        require_mention=_flag(require if require is not None else settings.env("WHATSAPP_REQUIRE_MENTION", "false")),
        free_chats=ids(_env_first(settings, "free_response_chats", "WHATSAPP_FREE_RESPONSE_CHATS", "") or None),
        patterns=_patterns(settings))
    receipts = _flag(settings.extra.get("send_read_receipts", False))
    prefix = _prefix(settings, mode)
    pin = web_version(settings.extra.get("web_version"))
    script, mirror = _script(settings, home)
    search = Search.for_child(dict(settings.secrets))
    layout = Layout(script=script, session=_session(settings, home), port=_port(settings, home), mode=mode,
                    node=which("node", search), npm=which("npm", search), mirror_from=mirror,
                    env=_bridge_env(settings, home, mode, gate, receipts, prefix, pin))
    caches = tuple(home / "cache" / name for name in ("images", "audio", "videos", "documents"))
    shown = (DEFAULT_PREFIX if prefix is None else prefix.replace("\\n", "\n")) if mode == "self-chat" else ""
    return Setup(layout, gate, Where(layout.session, caches), shown, receipts, _settle(settings))
