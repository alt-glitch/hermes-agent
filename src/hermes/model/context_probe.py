"""Asking an endpoint how much context a model takes, once, after the conversation has started.

`probe_context(route, environ, home)` sends one request to the route's model catalog (OpenRouter's
public catalog, or an OpenAI-compatible endpoint's `/models`), reads the model's window and keeps it
in `<home>/context_length_cache.yaml`, the file and format `main` keeps (`context_lengths:
{"<model>@<base_url>": tokens}`), so a window either one learned serves both. Nothing here runs on the
request path: the caller runs it after the first reply, off the turn, and passes `cached_windows(home)`
to `context_window`. Providers whose `/models` reports a provider cap rather than the window (every
named provider but OpenRouter) are not asked.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from hermes.core import units
from hermes.core.units import Seconds
from hermes.model.types import Route

CACHE_FILE = "context_length_cache.yaml"
OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"
# Fields a `/models` entry names its window in (agent/model_metadata.py:425).
WINDOW_KEYS = ("context_length", "context_window", "context_size", "max_context_length", "max_position_embeddings",
               "max_model_len", "max_input_tokens", "max_sequence_length", "max_seq_len", "n_ctx_train", "n_ctx",
               "ctx_size")
TIMEOUT = units.seconds(10.0)
Fetch = Callable[[str, Mapping[str, str], float], Any]  # url, headers, timeout -> parsed JSON (raises on failure)


def cache_key(model: str, base_url: str) -> str:
    return f"{model}@{base_url.rstrip('/')}"


def cached_windows(home: Path) -> Mapping[str, int]:
    """The windows probed so far (`main`'s too); empty when the file is missing or unreadable."""
    from hermes.core.config.yaml import YamlError, parse

    try:
        document = parse((home / CACHE_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, YamlError):
        return {}
    lengths = document.get("context_lengths")
    if not isinstance(lengths, Mapping):
        return {}
    return {str(k): v for k, v in lengths.items() if type(v) is int and v > 0}


def probe_context(route: Route, environ: Mapping[str, str], home: Path, *, fetch: Fetch | None = None) -> int | None:
    """The route's window as its catalog states it, saved for every later session; None when the route
    has no catalog worth asking, the request fails, or the catalog does not name the model. One request;
    a window already cached is not asked again."""
    base = route.endpoint.url.rstrip("/")
    key = cache_key(route.model, base)
    if key in cached_windows(home):
        return cached_windows(home)[key]
    url = _catalog_url(route)
    if url is None:
        return None
    headers = {} if url == OPENROUTER_MODELS else _auth(route)
    try:
        payload = (fetch or _get)(url, headers, TIMEOUT)
    except (OSError, ValueError):
        return None
    window = _window_of(payload, route.model)
    if window is not None:
        _save(home, key, window)
    return window


def _catalog_url(route: Route) -> str | None:
    host = route.endpoint.host
    if host == "openrouter.ai":
        return OPENROUTER_MODELS
    if route.provider not in ("", "custom") or _known_host(host):
        return None
    base = route.endpoint.request_url.split("?", 1)[0].rstrip("/")
    return base + "/models"


def _known_host(host: str) -> bool:
    """A named provider's host reached by URL alone: its `/models` states its cap, not the window."""
    from hermes.model._catalog import catalog

    table = catalog()
    return table.endpoint_for(host) is not None or any(row.serves_host(host) for row in table.providers.values())


def _auth(route: Route) -> dict[str, str]:
    return {"Authorization": f"Bearer {route.api_key.reveal()}"} if route.api_key else {}


def _window_of(payload: Any, model: str) -> int | None:
    """The model's entry: its own id, else the only entry, else one whose id contains the model or is
    contained in it (agent/model_metadata.py:1089-1098)."""
    entries = payload.get("data") if isinstance(payload, Mapping) else None
    if not isinstance(entries, list):
        return None
    by_id = {str(e["id"]): e for e in entries if isinstance(e, Mapping) and e.get("id")}
    entry = by_id.get(model)
    if entry is None and len(by_id) == 1:
        entry = next(iter(by_id.values()))
    if entry is None and model:
        entry = next((e for name, e in by_id.items() if model in name or name in model), None)
    if entry is None:
        return None
    return next((n for mapping in _dicts(entry) for key, value in mapping.items()
                 if str(key).lower() in WINDOW_KEYS and (n := _tokens(value)) is not None), None)


def _dicts(value: Any) -> Iterator[Mapping[str, Any]]:
    """The entry, then every mapping inside it, depth first: a window key is read where it first
    appears, in the entry's own order (agent/model_metadata.py:789-817)."""
    if isinstance(value, Mapping):
        yield value
        for nested in value.values():
            yield from _dicts(nested)
    elif isinstance(value, list):
        for item in value:
            yield from _dicts(item)


def _tokens(value: Any) -> int | None:
    """A plausible window: 1,024 to 10M tokens, a number or a numeral (`"131,072"`)."""
    if isinstance(value, bool):
        return None
    try:
        number = int(value.strip().replace(",", "") if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return None
    return number if 1024 <= number <= 10_000_000 else None


def remember_window(home: Path, route: Route, window: int) -> None:
    """A window the provider stated (an overflow error naming its limit), kept for every later
    session of the route as `main` keeps it."""
    _save(home, cache_key(route.model, route.endpoint.url), window)


def _save(home: Path, key: str, window: int) -> None:
    """Under `main`'s lock (`context_length_cache.yaml.lock`), keeping every other entry and section."""
    from hermes.core.config.yaml import YamlError, parse, render
    from hermes.core.fs import FileLock, LockTimeout, atomic_write

    path = home / CACHE_FILE
    try:
        with FileLock.beside(path, timeout=5.0):
            try:
                document = parse(path.read_text(encoding="utf-8-sig"))
            except FileNotFoundError:
                document = {}
            lengths = document.get("context_lengths")
            lengths = dict(lengths) if isinstance(lengths, Mapping) else {}
            if lengths.get(key) == window:
                return
            lengths[key] = window
            atomic_write(path, render({**document, "context_lengths": lengths}))
    except (OSError, LockTimeout, YamlError):
        return  # the cache is best effort: the next session asks again


def _get(url: str, headers: Mapping[str, str], timeout: Seconds) -> Any:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"not an HTTP URL: {url}")
    request = urllib.request.Request(url, headers={"Accept": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # the scheme is checked above
        return json.loads(response.read(8 * 1024 * 1024))
