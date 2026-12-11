"""What Hermes knows about a model without asking anyone: its context window (`models.toml`).

`context_window` answers from the configured value, then what the provider enforces, then the table,
then 256K. No network: a live probe of an endpoint's catalog (`context_probe`) runs after the first
reply, and what it learned comes back in through `cache`.
"""
from __future__ import annotations

import functools
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from types import MappingProxyType

DEFAULT_CONTEXT = 256_000
_DATE = re.compile(r"(?:[-@](?:20\d{6}|20\d{2}-\d{2}-\d{2})|-(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01]))$")
_VERSION = re.compile(r"(?<=\d)[-_](?=\d)")


@dataclass(frozen=True, slots=True)
class _Tables:
    context: Mapping[str, int]
    by_provider: Mapping[str, Mapping[str, int]]


@functools.cache
def _tables() -> _Tables:
    data = tomllib.loads(resources.files("hermes.model").joinpath("models.toml").read_text(encoding="utf-8"))
    context = MappingProxyType({_key(k): int(v) for k, v in data["context"].items()})
    by_provider = MappingProxyType({provider: MappingProxyType({_key(k): int(v) for k, v in table.items()})
                                    for provider, table in data.get("provider_context", {}).items()})
    return _Tables(context, by_provider)


def _key(name: str) -> str:
    return _VERSION.sub(".", name.strip().lower())


def _forms(model: str) -> list[str]:
    """The id as the table may know it: vendor dropped, date stamp dropped, then the routing variant
    (`:nitro`, an Ollama tag) dropped; version separators spelled with dots."""
    name = model.strip().lower()
    vendor_free = name.rsplit("/", 1)[-1]
    undated = _DATE.sub("", vendor_free)
    forms = [name, vendor_free, undated]
    if ":" in undated:
        forms.append(_DATE.sub("", undated.split(":", 1)[0]))
    out: list[str] = []
    for form in forms:
        normalized = _VERSION.sub(".", _DATE.sub("", form))
        if normalized and normalized not in out:
            out.append(normalized)
    return out


def _matches(key: str, name: str) -> bool:
    """*key* occurs in *name* starting a name part and ending one: `qwen` covers `qwen3.5-plus`, `gpt-5`
    covers `gpt-5.9`, `glm-5` never covers `glm-52`, a vendor key only its vendor's ids."""
    if "/" in key and "/" not in name:
        return False
    start = name.find(key)
    while start >= 0:
        end = start + len(key)
        before_ok = start == 0 or not name[start - 1].isalnum()
        after = name[end] if end < len(name) else ""
        if key.endswith("-"):
            after_ok = after.isalpha()
        else:
            after_ok = not after or not after.isalnum() or (key[-1].isalpha() != after.isalpha())
        if before_ok and after_ok:
            return True
        start = name.find(key, start + 1)
    return False


def _lookup(table: Mapping[str, int], model: str) -> int | None:
    for name in _forms(model):
        best = max((key for key in table if _matches(key, name)), key=len, default=None)
        if best is not None:
            return table[best]
    return None


def context_window(model: str, provider: str = "", configured: int | None = None, *, base_url: str = "",
                   cache: Mapping[str, int] | None = None) -> int:
    """Tokens the model can see at once (input and output together). *cache*: windows an endpoint stated
    (`context_probe.cached_windows(home)`), keyed `<model>@<base_url>`; they outrank the tables."""
    if isinstance(configured, int) and not isinstance(configured, bool) and configured > 0:
        return configured
    if cache and base_url and (probed := cache.get(f"{model}@{base_url.rstrip('/')}")):
        return probed
    tables = _tables()
    scoped = tables.by_provider.get(provider.strip().lower())
    if scoped is not None and (found := _lookup(scoped, model)) is not None:
        return found
    found = _lookup(tables.context, model)
    return found if found is not None else DEFAULT_CONTEXT
