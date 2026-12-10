"""What the metadata layer keeps on disk in the profile home, in the formats older builds read.

* ``context_length_cache.yaml``: ``{context_lengths: {"model@base_url": int}, bedrock_confirmed_v1: {...}}``.
  Rows are written under the canonical URL spelling (``providers.endpoint.canonical_url``); reads also
  accept the legacy literal and trailing-slash spellings. Every read-modify-write holds the file's
  cross-process lock, so two agents never drop each other's row.
* ``cache/openrouter_model_metadata.json`` and ``cache/endpoint_model_metadata.json``: TTL memos of the
  OpenRouter catalog and of remote ``/models`` listings, so one-shot runs do not refetch them.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from providers.endpoint import canonical_url

logger = logging.getLogger(__name__)

_LOCK_HOLDER = threading.local()
_LOCK_TIMEOUT_S = 5.0
_CONFIRMED = "bedrock_confirmed_v1"


def home_file(name: str) -> Path:
    from hermes_constants import get_hermes_home

    return get_hermes_home() / name


def cache_file(name: str) -> Path:
    return home_file("cache") / name


def load_json_dict(path: Path) -> dict[str, Any]:
    """The JSON object at *path*, or {} when missing or invalid."""
    try:
        with path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: Any) -> None:
    from utils import atomic_json_write

    try:
        atomic_json_write(path, data, indent=0, separators=(",", ":"))
    except (OSError, TypeError, ValueError) as exc:
        logger.debug("Failed to save %s: %s", path.name, exc)


# ── context_length_cache.yaml ──────────────────────────────────────────────────────────────────────
def context_cache_path() -> Path:
    return home_file("context_length_cache.yaml")


def _row_keys(model: str, base_url: str) -> tuple[str, ...]:
    """The canonical row key first, then the spellings older builds wrote."""
    canonical = f"{model}@{canonical_url(base_url)}"
    legacy = f"{model}@{(base_url or '').rstrip('/')}"
    return tuple(dict.fromkeys((canonical, legacy, f"{model}@{base_url}", f"{legacy}/")))


def _load_document() -> dict[str, dict]:
    path = context_cache_path()
    try:
        with open(path, encoding="utf-8-sig") as f:
            import hermes_yaml

            data = hermes_yaml.safe_load(f)
    except FileNotFoundError:
        return {"context_lengths": {}, _CONFIRMED: {}}
    except Exception as exc:  # health: allow BLE001 -- a corrupt cache reads as empty, never raises
        logger.debug("Failed to load context length cache: %s", exc)
        return {"context_lengths": {}, _CONFIRMED: {}}
    data = data if isinstance(data, dict) else {}
    return {section: data[section] if isinstance(data.get(section), dict) else {}
            for section in ("context_lengths", _CONFIRMED)}


def _write_document(lengths: dict, confirmed: dict) -> None:
    from utils import atomic_yaml_write

    document: dict[str, dict] = {"context_lengths": lengths}
    if confirmed:
        document[_CONFIRMED] = confirmed
    atomic_yaml_write(context_cache_path(), document)


@contextlib.contextmanager
def _locked() -> Any:
    """Hold the cache file's cross-process lock; yields False when it cannot be taken in time (the
    cache is best-effort: the update is skipped, never raised)."""
    from hermes_cli.auth import _file_lock

    path = context_cache_path()
    lock_path = path.with_name(path.name + ".lock")
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(_file_lock(lock_path, _LOCK_HOLDER, _LOCK_TIMEOUT_S,
                                           f"Timed out waiting for the context length cache lock ({lock_path})"))
        except (OSError, TimeoutError):
            logger.debug("Skipping context length cache update", exc_info=True)
            yield False
            return
        yield True


def get_cached_context_length(model: str, base_url: str, *, bedrock_confirmed: bool = False) -> int | None:
    """The persisted window for *model* on *base_url* (with Bedrock provenance when asked), or None."""
    document = _load_document()
    lengths = document["context_lengths"]
    matched = next((key for key in _row_keys(model, base_url) if lengths.get(key) is not None), None)
    length = lengths.get(matched) if matched else None
    if type(length) is not int:
        return None
    if bedrock_confirmed and document[_CONFIRMED].get(matched) != length:
        return None
    return length


def save_context_length(model: str, base_url: str, length: int, *, source: str = "") -> None:
    """Persist a discovered window under ``model@canonical_url``. A generic write revokes Bedrock
    provenance; ``source="bedrock-confirmed-v1"`` records it bound to the value."""
    if length <= 0:  # would make every later lookup return 0
        logger.warning("Refusing to cache non-positive context length %s@%s -> %s", model, base_url, length)
        return
    keys = _row_keys(model, base_url)
    with _locked() as held:
        if not held:
            return
        document = _load_document()
        lengths, confirmed = document["context_lengths"], document[_CONFIRMED]
        before = dict(confirmed)
        for key in keys:
            confirmed.pop(key, None)
        if source == "bedrock-confirmed-v1":
            confirmed[keys[0]] = length
        if lengths.get(keys[0]) == length and confirmed == before:
            return
        lengths[keys[0]] = length
        try:
            _write_document(lengths, confirmed)
            logger.info("Cached context length %s -> %s tokens", keys[0], f"{length:,}")
        except Exception as exc:  # health: allow BLE001 -- best-effort cache
            logger.debug("Failed to save context length cache: %s", exc)


def drop_context_length(model: str, base_url: str) -> None:
    """Remove every spelling of one row (and its provenance)."""
    keys = _row_keys(model, base_url)
    with _locked() as held:
        if not held:
            return
        document = _load_document()
        lengths, confirmed = document["context_lengths"], document[_CONFIRMED]
        if not any(key in lengths or key in confirmed for key in keys):
            return
        for key in keys:
            lengths.pop(key, None)
            confirmed.pop(key, None)
        try:
            _write_document(lengths, confirmed)
        except Exception:  # health: allow BLE001 -- best-effort cache
            logger.debug("Failed to invalidate context length cache entry %s", keys[0], exc_info=True)


# ── TTL memo files ─────────────────────────────────────────────────────────────────────────────────
def ttl_get(path: Path, key: str, ttl: float, *, ts_key: str, value_key: str) -> Any:
    """The ``value_key`` of the ``key`` entry when younger than *ttl* seconds, else None."""
    entry = load_json_dict(path).get(key)
    try:
        return entry[value_key] if isinstance(entry, dict) and time.time() - float(entry[ts_key]) < ttl else None
    except (KeyError, TypeError, ValueError):
        return None


def ttl_put(path: Path, key: str, value: Any, ttl: float, *, ts_key: str, value_key: str) -> None:
    """Write ``key`` and drop expired siblings. Best-effort."""
    now = time.time()

    def fresh(entry: Any) -> bool:
        try:
            return isinstance(entry, dict) and now - float(entry.get(ts_key, 0)) < ttl
        except (TypeError, ValueError):
            return False

    data = {k: v for k, v in load_json_dict(path).items() if fresh(v)}
    data[key] = {ts_key: now, value_key: value}
    write_json(path, data)


def openrouter_cache_path() -> Path:
    return cache_file("openrouter_model_metadata.json")


def load_openrouter_disk_cache() -> dict[str, dict[str, Any]]:
    """The processed OpenRouter catalog from disk ({} on any failure)."""
    return {str(k): v for k, v in load_json_dict(openrouter_cache_path()).items() if isinstance(v, dict)}


def openrouter_disk_age() -> float | None:
    try:
        age = time.time() - openrouter_cache_path().stat().st_mtime
    except OSError:
        return None
    return age if age >= 0 else None
