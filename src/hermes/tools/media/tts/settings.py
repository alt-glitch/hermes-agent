"""What the `tts` and `stt` config sections and the profile's environment say, read once per call.

Every reader of a voice endpoint goes through here: synthesis, the availability check and
transcription resolve the OpenAI audio endpoint with one function (SPK-1), so they cannot disagree
about which (base URL, key) a profile uses. Stdlib only and no I/O: availability calls it on every
surface build.
"""
from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hermes.core.scalars import parse_bool

if TYPE_CHECKING:
    from hermes.tools.registry.types import Provisioner

BUILTINS = frozenset({"edge", "elevenlabs", "openai", "minimax", "xai", "mistral", "gemini", "neutts", "kittentts",
                      "piper", "deepinfra"})
NOUS = "nous"
OPUS_PLATFORMS = frozenset({"telegram", "matrix", "whatsapp", "signal"})
# Surfaces that bind no messaging platform for the turn (main leaves HERMES_SESSION_PLATFORM unset there):
# their delivery profile is "default".
LOCAL_SURFACES = frozenset({"", "cli", "tui", "desktop", "local", "acp", "cron", "codex", "tool", "kanban"})
NATIVE_OPUS = frozenset({"openai", "elevenlabs", "mistral", "gemini"})     # write Opus when asked for .ogg
FFMPEG_OPUS = frozenset({"edge", "neutts", "minimax", "xai", "kittentts", "piper"})
LOCAL_ENGINES = frozenset({"neutts", "kittentts", "piper"})
# Extras a provider's engine lives in; edge-tts is installed on first use, the local engines are not.
EXTRAS = {"edge": "edge-tts", "neutts": "neutts", "kittentts": "kittentts", "piper": "piper"}
# Providers main lists only when their SDK extra is installed or installable: provider -> (extra, key).
# Synthesis here speaks ElevenLabs and Mistral over HTTP, but which tools the model is offered stays main's.
INSTALL_ON_USE = {"edge": ("edge-tts", ""), "elevenlabs": ("tts-premium", "ELEVENLABS_API_KEY"),
                  "mistral": ("mistral", "MISTRAL_API_KEY")}

FALLBACK_MAX_CHARS = 4000
COMMAND_MAX_CHARS = 5000
MAX_CHARS = {"edge": 5000, "openai": 4096, "xai": 15000, "minimax": 10000, "mistral": 4000, "gemini": 32000,
             "elevenlabs": 10000, "neutts": 2000, "kittentts": 2000, "piper": 5000}
ELEVENLABS_MAX_CHARS = {"eleven_v3": 5000, "eleven_ttv_v3": 5000, "eleven_multilingual_v2": 10000,
                        "eleven_multilingual_v1": 10000, "eleven_english_sts_v2": 10000,
                        "eleven_english_sts_v1": 10000, "eleven_flash_v2": 30000, "eleven_flash_v2_5": 40000}
ELEVENLABS_MODEL = "eleven_multilingual_v2"

OPENAI_BASE = "https://api.openai.com/v1"
XAI_BASE = "https://api.x.ai/v1"
DEEPINFRA_BASE = "https://api.deepinfra.com/v1/openai"
OPENAI_KEYS = ("VOICE_TOOLS_OPENAI_KEY", "OPENAI_API_KEY")


def section(tree: Any, name: str) -> dict[str, Any]:
    """`tree[name]` as a dict; null or malformed reads as empty."""
    value = tree.get(name) if isinstance(tree, Mapping) else None
    return value if isinstance(value, dict) else {}


def env(environ: Mapping[str, str], name: str) -> str:
    return (environ.get(name) or "").strip()


def positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def is_command_config(entry: Any) -> bool:
    """A `type: command` provider (the type may be omitted) with a non-empty command."""
    if not isinstance(entry, Mapping):
        return False
    kind = str(entry.get("type") or "").strip().lower()
    command = entry.get("command")
    return kind in ("", "command") and isinstance(command, str) and bool(command.strip())


def named_provider(tree: Mapping[str, Any], name: str, reserved: frozenset[str]) -> dict[str, Any]:
    """`<section>.providers.<name>`, else `<section>.<name>` for a name that is not built in (a user's
    `openai:` block still means OpenAI)."""
    entry = section(tree, "providers").get(name)
    if isinstance(entry, dict):
        return entry
    return section(tree, name) if name.lower() not in reserved else {}


def command_provider(tree: Mapping[str, Any], name: str, reserved: frozenset[str]) -> dict[str, Any] | None:
    """The command provider *name* declares, or None (built-in names always win)."""
    key = (name or "").strip().lower()
    if not key or key in reserved:
        return None
    entry = named_provider(tree, key, reserved)
    return entry if is_command_config(entry) else None


def provider(tts: Mapping[str, Any]) -> str:
    """`tts.provider`, default edge; the managed `nous` choice is the OpenAI backend."""
    name = str(tts.get("provider") or "edge").strip().lower()
    return "openai" if name == NOUS else name


def elevenlabs_voices(tts: Mapping[str, Any]) -> bool:
    """Whether the model may pick voices per call: built-in ElevenLabs is the configured provider."""
    return provider(tts) == "elevenlabs"


def max_chars(name: str, tts: Mapping[str, Any]) -> int:
    """Per-request character cap: `tts.<provider>.max_text_length`, the ElevenLabs model table, the
    provider table, a command provider's own cap; never disabled by a broken override."""
    key = name.strip().lower()
    own = section(tts, key)
    if override := positive_int(own.get("max_text_length")):
        return override
    if key == "elevenlabs" and (mapped := ELEVENLABS_MAX_CHARS.get(str(own.get("model_id") or ELEVENLABS_MODEL))):
        return mapped
    if key in MAX_CHARS:
        return MAX_CHARS[key]
    if key not in BUILTINS and is_command_config(entry := named_provider(tts, key, BUILTINS)):
        return positive_int(entry.get("max_text_length")) or COMMAND_MAX_CHARS
    return FALLBACK_MAX_CHARS


def selection(user: Mapping[str, Any], capability: str) -> str | None:
    """The provider the user wrote for *capability* in config.yaml (not a default): `nous` for the
    managed row (`use_gateway: true`), a vendor name, or None when never configured."""
    raw = section(user, capability)
    if parse_bool(raw.get("use_gateway"), False):
        return NOUS
    for key in ("provider", "backend", "cloud_provider"):
        if text := str(raw.get(key) or "").strip().lower():
            return text
    return None


@dataclass(frozen=True, slots=True)
class AudioEndpoint:
    """Where OpenAI-shaped audio requests go. `managed`: the Nous gateway, which serves a fixed model set."""

    base_url: str
    api_key: str = field(repr=False)
    managed: bool = False


class EndpointUnavailable(ValueError):
    """No credential reaches the OpenAI audio endpoint; the message says which and how to fix it."""


def _is_private_url(url: str) -> bool:
    """Loopback, RFC 1918 or LAN-only hosts: a local OpenAI-compatible server needs no key."""
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost" or host.endswith((".local", ".lan", ".internal")):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


def managed_gateway(environ: Mapping[str, str], vendor: str) -> AudioEndpoint | None:
    """The Nous tool gateway for *vendor*, when this profile holds a gateway token."""
    token = env(environ, "TOOL_GATEWAY_USER_TOKEN")
    if not token:
        return None
    origin = env(environ, f"{vendor.upper().replace('-', '_')}_GATEWAY_URL").rstrip("/")
    if not origin:
        scheme = env(environ, "TOOL_GATEWAY_SCHEME").lower() or "https"
        domain = env(environ, "TOOL_GATEWAY_DOMAIN").strip("/") or "nousresearch.com"
        origin = f"{scheme}://{vendor}-gateway.{domain}" if scheme in ("http", "https") else ""
    return AudioEndpoint(origin + "/v1", token, managed=True) if origin else None


def openai_audio(capability: str, own: Mapping[str, Any], chosen: str | None, environ: Mapping[str, str],
                 default_base: str = OPENAI_BASE) -> AudioEndpoint:
    """The one OpenAI audio endpoint resolver for TTS, STT and availability (SPK-1).

    `nous` chosen: the managed gateway only. Otherwise direct credentials: `<capability>.openai.api_key`,
    VOICE_TOOLS_OPENAI_KEY / OPENAI_API_KEY, then no key for a private `base_url`; the gateway only when
    the user never chose a provider. A blank base_url is the default. Raises `EndpointUnavailable`."""
    if chosen == NOUS:
        if gateway := managed_gateway(environ, "openai-audio"):
            return gateway
        raise EndpointUnavailable(_selection_error(capability, NOUS, "the Nous Tool Gateway is not available "
                                                                     "(not entitled or unreachable)"))
    base = str(own.get("base_url") or "").strip().rstrip("/") or default_base
    if key := str(own.get("api_key") or "").strip():
        return AudioEndpoint(base, key)
    if key := next((value for name in OPENAI_KEYS if (value := env(environ, name))), ""):
        return AudioEndpoint(base, key)
    if own.get("base_url") and _is_private_url(base):
        return AudioEndpoint(base, "not-needed")   # a local OpenAI-compatible server takes no key
    missing = f"neither {capability}.openai.api_key in config nor VOICE_TOOLS_OPENAI_KEY/OPENAI_API_KEY is set"
    if chosen is not None:
        raise EndpointUnavailable(_selection_error(capability, chosen, missing))
    if gateway := managed_gateway(environ, "openai-audio"):
        return gateway
    raise EndpointUnavailable(missing[0].upper() + missing[1:])


def _selection_error(capability: str, chosen: str, failure: str) -> str:
    return (f"{capability} is configured to use {chosen} (set via hermes tools), but {failure}. "
            "Run 'hermes tools' to change it.")


def xai_base(environ: Mapping[str, str]) -> str:
    """HERMES_XAI_BASE_URL / XAI_BASE_URL when it is HTTPS on x.ai (the bearer never leaves xAI), else the
    default."""
    candidate = (env(environ, "HERMES_XAI_BASE_URL") or env(environ, "XAI_BASE_URL")).rstrip("/")
    if not candidate or "\\" in candidate:
        return XAI_BASE
    try:
        parts = urlsplit(candidate)
        host, _port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return XAI_BASE
    on_origin = parts.scheme == "https" and "@" not in parts.netloc and (host == "x.ai" or host.endswith(".x.ai"))
    return candidate if on_origin else XAI_BASE


def deepinfra_base(own: Mapping[str, Any], environ: Mapping[str, str]) -> str:
    return str(own.get("base_url") or env(environ, "DEEPINFRA_BASE_URL") or DEEPINFRA_BASE).strip().rstrip("/")


MINIMAX_ENDPOINTS = {"global": "https://api.minimax.io/v1/t2a_v2", "cn": "https://api.minimaxi.com/v1/t2a_v2"}
_MINIMAX_HOSTS = {"global": frozenset({"api.minimax.io", "api.minimax.chat"}), "cn": frozenset({"api.minimaxi.com"})}


@dataclass(frozen=True, slots=True)
class MiniMax:
    region: str
    endpoint: str
    api_key: str = field(repr=False)


def minimax(own: Mapping[str, Any], environ: Mapping[str, str]) -> MiniMax:
    """Region, endpoint and key chosen together: `tts.minimax.region` wins, else global unless the CN
    key is the only one. Raises ValueError when they do not fit."""
    keys = {"global": env(environ, "MINIMAX_API_KEY"), "cn": env(environ, "MINIMAX_CN_API_KEY")}
    region = str(own.get("region") or "").strip().lower()
    if region and region not in MINIMAX_ENDPOINTS:
        raise ValueError("tts.minimax.region must be 'global' or 'cn'")
    region = region or ("cn" if keys["cn"] and not keys["global"] else "global")
    if not keys[region]:
        name = "MINIMAX_API_KEY" if region == "global" else "MINIMAX_CN_API_KEY"
        raise ValueError(f"{name} not set for MiniMax TTS region {region!r}")
    endpoint = str(own.get("base_url") or MINIMAX_ENDPOINTS[region]).strip()
    other = "cn" if region == "global" else "global"
    if (urlsplit(endpoint).hostname or "").lower() in _MINIMAX_HOSTS[other]:
        raise ValueError(f"tts.minimax.base_url points to the {other!r} MiniMax endpoint but region is {region!r}")
    return MiniMax(region, endpoint, keys[region])


def ready(tts: Mapping[str, Any], user: Mapping[str, Any], environ: Mapping[str, str], packages: Provisioner,
          may_install: bool) -> bool:
    """Whether the configured TTS provider can speak now, or after the first-use install synthesis
    performs. Passive: config, environment and installed-package facts only."""
    name = provider(tts)
    if command_provider(tts, name, BUILTINS) is not None:
        return True
    if name in INSTALL_ON_USE:   # the SDK may be missing if synthesis can install it and the key is here
        extra, key = INSTALL_ON_USE[name]
        if key and not env(environ, key):
            return False
        return packages.available(extra) or (name == "edge" and packages.available("neutts")) or (
            may_install and packages.supported(extra))
    if name in LOCAL_ENGINES:
        return packages.available(EXTRAS[name])
    if name == "openai":
        try:
            openai_audio("tts", section(tts, "openai"), selection(user, "tts"), environ)
        except EndpointUnavailable:
            return False
        return True
    if name == "minimax":
        try:
            minimax(section(tts, "minimax"), environ)
        except ValueError:
            return False
        return True
    keys = {"xai": ("XAI_API_KEY",), "deepinfra": ("DEEPINFRA_API_KEY",),
            "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}
    return any(env(environ, key) for key in keys.get(name, ()))
