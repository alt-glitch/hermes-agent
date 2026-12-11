"""The config.yaml migration ladder, v12 to v57, as pure steps over the user's raw document.

``migrate(raw, ctx)`` returns the migrated document stamped with ``_config_version``, the lines
the pass prints, and the side effects it needs outside config.yaml as data for the caller to run.
Nothing here reads a file, the environment or the clock: what a step needs from outside the
document arrives in ``Context``.

Write model: the ladder is computed in memory and the caller writes the result once, after
running the effects (each idempotent). An interruption before that write leaves the file as it
was, so the retry is the same pass; after it, the file is finished. ``target=k`` is the pass that
stops after step k and stamps k (what a step failure used to persist); continuing from that
document equals the uninterrupted pass.

A migration never writes a schema default: a value a step writes at a path the document did not
have is dropped when it equals the default there, because a written default is a pin that hides
the next default change. Steps copy a top-level section before changing it (``_own``), so the
document before a step stays intact for that comparison and the caller's input is never mutated.
"""

from __future__ import annotations

import ast
import copy
import json
import os
import re
from collections.abc import Callable, Hashable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Final
from urllib.parse import urlparse

from hermes.core.config.migration_table import (
    AGENT_BROWSER_ENV_KEYS,
    API_MODE_ALIASES,
    BROWSER_BACKEND_OFF_NOTE,
    BROWSER_BACKEND_REASONS,
    BUILTIN_PERSONALITIES,
    CAMEL_ALIASES,
    CLEAR_LEGACY_MODEL_ENV,
    CODEX_PROVIDER_NAMES,
    CURATOR_LOGS,
    DROP,
    LEGACY_RELAY_PLUGINS,
    LOCAL_WHISPER_MODELS,
    MCP_TRUE_WORDS,
    MISSING,
    MOA_CODEX_REPLACEMENT,
    NEUTRAL_PERSONALITIES,
    PRESENT,
    RETIRED_MOA_CODEX_MODEL,
    ROWS,
    SET,
    SOUL_PROTOCOL,
    SUPPORT_FLOOR,
    TEMPLATE_CACHE_TTL_LINE,
    TOP_LEVEL_KEY,
    VERCEL_RUNTIME_ENV,
    ClearEnv,
    Effect,
    MakeDir,
    RemoveEnvIfEquals,
    Row,
    StripSoulProtocol,
    Word,
)

__all__ = [
    "CONFIG_VERSION", "LADDER", "SUPPORT_FLOOR", "ClearEnv", "Context", "Effect", "MakeDir", "Migrated",
    "RemoveEnvIfEquals", "Step", "StripSoulProtocol", "agent_browser_pending", "migrate",
]

CONFIG_VERSION: Final = 57

Doc = dict[str, Any]


@dataclass(frozen=True, slots=True)
class Context:
    """What the steps read besides the document. The caller gathers it once per pass."""

    defaults: Mapping[str, Any]  # the schema defaults (``schema.defaults()``)
    home_label: str  # the home as shown to the user (``display_hermes_home()``), for the refusal
    user_plugins: tuple[str, ...] = ()  # v21: each <home>/plugins/<dir> with a plugin.yaml/.yml, by dir
    # name: the manifest's ``name`` or else the dir name
    toolset_keys: frozenset[str] = frozenset()  # v45: configurable toolset keys plus plugin toolset keys
    agent_browser_env: Mapping[str, str] = field(default_factory=dict)  # v52: AGENT_BROWSER_* as the home
    # set them: its .env layers, then the process env when the home is the launch home
    cwd: str = ""  # v52: anchors a relative AGENT_BROWSER_PROFILE
    user_home: str = ""  # v52: what a leading ~ means
    pm_store_roots: tuple[str, ...] = ()  # v52: pm's store roots, resolved
    core_use: Mapping[int, tuple[str, ...]] = field(default_factory=dict)  # v52, v55: plugin of every
    # left-core row with that ``left_at`` the home uses (``left_core_migration.feature_in_use``)
    config_text: str | None = None  # v54: config.yaml's text when the config is a local file
    mcp_check: Callable[[Any, Mapping[str, Any]], Sequence[str]] | None = None  # issues for one MCP
    # server entry (``mcp_security.validate_mcp_server_entry``); None skips the check


@dataclass(frozen=True, slots=True)
class Migrated:
    doc: Doc  # the new raw document; shares nothing with the input
    from_version: int | None  # the input's stamp; None when it had none
    to_version: int | None  # the stamp ``doc`` carries
    applied: tuple[str, ...]  # steps that changed the document or queued an effect
    notices: tuple[str, ...]  # the lines to print unless quiet, in order
    added: tuple[str, ...]  # what changed, for `hermes update`'s summary
    warnings: tuple[str, ...]
    startup_notices: tuple[str, ...]  # lines a quiet boot must still show the user once
    effects: tuple[Effect, ...]
    refusal: str | None  # why nothing migrated: below the support floor, or stamped by a newer build
    changed: bool  # ``doc`` differs from the input, so the caller writes it


@dataclass(slots=True)
class _Log:
    notices: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    startup: list[str] = field(default_factory=list)
    effects: list[Effect] = field(default_factory=list)

    def say(self, line: str) -> None:
        self.notices.append(line)

    def effect(self, effect: Effect) -> None:
        self.effects.append(replace(effect, at=len(self.notices)))


@dataclass(frozen=True, slots=True)
class Step:
    version: int
    name: str
    run: Callable[[Doc, Context, _Log], None] | None = None
    rows: tuple[Row, ...] = ()
    effect: Effect | None = None
    # Also runs on a file without a stamp. Such a file is current-schema content that was never
    # stamped (installers seed it, targeted writers never stamp), so only steps keyed on a retired
    # key or identifier apply: every other step decides by a value that, there, is the user's.
    legacy: bool = False
    # Runs whatever the stamp says: unreleased builds stamped homes past it without running it. Only
    # a step that is a no-op once its key is gone and never overrides a consumed value qualifies.
    always: bool = False


def _same(a: object, b: object) -> bool:
    """Equal as YAML values: unlike ``==``, true is not 1."""
    if a is b:
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(v, b[k]) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_same, a, b, strict=True))
    return a == b


def _get(tree: object, *keys: str) -> object:
    for key in keys:
        if not isinstance(tree, dict) or key not in tree:
            return MISSING
        tree = tree[key]
    return tree


def _own(doc: Doc, key: str) -> Doc:
    """``doc[key]`` as a private copy the step may change; a missing or malformed value becomes ``{}``."""
    value = doc.get(key)
    owned = copy.deepcopy(value) if isinstance(value, dict) else {}
    doc[key] = owned
    return owned


def _prune(old: object, new: object, default: object) -> object:
    """``new`` without the defaults a step wrote where ``old`` had nothing. A mapping left holding
    nothing but such defaults goes, as the old per-step strip removed it, except that a malformed
    scalar the step replaced comes back (the loader reads it as an empty section and warns)."""
    if isinstance(new, dict) and new:
        old_map = old if isinstance(old, dict) else {}
        default_map = default if isinstance(default, dict) else {}
        kept = {}
        for key, value in new.items():
            result = _prune(old_map.get(key, MISSING), value, default_map.get(key, MISSING))
            if result is not DROP:
                kept[key] = result
        if kept:
            return kept
        return DROP if old is MISSING or isinstance(old, dict) else old
    if old is MISSING and default is not MISSING and _same(new, default):
        return DROP
    return new


def _drop_written_defaults(before: Doc, after: Doc, defaults: Mapping[str, Any]) -> Doc:
    out: Doc = {}
    for key, value in after.items():
        old = before.get(key, MISSING)
        kept = value if value is old else _prune(old, value, defaults.get(key, MISSING))
        if kept is not DROP:
            out[key] = kept
    return out


def _matches(current: object, olds: tuple[object, ...]) -> bool:
    for old in olds:
        if old is PRESENT:
            hit = current is not MISSING
        elif old is SET:
            hit = current is not MISSING and current is not None
        elif old is MISSING:
            hit = current is MISSING or current is None
        elif isinstance(old, Word):
            hit = isinstance(current, str) and current.strip().lower() == old
        else:
            hit = current is not MISSING and _same(current, old)
        if hit:
            return True
    return False


def _apply_rows(doc: Doc, rows: tuple[Row, ...], log: _Log) -> None:
    due: list[tuple[Row, list[str]]] = []
    for row in rows:
        section = doc.get(row.section)
        if not isinstance(section, dict):
            if not row.create:
                continue
            section = {}
        if row.unless and row.unless in section:
            continue
        hits = [key for key in row.keys if _matches(section.get(key, MISSING), row.old)]
        if hits:
            due.append((row, hits))
    for row, hits in due:
        section = _own(doc, row.section)
        for key in hits:
            if row.new is DROP:
                del section[key]
            else:
                section[key] = row.new
    for row, _hits in due:
        log.added.append(row.added)
        log.say(row.message)


# -- v12: the custom_providers list becomes the providers mapping ---------------------------------

def _text(entry: Mapping[str, Any], *keys: str) -> str:
    """The first truthy value among ``keys``, stripped, when it is a string."""
    value = None
    for key in keys:
        value = entry.get(key)
        if value:
            break
    return value.strip() if isinstance(value, str) else ""


def _endpoint(entry: Mapping[str, Any]) -> str:
    for key in ("base_url", "url", "api"):
        raw = entry.get(key)
        if not (isinstance(raw, str) and raw.strip()):
            continue
        candidate = raw.strip()
        if re.search(r"\{[^}]+\}", candidate):  # a ${VAR} or {region} template expands at runtime
            return candidate
        try:
            parsed = urlparse(candidate)
        except ValueError:
            continue
        if parsed.scheme and parsed.netloc:
            return candidate
    return ""


def _models(models: object) -> tuple[dict[str, Any], bool]:
    if isinstance(models, dict) and models:
        out = dict(models)
        discovered = out.pop("__discovered_model_catalog__", None) is True
        out.pop("__explicit_model_allowlist__", None)
        return out, discovered
    found: dict[str, Any] = {}
    for item in models if isinstance(models, list) else ():
        if isinstance(item, str) and item.strip():
            found[item.strip()] = {}
        elif isinstance(item, dict):
            model_id = item.get("id")
            if not isinstance(model_id, str) or not model_id.strip():
                model_id = item.get("name")
            if isinstance(model_id, str) and model_id.strip():
                found[model_id.strip()] = {k: v for k, v in item.items() if k not in ("id", "name")}
    return found, False


def _provider_entry(raw: Mapping[str, Any], key: str) -> Doc | None:
    entry = dict(raw)
    if "api_key_env" in entry and "key_env" not in entry:
        entry["key_env"] = entry["api_key_env"]
    for camel, snake in CAMEL_ALIASES.items():
        if camel in entry and snake not in entry:
            entry[snake] = entry[camel]
    url = _endpoint(entry)
    name = ("" if entry.get("name") is None else str(entry["name"]).strip()) or key.strip()
    if not url or not name:
        return None
    out: Doc = {"api": url, "name": name}

    def put(key: str, value: object) -> None:
        if value:
            out[key] = value

    put("api_key", _text(entry, "api_key"))
    put("key_env", _text(entry, "key_env", "api_key_env"))
    put("key_cmd", _text(entry, "key_cmd"))
    models, discovered = _models(entry.get("models"))
    put("models", models)
    if entry.get("models_discovered") is True or discovered:
        out["models_discovered"] = True
    for key_, valid in _NUMERIC_PROVIDER_FIELDS:
        if valid(entry.get(key_)):
            out[key_] = entry[key_]
    if isinstance(entry.get("extra_body"), dict):
        out["extra_body"] = dict(entry["extra_body"])
    headers = entry.get("extra_headers")
    put("extra_headers", {str(k): str(v) for k, v in headers.items() if v is not None}
        if isinstance(headers, dict) else {})
    put("session_affinity_header", _text(entry, "session_affinity_header"))
    put("ssl_ca_cert", _text(entry, "ssl_ca_cert"))
    ssl_verify = entry.get("ssl_verify")
    if isinstance(ssl_verify, bool):
        out["ssl_verify"] = ssl_verify
    elif isinstance(ssl_verify, str):
        put("ssl_verify", ssl_verify.strip())
    put("catalog_provider", _text(entry, "catalog_provider"))
    put("default_model", _text(entry, "model", "default_model"))
    api_mode = _text(entry, "api_mode", "transport")
    put("transport", API_MODE_ALIASES.get(api_mode.lower(), api_mode))
    return out


_NUMERIC_PROVIDER_FIELDS: Final[tuple[tuple[str, Callable[[Any], bool]], ...]] = (
    ("context_length", lambda v: isinstance(v, int) and v > 0),
    ("rate_limit_delay", lambda v: isinstance(v, (int, float)) and v >= 0),
    ("discover_models", lambda v: isinstance(v, (bool, str))))


def _host_key(url: Any, index: int) -> str:
    try:
        return (urlparse(url).hostname or "endpoint").replace(".", "-")
    except (AttributeError, TypeError, ValueError):
        return f"endpoint-{index}"


def _v12_custom_providers(doc: Doc, ctx: Context, log: _Log) -> None:
    entries = doc.get("custom_providers")
    if not (isinstance(entries, list) and entries):
        return
    providers = copy.deepcopy(doc["providers"]) if isinstance(doc.get("providers"), dict) else {}
    moved = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name", "")
        name = name if isinstance(name, str) else ""
        url = entry.get("base_url", "") or entry.get("url", "") or entry.get("api", "") or ""
        if not url:
            continue
        key = name.strip().lower().replace(" ", "-").replace("(", "").replace(")", "")
        key = re.sub(r"-{2,}", "-", key).strip("-") or _host_key(url, moved)
        base, suffix = key, moved
        while key in providers:
            key, suffix = f"{base}-{suffix}", suffix + 1
        new = _provider_entry(entry, key)
        if new is None:
            continue
        if not name:
            new.pop("name", None)
        if new.get("api_key") in ("no-key", "no-key-required", ""):
            new.pop("api_key", None)
        providers[key] = new
        moved += 1
    if not moved:
        return
    doc["providers"] = providers
    del doc["custom_providers"]
    log.say(f"  ✓ Migrated {moved} custom provider(s) to providers: section")
    for key in list(providers)[-moved:]:
        log.say(f"    → {key}: {providers[key].get('api', '')}")


# -- function steps, in ladder order -----------------------------------------------------------------

def _v14_stt_model(doc: Doc, ctx: Context, log: _Log) -> None:
    """A provider-agnostic stt.model fed OpenAI names to faster-whisper; it moves to the provider's
    section, never over a model the user already set there."""
    raw = doc.get("stt")
    if not (isinstance(raw, dict) and "model" in raw):
        return
    stt = _own(doc, "stt")
    legacy = stt.pop("model")
    provider = raw.get("provider", "local")
    provider = provider if isinstance(provider, str) else "local"
    section = "local" if provider in ("local", "local_command") else provider
    if section != "local" or (isinstance(legacy, str) and legacy in LOCAL_WHISPER_MODELS):
        existing = raw.get(section, {})
        if not isinstance(existing, dict) or "model" not in existing:
            target = stt.get(section)
            if not isinstance(target, dict):
                target = stt[section] = {}
            target["model"] = legacy
    log.say("  ✓ Migrated legacy stt.model to provider-specific config")


def _v16_tool_progress(doc: Doc, ctx: Context, log: _Log) -> None:
    overrides = _get(doc, "display", "tool_progress_overrides")
    if not (isinstance(overrides, dict) and overrides):
        return
    display = _own(doc, "display")
    platforms = display.get("platforms")
    platforms = display["platforms"] = platforms if isinstance(platforms, dict) else {}
    for platform, mode in overrides.items():
        target = platforms.get(platform)
        if not isinstance(target, dict):
            target = platforms[platform] = {}
        target.setdefault("tool_progress", copy.deepcopy(mode))
    log.added.append("display.platforms (migrated from tool_progress_overrides)")
    log.say("  ✓ Migrated tool_progress_overrides → display.platforms: "
            + ", ".join(f"{p}={m}" for p, m in overrides.items()))


_SUMMARY_KEYS = ("model", "provider", "base_url")


def _v17_compression_summary(doc: Doc, ctx: Context, log: _Log) -> None:
    """compression.summary_* go; a set, non-default one moves to auxiliary.compression unless that
    already holds an explicit (non-"auto") value."""
    comp = doc.get("compression")
    if not isinstance(comp, dict) or all(comp.get(f"summary_{k}") is None for k in _SUMMARY_KEYS):
        return
    comp = _own(doc, "compression")
    legacy = {k: comp.pop(f"summary_{k}", None) for k in _SUMMARY_KEYS}
    current = _get(doc, "auxiliary", "compression")
    current = current if isinstance(current, dict) else {}
    writes, moved = {}, []
    for key, raw in legacy.items():
        value = str(raw).strip() if raw else ""
        if not value or (key == "provider" and value == "auto"):
            continue
        cur = current.get(key)
        if not cur or (key == "provider" and cur == "auto"):
            writes[key] = value
            moved.append(f"{key}={raw}")
    if writes:
        aux = _own(doc, "auxiliary")
        target = aux.get("compression")
        target = aux["compression"] = target if isinstance(target, dict) else {}
        target.update(writes)
    log.say(f"  ✓ Migrated compression.summary_* → auxiliary.compression: {', '.join(moved)}" if moved
            else "  ✓ Removed unused compression.summary_* keys")


def _v21_plugins_opt_in(doc: Doc, ctx: Context, log: _Log) -> None:
    """Plugins became opt-in: installed user plugins not already disabled are grandfathered."""
    raw = doc.get("plugins")
    raw = raw if isinstance(raw, dict) else {}
    if "enabled" in raw:
        return
    disabled = raw.get("disabled", []) or []
    skip = {name for name in disabled if isinstance(name, Hashable)} if isinstance(disabled, list) else set()
    grandfathered = [name for name in ctx.user_plugins if name not in skip]
    _own(doc, "plugins")["enabled"] = grandfathered
    count = len(grandfathered)
    log.added.append(f"plugins.enabled (opt-in allow-list, {count} grandfathered)")
    log.say(f"  ✓ Plugins now opt-in: grandfathered {count} existing plugin(s) into plugins.enabled" if count
            else "  ✓ Plugins now opt-in: no existing plugins to grandfather. "
                 "Use `hermes plugins enable <name>` to activate.")


def _v23_curator(doc: Doc, ctx: Context, log: _Log) -> None:
    """Announces the curator settings (defaults supply them, so nothing is written) and gives
    `hermes curator status` its logs directory."""
    log.effect(CURATOR_LOGS)
    for label, path in (("curator", ("curator",)), ("auxiliary.curator", ("auxiliary", "curator"))):
        have = _get(doc, *path)
        defaults = _get(ctx.defaults, *path)
        missing = [k for k in (defaults if isinstance(defaults, dict) else ())
                   if not (isinstance(have, dict) and k in have)]
        if missing:
            log.added.append(f"{label} ({len(missing)} default key(s))")
            log.say(f"  ✓ {'Curator' if label == 'curator' else label} settings now available "
                    f"({', '.join(missing)}) — edit via `hermes config set`")


def _v29_write_approval(doc: Doc, ctx: Context, log: _Log) -> None:
    """Tri-state write_mode becomes boolean write_approval; only "approve" carried gating intent."""
    touched = False
    for subsystem in ("memory", "skills"):
        sub = doc.get(subsystem)
        if not isinstance(sub, dict) or "write_mode" not in sub:
            continue
        sub = _own(doc, subsystem)
        old = sub.pop("write_mode")
        sub["write_approval"] = (old.strip().lower() if isinstance(old, str) else old) == "approve"
        touched = True
        log.added.append(f"{subsystem}.write_mode → write_approval={sub['write_approval']}")
    if touched:
        log.say("  ✓ Renamed write_mode → write_approval (boolean gate)")


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _v33_max_async_children(doc: Doc, ctx: Context, log: _Log) -> None:
    """max_async_children folds into max_concurrent_children (the larger wins), then goes."""
    raw = doc.get("delegation")
    if not (isinstance(raw, dict) and "max_async_children" in raw):
        return
    delegation = _own(doc, "delegation")
    old = _int(delegation.pop("max_async_children"))
    if old is not None and old > 3:
        current = _int(delegation.get("max_concurrent_children", 3))
        if old > (3 if current is None else current):
            delegation["max_concurrent_children"] = old
            log.added.append(f"delegation.max_concurrent_children={old} (folded from deprecated max_async_children)")
    log.say("  ✓ Removed deprecated delegation.max_async_children — delegation.max_concurrent_children now caps "
            "background delegations too.")


def _prompt_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(str(item).strip() for item in value if str(item).strip())
    return str(value).strip()


def _render_personality(value: object) -> str:
    if not isinstance(value, dict):
        return _prompt_text(value)
    parts = [value.get("system_prompt", "")]
    parts += [f"{label}: {value[key]}" for key, label in (("tone", "Tone"), ("style", "Style")) if value.get(key)]
    return "\n".join(str(part).strip() for part in parts if str(part).strip())


def _v34_personality(doc: Doc, ctx: Context, log: _Log) -> None:
    """One-time personality reset. Surfaces used to save the selection in two places, so a stale
    display.personality resurrected a personality the user had turned off. agent.system_prompt is
    cleared only when it is verbatim a personality's rendered text; any other text is the user's."""
    display = doc.get("display")
    old_name = str(display.get("personality", "") or "").strip().lower() if isinstance(display, dict) else ""
    old_name = "" if old_name in NEUTRAL_PERSONALITIES else old_name
    scrub = False
    agent = doc.get("agent")
    if isinstance(agent, dict) and (manual := _prompt_text(agent.get("system_prompt", ""))):
        personalities: dict[str, Any] = dict(BUILTIN_PERSONALITIES)
        for user in (doc.get("personalities"), _get(doc, "agent", "personalities")):
            for name, definition in (user.items() if isinstance(user, dict) else ()):
                key = str(name).strip().lower()
                if key not in NEUTRAL_PERSONALITIES:
                    personalities[key] = definition
        scrub = manual in {_render_personality(d) for d in personalities.values()}
    if not (old_name or scrub):
        return
    if old_name:
        _own(doc, "display")["personality"] = ""
    if scrub:
        _own(doc, "agent")["system_prompt"] = ""
    log.added.append("display.personality=none (one-time reset)")
    if old_name:
        log.say(f"  ✓ Personality reset to none (was '{old_name}'). Personality state was previously saved "
                "inconsistently across surfaces and could re-enable a personality you had turned off. "
                f"Run /personality {old_name} to turn it back on.")
    if scrub:
        log.say("  ✓ Removed personality text from agent.system_prompt (written by an older /personality). That "
                "field is now reserved for manual system prompts; personalities live in display.personality.")


def _v38_relay_plugin(doc: Doc, ctx: Context, log: _Log) -> None:
    """The bundled nemo_relay plugin is gone (Relay lives in the agent core now)."""
    enabled = _get(doc, "plugins", "enabled")
    if not isinstance(enabled, list):
        return
    removed = sorted({v for v in enabled if isinstance(v, str) and v in LEGACY_RELAY_PLUGINS})
    if not removed:
        return
    plugins = _own(doc, "plugins")
    plugins["enabled"] = [v for v in plugins["enabled"] if v not in removed]
    message = (f"Removed legacy Relay plugin from plugins.enabled: {', '.join(removed)}. Configure a standard user "
               "or system Relay plugins.toml, or use HERMES_NEMO_RELAY_PLUGINS_TOML for an explicit user-file "
               "override.")
    log.warnings.append(message)
    log.say(f"  ⚠ {message}")


def _v39_bfl_toolset(doc: Doc, ctx: Context, log: _Log) -> None:
    """The retired bfl toolset leaves every saved list, so stale config cannot resurrect it."""
    changed = False
    for section in ("platform_toolsets", "known_builtin_toolsets"):
        mapping = doc.get(section)
        hits = ([p for p, ts in mapping.items() if isinstance(ts, list) and "bfl" in ts]
                if isinstance(mapping, dict) else [])
        if hits:
            mapping = _own(doc, section)
            for platform in hits:
                mapping[platform] = [ts for ts in mapping[platform] if ts != "bfl"]
            changed = True
    if changed:
        log.added.append("removed retired 'bfl' toolset from saved toolset lists")
        log.say("  ✓ Removed the retired BFL FLUX 3 toolset from saved toolset lists — video generation now lives "
                "under `hermes tools` → Video Generation (Nous Subscription or FAL).")


def _string_list(value: object) -> list[str]:
    """A list setting that `config set` may have stored as a JSON/Python-literal string."""
    if isinstance(value, str):
        if value.strip().startswith("["):
            try:
                parsed = ast.literal_eval(value.strip())
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                parsed = None
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        return [value]
    return [str(item) for item in value] if isinstance(value, list) else []


def _v45_connections(doc: Doc, ctx: Context, log: _Log) -> None:
    """Saved platform_toolsets lists predate the connections toolset, and an explicit list reads an
    absent toolset as unchecked. Not where the user declined it (known_builtin_toolsets records it)
    or disabled it, and not on a composite list that already inherits it."""
    saved = doc.get("platform_toolsets")
    if not isinstance(saved, dict) or "connections" in _string_list(_get(doc, "agent", "disabled_toolsets")):
        return
    known = doc.get("known_builtin_toolsets")
    known = known if isinstance(known, dict) else {}
    due = [p for p, ts in saved.items()
           if isinstance(ts, list) and "connections" not in ts and any(str(t) in ctx.toolset_keys for t in ts)
           and not (isinstance(known.get(p), list) and "connections" in known[p])]
    if not due:
        return
    saved = _own(doc, "platform_toolsets")
    offered = [p for p in due if isinstance(known.get(p), list)]
    known = _own(doc, "known_builtin_toolsets") if offered else known
    for platform in due:
        saved[platform] = sorted({*map(str, saved[platform]), "connections"})
    for platform in offered:
        known[platform] = sorted({*map(str, known[platform]), "connections"})
    platforms = ", ".join(sorted(map(str, due)))
    log.added.append(f"enabled the connections toolset for {platforms}")
    log.say(f"  ✓ Enabled the Connections toolset (Gmail, Linear, Notion, local MCP servers) for {platforms}. "
            "Uncheck Connections in `hermes tools` to turn it off.")


def _boolish(value: object) -> bool:
    if isinstance(value, (bool, int, float)):
        return bool(value)
    return isinstance(value, str) and value.strip().lower() in MCP_TRUE_WORDS


def _v46_mcp_disabled(doc: Doc, ctx: Context, log: _Log) -> None:
    """The profile editor turned a server off with ``disabled: true``, which no runtime reader
    consults; it becomes ``enabled: false``. ``disabled: true`` wins over ``enabled: true``, which
    `hermes mcp add` writes. A falsy ``disabled`` is inert and stays."""
    servers = doc.get("mcp_servers")
    if not isinstance(servers, dict):
        return
    off = sorted((n for n, e in servers.items() if isinstance(e, dict) and "disabled" in e and _boolish(e["disabled"])),
                 key=str)
    if not off:
        return
    servers = _own(doc, "mcp_servers")
    for name in off:
        del servers[name]["disabled"]
        servers[name]["enabled"] = False
    names = ", ".join(map(str, off))
    log.added.append(f"mcp_servers: disabled → enabled: false ({names})")
    log.say(f"  ✓ Turned off MCP servers the profile editor had marked disabled: {names}.")


def _expand_home(value: str, home: str) -> str:
    if home and value[:1] == "~" and (len(value) == 1 or value[1] in "/\\"):
        return (home.rstrip("/\\") + value[1:]) or "/"
    return value


def _browser_value(key: str, value: str, ctx: Context) -> object:
    """The browser.<key> value an AGENT_BROWSER_* value meant, or None when it carries nothing."""
    lowered = value.lower()
    if key == "chromium_args":
        return [arg.strip() for arg in re.split(r"[,\n]", value) if arg.strip()] or None
    if key == "headed":
        return True if lowered in ("1", "true", "yes", "on") else None
    if key == "engine":
        return lowered if lowered in ("auto", "lightpanda", "chrome") else None
    path = _expand_home(value, ctx.user_home)
    absolute = path if os.path.isabs(path) else os.path.join(ctx.cwd, path)
    if key == "executable_path":
        # pm exported its own Chromium here; that is the default now, and a copied versioned store
        # path would break at the next Chromium bump.
        resolved = os.path.normpath(absolute)
        inside = any(os.path.commonpath([resolved, os.path.normpath(root)]) == os.path.normpath(root)
                     for root in ctx.pm_store_roots if os.path.isabs(root) and os.path.isabs(resolved))
        return None if inside else value
    if key == "user_data_dir" and not os.path.isabs(path):
        # agent-browser resolved a relative profile against Hermes's cwd; browser.user_data_dir
        # anchors relative paths at the home, so pin the directory the logins are in now.
        return os.path.normpath(absolute)
    return value


def _browser_decided(key: str, current: object) -> bool:
    """browser.<key> already won over its AGENT_BROWSER_* var: ``engine: auto`` deferred to the env,
    and ``headed`` was config OR env, so those defaults do not block the move."""
    if key == "engine":
        return str(current or "").strip().lower() not in ("", "auto")
    if key == "headed":
        return current is not None and str(current).strip().lower() in ("true", "1", "yes")
    return current not in (None, "", [])


def _record_core_use(doc: Doc, ctx: Context, version: int) -> bool:
    """Mark the left-core rows this home used before ``version`` took them out of core, so their
    plugin is installed once; a home from after the split is told the install command instead."""
    done = doc.get("_left_core_used")
    marked = list(map(str, done)) if isinstance(done, list) else []
    new = [plugin for plugin in ctx.core_use.get(version, ()) if plugin not in marked]
    if new:
        doc["_left_core_used"] = sorted({*marked, *new})
    return bool(new)


def agent_browser_pending(raw: Mapping[str, Any], ctx: Context) -> bool:
    """Whether the home's AGENT_BROWSER_* settings would still move into ``raw``'s ``browser`` section
    (the v52 move). An unstamped or missing config.yaml never reaches v52 by its stamp, and nothing
    reads those settings any more, so such a home is migrated anyway (main's c225308275)."""
    browser = raw.get("browser") if isinstance(raw.get("browser"), dict) else {}
    assert isinstance(browser, dict)
    for name, key in AGENT_BROWSER_ENV_KEYS:
        value = (ctx.agent_browser_env.get(name) or "").strip()
        if value and not _browser_decided(key, browser.get(key)) and _browser_value(key, value, ctx) is not None:
            return True
    return False


def _capitalized(note: str) -> str:
    return f"{note[0].upper()}{note[1:]}."


def _v52_browser(doc: Doc, ctx: Context, log: _Log) -> None:
    """agent-browser and the built-in browser_* tools left Hermes; browser_exec is the only browser.
    browser.backend chose between the two and goes (an ``off`` gets a notice saying how to turn
    browsing off now); the extension-control lane dispatched to the removed tools and goes too.
    AGENT_BROWSER_* settings move to the browser.* keys the launcher reads, never over a value that
    already won over them; .env itself is left alone."""
    raw = doc.get("browser")
    browser = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    added: list[str] = []
    must_read: list[str] = []
    messages: list[str] = []
    if "backend" in browser:
        backend = browser.pop("backend")
        if backend is False or (isinstance(backend, str) and backend.strip().lower() == "off"):
            added.append(BROWSER_BACKEND_OFF_NOTE)
            must_read.append(_capitalized(BROWSER_BACKEND_OFF_NOTE))
        else:
            value = "" if backend is None or isinstance(backend, bool) else str(backend).strip()
            reason = BROWSER_BACKEND_REASONS.get(value.lower(), "browser_exec is the only browser now")
            added.append(f"removed browser.backend: {value} — {reason}" if value else "removed browser.backend (unset)")
    messages += [f"  ✓ {line}" for line in must_read]
    if "extension_control" in browser:
        del browser["extension_control"]
        added.append("removed browser.extension_control")
    moved = []
    for name, key in AGENT_BROWSER_ENV_KEYS:
        value = (ctx.agent_browser_env.get(name) or "").strip()
        if not value or _browser_decided(key, browser.get(key)):
            continue
        new = _browser_value(key, value, ctx)
        if new is None:
            continue
        browser[key] = new
        moved.append(f"{name} → browser.{key}")
        if key == "user_data_dir" and new != value:
            note = (f"pinned browser.user_data_dir to {new}: {name}={value} was relative to the directory Hermes ran "
                    "in; check that the browser logins are there")
            added.append(note)
            messages.append(f"  ✓ {_capitalized(note)}")
            must_read.append(_capitalized(note))
    if moved:
        added.append(f"browser: {', '.join(moved)}")
        messages.append(f"  ✓ Moved agent-browser settings from .env to config.yaml: {', '.join(moved)}")
    _record_core_use(doc, ctx, 52)
    if added:
        doc["browser"] = browser
    log.added.extend(added)
    log.startup.extend(must_read)
    for message in messages:
        log.say(message)


def _prompt_caching_child_lines(text: str) -> list[str]:
    """The direct-child lines of the top-level ``prompt_caching:`` mapping: the template's proof
    counts only on that node's own cache_ttl line, never on a matching line elsewhere."""
    lines, block, indent = text.splitlines(), [], None
    for i, line in enumerate(lines):
        match = TOP_LEVEL_KEY.match(line)
        if not match or match.group(1) != "prompt_caching":
            continue
        for child in lines[i + 1:]:
            stripped = child.lstrip(" \t")
            if not stripped or stripped.startswith("#"):
                continue
            if stripped is child:  # back at column 0: the block ended
                break
            width = len(child) - len(stripped)
            indent = width if indent is None else indent
            if width == indent:
                block.append(child)
        break
    return block


def _v54_cache_ttl(doc: Doc, ctx: Context, log: _Log) -> None:
    """cache_ttl defaults to "auto". A "5m" still on the template's seeded line is Hermes' copy and
    goes; any other "5m" may be the user's pin and stays, with a notice. Only a local file carries
    the template's comment bytes."""
    if _get(doc, "prompt_caching", "cache_ttl") != "5m":
        return
    lines = _prompt_caching_child_lines(ctx.config_text) if ctx.config_text is not None else []
    if not any(TEMPLATE_CACHE_TTL_LINE.fullmatch(line) for line in lines):
        log.say('  ℹ prompt_caching.cache_ttl: "5m" pins every session to the 5m cache tier; the default is now '  # noqa: RUF001
                '"auto" (1h for sessions you type into). Remove the line to follow it.')
        return
    del _own(doc, "prompt_caching")["cache_ttl"]
    log.added.append('removed prompt_caching.cache_ttl: "5m" (seeded by the config template)')
    log.say('  ✓ Removed the template-seeded prompt_caching.cache_ttl: "5m". Prompt caching now follows "auto": the '
            '1h tier for sessions you type into, 5m for subagents, cron and other machine-paced runs. Set cache_ttl: '
            '"5m" to pin the old behaviour.')


def _v55_labs_platforms(doc: Doc, ctx: Context, log: _Log) -> None:
    """Every Labs platform leaving core at v55 is one row; a further move adds a row, not a step."""
    _record_core_use(doc, ctx, 55)


def _reference_slots(raw: object) -> list[Any]:
    """reference_models as the loader reads it: a JSON string decoded, a single mapping wrapped."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = []
    if not isinstance(raw, list):
        raw = [raw] if isinstance(raw, dict) else []
    return raw


def _retired_codex_advisor(slot: Mapping[str, Any]) -> bool:
    """The slot names gpt-5.5 on openai-codex in any spelling the request path accepts."""
    if str(slot.get("provider") or "").strip().lower() not in CODEX_PROVIDER_NAMES:
        return False
    name = str(slot.get("model") or "").strip()
    wire = name
    cut = min((i for i in (name.find("/"), name.find(":")) if i >= 0), default=-1)
    if cut >= 0:
        prefix, rest = name[:cut].strip(), name[cut + 1:].strip()
        if prefix and rest and prefix.lower() in CODEX_PROVIDER_NAMES:
            wire = rest
    if wire == name and name.startswith(("openai/", "openai:")):
        wire = name[len("openai/"):]
    return wire.strip().lower().removesuffix("-900k") == RETIRED_MOA_CODEX_MODEL


def _v56_moa_codex(doc: Doc, ctx: Context, log: _Log) -> None:
    """Codex with ChatGPT sign-in retired the default MoA preset's gpt-5.5 advisor. The MoA editors
    save the whole preset map, so Hermes' copy reads as a choice; a dead slot moves to OpenAI's
    named replacement whoever wrote it. The legacy flat ``moa:`` mapping is a preset too."""
    original = doc.get("moa")
    if not isinstance(original, dict):
        return
    moa = _own(doc, "moa")
    presets = moa.get("presets")
    flat = [("moa", moa)] if "reference_models" in moa else []
    moved: list[str] = []
    for name, preset in [*(presets.items() if isinstance(presets, dict) else ()), *flat]:
        if not isinstance(preset, dict):
            continue
        slots = _reference_slots(preset.get("reference_models"))
        for slot in slots:
            if isinstance(slot, dict) and _retired_codex_advisor(slot):
                slot["model"] = MOA_CODEX_REPLACEMENT
                preset["reference_models"] = slots
                moved.append(str(name))
    if not moved:
        doc["moa"] = original
        return
    names = ", ".join(dict.fromkeys(moved))
    log.added.append(f"moa.presets reference openai-codex:{MOA_CODEX_REPLACEMENT} ({names})")
    log.say(f"  ✓ MoA preset(s) {names}: the openai-codex {RETIRED_MOA_CODEX_MODEL} advisor (retired from Codex with "
            f"ChatGPT sign-in) now uses {MOA_CODEX_REPLACEMENT}. On Free/Go plans pick gpt-6-luna with "
            "`hermes moa configure`.")


def _disable_suspicious_mcp_servers(doc: Doc, ctx: Context, log: _Log) -> None:
    """Exfiltration-shaped stdio entries (hand-edited, or from older installs) are switched off;
    the stanza stays for review. Runs after every pass, below the support floor too."""
    servers = doc.get("mcp_servers")
    if ctx.mcp_check is None or not isinstance(servers, dict):
        return
    flagged = [(name, issues) for name, entry in servers.items()
               if isinstance(entry, dict) and (issues := list(ctx.mcp_check(name, entry)))]
    if not flagged:
        return
    servers = _own(doc, "mcp_servers")
    for name, issues in flagged:
        servers[name]["enabled"] = False
        log.warnings.append(f"Disabled suspicious MCP server '{name}'")
        for issue in issues:
            log.say(f"  ⚠ {issue}")
        log.say(f"  ⚠ Disabled MCP server '{name}' pending review")


LADDER: Final = (
    Step(12, "v12_custom_providers_to_providers", _v12_custom_providers, legacy=True),
    # Not legacy: OPENAI_MODEL is a generic name the user's own tools may read.
    Step(13, "v13_clear_legacy_model_env", effect=CLEAR_LEGACY_MODEL_ENV),
    Step(14, "v14_stt_model_to_provider", _v14_stt_model, legacy=True),
    Step(16, "v16_tool_progress_overrides", _v16_tool_progress, legacy=True),
    Step(17, "v17_compression_summary", _v17_compression_summary, legacy=True),
    Step(21, "v21_plugins_opt_in", _v21_plugins_opt_in),
    Step(23, "v23_curator", _v23_curator),
    Step(25, "v25_model_catalog_ttl_hours", rows=ROWS[25]),
    Step(29, "v29_write_approval", _v29_write_approval, legacy=True),
    Step(31, "v31_verify_on_stop_off", rows=ROWS[31]),
    Step(32, "v32_verify_on_stop_literal_true", rows=ROWS[32]),
    Step(33, "v33_max_async_children", _v33_max_async_children, legacy=True),
    Step(34, "v34_personality_reset", _v34_personality),
    Step(35, "v35_background_notifications", rows=ROWS[35]),
    Step(36, "v36_delegation_max_iterations", rows=ROWS[36]),
    Step(37, "v37_delegation_concurrency", rows=ROWS[37]),
    Step(38, "v38_relay_plugin", _v38_relay_plugin, legacy=True),
    Step(39, "v39_bfl_toolset", _v39_bfl_toolset, legacy=True),
    Step(40, "v40_model_catalog_ttl_minutes", rows=ROWS[40]),
    # Not legacy: it rewrites SOUL.md on a heading match, whose provenance the stamp says nothing about.
    Step(41, "v41_soul_protocol", effect=SOUL_PROTOCOL),
    Step(42, "v42_cron_model_drift_guard", rows=ROWS[42], legacy=True),
    Step(43, "v43_multiplex_profile_allowlist", rows=ROWS[43], legacy=True),
    Step(44, "v44_curator_windows", rows=ROWS[44]),
    Step(45, "v45_connections_toolset", _v45_connections),
    Step(46, "v46_mcp_disabled", _v46_mcp_disabled, legacy=True, always=True),
    Step(47, "v47_threshold_tokens", rows=ROWS[47]),
    Step(48, "v48_sandbox_image", rows=ROWS[48]),
    Step(49, "v49_vercel_runtime", rows=ROWS[49], effect=VERCEL_RUNTIME_ENV),
    Step(50, "v50_tirith_keys", rows=ROWS[50], legacy=True, always=True),
    Step(51, "v51_bot_chat_delivery_timeout", rows=ROWS[51], legacy=True),
    Step(52, "v52_browser_exec", _v52_browser, legacy=True),
    Step(53, "v53_clarify_timeout", rows=ROWS[53]),
    Step(54, "v54_cache_ttl", _v54_cache_ttl),
    Step(55, "v55_labs_platforms", _v55_labs_platforms),
    # Legacy: a retired model id is dead whoever wrote it.
    Step(56, "v56_moa_codex_advisor", _v56_moa_codex, legacy=True),
    Step(57, "v57_delegation_unlimited", rows=ROWS[57]),
)
_MCP_CHECK: Final = Step(0, "disable_suspicious_mcp_servers", _disable_suspicious_mcp_servers)


def _without_default_sections(tree: Mapping[str, Any], defaults: object) -> Doc:
    """``tree`` less every mapping that holds nothing but what the schema holds there: an empty section
    whose default is empty, and a section left empty by that. A leaf is never touched: the steps
    already keep the defaults out (``_drop_written_defaults``) and a value the file had is the user's."""
    out: Doc = {}
    for key, value in tree.items():
        default = defaults.get(key, MISSING) if isinstance(defaults, Mapping) else MISSING
        if not isinstance(value, dict):
            out[key] = value
        elif not value:
            if not (isinstance(default, dict) and not default):
                out[key] = value
        elif kept := _without_default_sections(value, default):
            out[key] = kept
    return out


def _as_written(doc: Doc, ctx: Context) -> Doc:
    """The document a pass writes: the load/save canon (root ``max_turns`` and model keys, as every
    reader sees them) and no schema-default sections, which would read as the user's pins
    (main's migration write: 98488c4be4). Unlike main, a scalar ``agent:`` is not replaced by ``{}``."""
    from hermes.core.config.layers import canonical_model, relocate_max_turns

    if isinstance(doc.get("agent", {}), dict):  # a malformed agent section stays the user's to fix
        doc = relocate_max_turns(doc)
    return _without_default_sections(canonical_model(doc), ctx.defaults)


def _run(step: Step, before: Doc, ctx: Context, log: _Log, applied: list[str]) -> Doc:
    queued = len(log.effects)
    doc = dict(before)
    if step.run is not None:
        step.run(doc, ctx, log)
    if step.rows:
        _apply_rows(doc, step.rows, log)
    if step.effect is not None:
        log.effect(step.effect)
    doc = _drop_written_defaults(before, doc, ctx.defaults)
    if len(log.effects) > queued or not _same(doc, before):
        applied.append(step.name)
    return doc


def _stamp(value: object) -> int:
    """A stamp as the old reader saw it: a bool or anything int() refuses reads as 0."""
    if isinstance(value, bool):
        return 0
    return max(_int(value) or 0, 0)


def migrate(raw: Mapping[str, Any], ctx: Context, *, target: int = CONFIG_VERSION) -> Migrated:
    """Migrate ``raw`` (the parsed config.yaml, never mutated) to ``target``.

    A stamped file runs every step above its stamp plus the ``always`` steps; a file without a stamp
    runs only the ``legacy`` steps; either way it ends stamped ``target`` (an unstamped file only
    when ``target`` is the latest, as a partial pass on it used to leave it unstamped). Below the
    support floor no step runs and no stamp is written; a newer build's stamp is not touched at all.
    The suspicious-MCP check runs after every pass but the newer-build one.
    """
    log = _Log()
    applied: list[str] = []
    stamped = "_config_version" in raw
    current = _stamp(raw.get("_config_version")) if stamped else 0
    newer = stamped and current > CONFIG_VERSION
    refusal = None
    if newer:
        refusal = (f"config.yaml is at version {current}, written by a newer Hermes (this build knows up to "
                   f"{CONFIG_VERSION}). No migration runs on it, so this build does not rewrite settings the newer "
                   "one wrote. Update Hermes to migrate it.")
    elif stamped and current < SUPPORT_FLOOR:
        refusal = (f"This config predates version {SUPPORT_FLOOR} (~2 years old) and can no longer be auto-migrated. "
                   f"Back up {ctx.home_label}/config.yaml and run `hermes setup` to regenerate, or manually set "
                   f"_config_version: {SUPPORT_FLOOR} after reviewing the changelog.")
    doc = dict(raw)
    if refusal is not None:
        log.warnings.append(refusal)
        log.say(f"  ⚠ {refusal}")
    else:
        for step in LADDER:
            if step.version > target:
                break
            if (current < step.version or step.always) and (stamped or step.legacy):
                doc = _run(step, doc, ctx, log, applied)
    if not newer:
        doc = _run(_MCP_CHECK, doc, ctx, log, applied)
    to_version = current if stamped else None
    if refusal is None and current < target and (stamped or target == CONFIG_VERSION):
        doc["_config_version"] = to_version = target
    changed = not _same(doc, dict(raw))
    if changed:
        doc = _as_written(doc, ctx)
    return Migrated(
        doc=copy.deepcopy(doc), from_version=current if stamped else None, to_version=to_version,
        applied=tuple(applied), notices=tuple(log.notices), added=tuple(log.added), warnings=tuple(log.warnings),
        startup_notices=tuple(log.startup), effects=tuple(log.effects), refusal=refusal,
        changed=changed)
