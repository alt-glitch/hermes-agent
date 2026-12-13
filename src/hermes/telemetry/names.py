"""The only free-form names a package may carry, and the rule that keeps a user's own names home.

A provider id passes only when Hermes ships it (the provider table and its alias spellings); a
user-named endpoint, a local server and anything unknown read `custom`. A model id passes only for
a shipped remote provider; a custom endpoint's or local server's model, a path, a URL, a
`host:port`, a weight file or an AWS ARN reads `custom`, and so does every Azure deployment name
(its owner chose it). `main` keeps an Azure id that is in its public catalogs; this build sends
less, never more (`main`'s `shared_metrics_catalog.py`, fixes ccd1a274e8 and ac372200b1).
"""

import re
from functools import cache
from typing import Final
from urllib.parse import urlparse

from hermes.core.endpoint import ALIASES
from hermes.model import providers
from hermes.telemetry.contract import (
    AUX_TASKS,
    GATEWAY_PLATFORMS,
    MODEL_ID_MAX,
    PROVIDER_ID_MAX,
    UNKNOWN,
    Surface,
    identifier,
)

CUSTOM: Final = "custom"
_LOOPBACK: Final = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_LOCATION: Final = re.compile(
    r"arn:|.*:/|.*\.(?:gguf|bin|safetensors)$|(?:localhost|\d{1,3}(?:\.\d{1,3}){3})(?:[:/]|$)|[^/:]+:\d{2,5}(?:/|$)")

_SURFACES: Final = {
    "cli": Surface.CLI, "tui": Surface.TUI, "desktop": Surface.DESKTOP, "acp": Surface.ACP,
    "api_server": Surface.API, "api": Surface.API, "cron": Surface.SCHEDULED_TASK,
    "scheduler": Surface.SCHEDULED_TASK, "batch": Surface.BATCH, "python": Surface.PYTHON,
}


@cache
def _shipped() -> frozenset[str]:
    return frozenset({p.id for p in providers() if p.id} | set(ALIASES.entries) | {"openrouter", CUSTOM})


@cache
def _custom_spellings() -> frozenset[str]:
    """Names Hermes routes through the generic custom provider (`ollama`, `vllm`, ...)."""
    return frozenset(name for name, canonical in ALIASES.entries.items() if canonical == CUSTOM)


@cache
def _user_named() -> frozenset[str]:
    """Providers whose model ids the user names: custom endpoints and loopback servers, any spelling."""
    loopback = {p.id for p in providers() if p.id and urlparse(p.base_url).hostname in _LOOPBACK}
    return frozenset({name for name, canonical in ALIASES.entries.items() if canonical in loopback} | loopback
                     | {CUSTOM})


def provider(raw: str) -> str:
    name = identifier(raw, PROVIDER_ID_MAX)
    if name == UNKNOWN:
        return name
    if name.startswith(CUSTOM) or name in _custom_spellings():
        return CUSTOM
    return name if name in _shipped() else CUSTOM


def model(raw: str, provider_name: str) -> str:
    """*provider_name* is already `provider(...)`."""
    if provider_name in _user_named():
        return CUSTOM
    name = identifier(raw, MODEL_ID_MAX)
    if name == UNKNOWN:
        return name
    if provider_name == UNKNOWN or _LOCATION.match(name) or provider_name.startswith("azure"):
        return CUSTOM
    return name


def aux_task(raw: str) -> str:
    name = raw.strip().lower()
    if not name:
        return "none"
    return name if name in AUX_TASKS else "other"


def surface(platform: str, *, chat: bool = False) -> Surface:
    """*chat*: the conversation belongs to a messaging chat (a plugin platform's included)."""
    name = platform.strip().lower()
    if name in _SURFACES:
        return _SURFACES[name]
    if name in GATEWAY_PLATFORMS or chat:
        return Surface.GATEWAY
    return Surface.OTHER if name else Surface.UNKNOWN


def gateway_platform(platform: str) -> str:
    name = platform.strip().lower()
    return name if name in GATEWAY_PLATFORMS else "plugin"


__all__ = ["CUSTOM", "aux_task", "gateway_platform", "model", "provider", "surface"]
