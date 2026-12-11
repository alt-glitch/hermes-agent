"""Whether a model takes images as input: the user's word in config first, then the catalog (`vision.toml`).

`supports_vision` answers True, False (only the user says no) or None (nobody knows). No network: `main`
also asks a managed local runtime, the Nous Portal catalog and a local Ollama server, which this does not.
`tool_result_images` answers whether a route takes images inside a tool result (True, False or None).
"""
from __future__ import annotations

import functools
import re
import tomllib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from importlib import resources
from types import MappingProxyType

# `main`'s strict reading of a capability flag: a quoted "false" must not read as yes.
_FLAGS = {**dict.fromkeys(("true", "yes", "on", "1"), True), **dict.fromkeys(("false", "no", "off", "0"), False)}
# OpenRouter routing variants that change which endpoint serves, never which model runs.
_OPENROUTER_VARIANTS = frozenset({"nitro", "floor", "exacto", "online"})
_DOTTED_VERSION = re.compile(r"(\d)\.(\d)")
# Claude 3+ and the named families take images; a catalog that has not caught up still gets them.
_CLAUDE_SEES = re.compile(r"^claude-(?:[3-9](?:[-.]|$)|opus-|sonnet-|haiku-|fable-|mythos(?:[-.]|$))")
_CLAUDE_BARE = frozenset({"anthropic", "commandcode-anthropic", "bedrock", "amazon-bedrock", "vertex",
                          "google-vertex", "azure-foundry", "opencode-zen", "opencode-go", "opencode"})
_CLAUDE_PREFIXED = frozenset({"openrouter", "ai-gateway", "vercel", "kilocode", "kilo"})
_BEDROCK_ARN = re.compile(r"^arn:[^:]+:bedrock:[^:]*:[^:]*:(?:foundation-model|inference-profile)/")
_BEDROCK_PREFIX = re.compile(r"^(?:[a-z]{2,6}\.)?anthropic\.")


def flag(raw: object) -> bool | None:
    """A config capability flag: a real bool, 0/1 or a YAML boolean word; anything else is unset."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return bool(raw) if raw in (0, 1) else None
    return _FLAGS.get(raw.strip().lower()) if isinstance(raw, str) else None


def supports_vision(provider: str, model: str, config: Mapping[str, object] | None = None, *,
                    requested: str = "") -> bool | None:
    """Can *model* on *provider* (canonical id; *requested* the name the user configured, which differs
    for a named custom provider) see an image? Config `model.supports_vision`, then the per-model flag
    under `providers.<name>.models` or `custom_providers[].models`, then the catalog."""
    config = config or {}
    names = _names(config, provider, requested)
    said = _config_says(config, names, model)
    if said is not None:
        return said
    if not provider.strip() or not model.strip():
        return None
    return True if _catalog_sees(config, provider.strip(), names, model) else None


def _names(config: Mapping[str, object], provider: str, requested: str) -> list[str]:
    configured = str(_section(config, "model").get("provider") or "").strip()
    names: list[str] = []
    for name in (requested.strip(), provider.strip(), configured):
        if name:
            names.append(name)
            if name.lower().startswith("custom:") and name[7:]:
                names.append(name[7:])
    return list(dict.fromkeys(names))


def _config_says(config: Mapping[str, object], names: list[str], model: str) -> bool | None:
    top = flag(_section(config, "model").get("supports_vision"))
    if top is not None:
        return top
    providers = _section(config, "providers")
    tables = [_mapping(_mapping(providers.get(name)).get("models")) for name in names]
    tables += [_mapping(entry.get("models")) for entry in _custom_entries(config, names)]
    for table in tables:
        entry = _mapping(table.get(model))
        said = flag(entry.get("supports_vision", entry.get("vision")))
        if said is not None:
            return said
    return None


def _custom_entries(config: Mapping[str, object], names: list[str]) -> Iterator[Mapping[str, object]]:
    raw = config.get("custom_providers")
    entries = [e for e in raw if isinstance(e, Mapping)] if isinstance(raw, list) else []
    for wanted in (n.lower() for n in names):
        yield from (e for e in entries if str(e.get("name") or "").strip().lower() == wanted)


def _catalog_sees(config: Mapping[str, object], provider: str, names: list[str], model: str) -> bool:
    tables = _tables()
    catalog = tables.catalogs.get(provider) or next(
        (alias for name in names if (alias := _catalog_alias(config, name, tables)) is not None), None)
    if catalog is not None and any(form in tables.vision.get(catalog, frozenset())
                                   for form in _forms(provider, model)):
        return True
    return _relay_vision(provider, model) or _claude(provider, catalog or "", model)


def _catalog_alias(config: Mapping[str, object], name: str, tables: _Tables) -> str | None:
    """A custom provider reaches the catalog only through its `catalog_provider`."""
    bare = name[7:] if name.lower().startswith("custom:") else name
    alias = _mapping(_section(config, "providers").get(bare)).get("catalog_provider")
    if not alias:
        alias = next((e.get("catalog_provider") for e in _custom_entries(config, [bare])), None)
    alias = str(alias or "").strip()
    if not alias:
        return None
    catalog = tables.catalogs.get(alias, alias)
    return catalog if catalog in tables.vision or catalog in tables.catalogs.values() else None


def _forms(provider: str, model: str) -> Iterator[str]:
    """The ids the catalog may hold *model* under (lower-cased): as given, an Ollama `:cloud` form,
    then the provider's own spellings (a routing variant, a vendor prefix, a dotted Claude version)."""
    for name in (model, f"{model}:cloud", f"{model}-cloud"):
        yield name.lower()
    prov, lowered = provider.lower(), model.lower()
    if prov == "openrouter" and ":" in model and model.rsplit(":", 1)[1].lower() in _OPENROUTER_VARIANTS:
        yield model.rsplit(":", 1)[0].lower()
    elif prov in ("vertex", "google-vertex") and lowered.startswith("google/"):
        yield lowered.split("/", 1)[1]
    elif prov == "anthropic":
        bare = lowered.split("/", 1)[1] if lowered.startswith("anthropic/") else lowered
        if bare.startswith("claude-"):
            yield bare
            yield _DOTTED_VERSION.sub(r"\1-\2", bare)


def _relay_vision(provider: str, model: str) -> bool:
    """OpenCode's relays resell vendor previews before the catalog has them; `-vision` in the id is the
    vendor's own marker."""
    family = provider.lower().removeprefix("custom:")
    return "-vision" in model.lower() and family.startswith(("opencode-zen", "opencode-go"))


def _claude(provider: str, catalog: str, model: str) -> bool:
    raw, slug = provider.strip().lower(), model.strip().lower()
    if raw in _CLAUDE_BARE or catalog in _CLAUDE_BARE:
        if raw == "bedrock" or catalog == "amazon-bedrock":
            slug = _BEDROCK_ARN.sub("", slug)
        slug = slug.split("/", 1)[1] if slug.startswith("anthropic/") else _BEDROCK_PREFIX.sub("", slug)
    elif raw in _CLAUDE_PREFIXED or catalog in _CLAUDE_PREFIXED:
        if not slug.startswith("anthropic/"):
            return False
        slug = slug.split("/", 1)[1]
    else:
        return False
    return bool(_CLAUDE_SEES.match(slug))


def tool_result_images(provider: str, model: str) -> bool | None:
    """Does *provider* take images inside a tool result? False: it (or, behind a routing aggregator, the
    vendor a `vendor/model` id names) refuses list-type tool content; True: it is known to carry them;
    None: unknown (the model's own vision decides)."""
    rules = _tables().tool_results
    name, slug = provider.strip().lower(), model.strip().lower()
    vendor, slash, _ = slug.partition("/")
    routed = (name in rules["routers"] or name.startswith("custom:")) and bool(slash and vendor)
    if name in rules["refuse"] or (routed and vendor in rules["refuse"]):
        return False
    if name in rules["carry"]:
        return True
    if name in rules["gemini"] and any(tag in slug for tag in rules["gemini_models"]):
        return True
    return None


@dataclass(frozen=True, slots=True)
class _Tables:
    catalogs: Mapping[str, str]                  # Hermes provider id -> catalog provider id
    vision: Mapping[str, frozenset[str]]         # catalog provider id -> lower-cased ids that see
    tool_results: Mapping[str, frozenset[str]]   # `[tool_results]`: carry, gemini, gemini_models, refuse, routers


@functools.cache
def _tables() -> _Tables:
    data = tomllib.loads(resources.files("hermes.model").joinpath("vision.toml").read_text(encoding="utf-8"))
    return _Tables(MappingProxyType(dict(data["catalogs"])),
                   MappingProxyType({k: frozenset(m.lower() for m in v) for k, v in data["vision"].items()}),
                   MappingProxyType({k: frozenset(v) for k, v in data["tool_results"].items()}))


def _section(config: Mapping[str, object], key: str) -> Mapping[str, object]:
    return _mapping(config.get(key))


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}
