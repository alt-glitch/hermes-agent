"""Endpoint probes, each run at most once per process per (kind, endpoint, model, credential).

A probe's answer, failure included, is memoized for the process: an endpoint that does not publish a
window is not asked again on the next resolution (agent init, the compressor, the tool-schema gate and
the gateway's warm-up all resolve the same model before the first chat request). ``force=True`` asks
again; :func:`forget_probes` drops an endpoint's answers. Concurrent callers of one probe wait for the
request in flight instead of sending their own.

Probes are chosen by server kind. The OpenAI-compatible ``/models`` listing goes first; LM Studio's
native ``/api/v1/models``, Ollama's ``/api/show`` and llama.cpp's ``/props`` are asked only when the
URL or provider (default port, ``ollama.com``, ``provider: lmstudio``) or the listing itself
(``owned_by``) says that server is there. An unreachable host is not asked anything else.
"""

from __future__ import annotations

import enum
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any
from urllib.parse import quote

from providers.endpoint import Endpoint, is_local_url
from providers.metadata import store, transport
from providers.metadata.model_id import ModelId
from providers.metadata.table import host_matches, host_of

logger = logging.getLogger(__name__)

CONTEXT_LENGTH_KEYS = ("context_length", "context_window", "context_size", "max_context_length", "max_position_embeddings",
                       "max_model_len", "max_input_tokens", "max_sequence_length", "max_seq_len", "n_ctx_train", "n_ctx", "ctx_size")
_MAX_COMPLETION_KEYS = ("max_completion_tokens", "max_output_tokens", "max_tokens")
_MODELS_QUERY_BY_HOST = {"nano-gpt.com": {"detailed": "true"}}  # plain /models omits every window there
_ENDPOINT_DISK_TTL_S = 300.0
_OPENROUTER_TTL_S = 3600.0
_MEMO_MAX = 1024


class Probe(enum.StrEnum):
    MODELS = "models"  # OpenAI-compatible GET {base}/models
    LMSTUDIO = "lmstudio"  # GET {root}/api/v1/models (loaded instances carry the runtime window)
    OLLAMA_SHOW = "ollama_show"  # POST {root}/api/show
    LLAMACPP = "llamacpp"  # GET {root}/props (+ router /models launch args)
    ANTHROPIC = "anthropic"  # GET {root}/v1/models?limit=1000 with x-api-key


class ServerKind(enum.StrEnum):
    OLLAMA = "ollama"
    LMSTUDIO = "lm-studio"
    VLLM = "vllm"
    LLAMACPP = "llamacpp"


@dataclass(frozen=True, slots=True)
class Answer:
    ok: bool
    payload: Any = None
    reachable: bool = True  # False after a connect failure: nothing else is sent to that host


_SKIPPED = Answer(False)  # offline: no request, nothing memoized
_memo: dict[tuple, Answer] = {}
_memo_lock = threading.Lock()
_inflight: dict[tuple, threading.Lock] = {}


def probed(key: tuple, fetch: Callable[[], Answer], *, force: bool = False) -> Answer:
    """*fetch*'s answer for *key*, asked at most once per process (unless *force*)."""
    if not force and (hit := _memo.get(key)) is not None:
        return hit
    if transport.is_offline():
        return _SKIPPED
    with _memo_lock:
        lock = _inflight.setdefault(key, threading.Lock())
    with lock:
        if not force and (hit := _memo.get(key)) is not None:
            return hit
        answer = fetch()
        with _memo_lock:
            if len(_memo) >= _MEMO_MAX:
                _memo.pop(next(iter(_memo)), None)
            _memo[key] = answer
            _inflight.pop(key, None)
    return answer


def forget_probes(base_url: str | None = None) -> None:
    """Drop the memoized answers for *base_url*'s host (every host when None)."""
    host = host_of(base_url) if base_url else None
    with _memo_lock:
        for key in [k for k in _memo if host is None or (isinstance(k[1], Endpoint) and k[1].host == host)]:
            _memo.pop(key, None)


def _http_json(method: str, url: str, headers: dict[str, str], *, verify: Any, timeout: Any = 5.0,
               params: dict | None = None, json: Any = None) -> Answer:
    import httpx

    try:
        response = transport.request(method, transport.localhost_to_ipv4(url), headers=headers, params=params,
                                     json=json, timeout=timeout, verify=verify)
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        logger.debug("Metadata probe %s %s: host unreachable (%s)", method, url, type(exc).__name__)
        return Answer(False, None, reachable=False)
    except Exception as exc:  # health: allow BLE001 -- a probe failure is an answer, never an error
        logger.debug("Metadata probe %s %s failed: %s", method, url, exc)
        return Answer(False)
    if response.status_code != 200:
        return Answer(False, response.status_code)
    try:
        return Answer(True, response.json())
    except ValueError:
        return Answer(False, 200)


@dataclass(frozen=True, slots=True)
class _Target:
    """One endpoint as a probe sees it: identity, the credential it sends, and its memo slot."""

    endpoint: Endpoint
    url: str  # the configured spelling (requests go to it; the memo keys on ``endpoint``)
    key: object = field(hash=False, compare=False)
    slot: str = ""

    @classmethod
    def of(cls, base_url: str, api_key: object = "") -> _Target | None:
        url = (base_url or "").strip().rstrip("/")
        endpoint = Endpoint.parse(url)
        if endpoint is None:
            return None
        key = transport.probe_api_key(api_key, url)
        return cls(endpoint, url, key, transport.auth_slot(key, url))

    def headers(self) -> dict[str, str]:
        """Built only when a request is sent: a token source is never minted for a memo hit."""
        return transport.probe_headers(self.key, self.url)

    @property
    def root(self) -> str:
        """The server root: ``/v1``, ``/api/v1`` and ``/api`` suffixes stripped."""
        for suffix in ("/api/v1", "/api", "/v1"):
            if self.url.endswith(suffix):
                return self.url[: -len(suffix)].rstrip("/")
        return self.url

    def key_for(self, kind: Probe, model: str = "") -> tuple:
        return (kind, self.endpoint, model, self.slot)


# ── payload parsing ───────────────────────────────────────────────────────────────────────────────
def _nested_dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for nested in value.values():
            yield from _nested_dicts(nested)
    elif isinstance(value, list):
        for item in value:
            yield from _nested_dicts(item)


def _reasonable_int(value: Any, minimum: int = 1024, maximum: int = 10_000_000) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        result = int(value.strip().replace(",", "") if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return None
    return result if minimum <= result <= maximum else None


def _first_int(payload: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    keyset = {key.lower() for key in keys}
    for mapping in _nested_dicts(payload):
        for key, value in mapping.items():
            if str(key).lower() in keyset and (coerced := _reasonable_int(value)) is not None:
                return coerced
    return None


def positive_int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def context_from_model_payload(payload: Any) -> int | None:
    """Window of one ``/models`` object: top-level window keys, then ``max_tokens`` (Anthropic payloads
    carry ``max_input_tokens`` = window AND ``max_tokens`` = output cap)."""
    if not isinstance(payload, dict):
        return None
    flat = next((c for c in map(_reasonable_int, (payload.get(k) for k in CONTEXT_LENGTH_KEYS)) if c is not None), None)
    return flat if flat is not None else positive_int(payload.get("max_tokens"))


_PRICING_UNIT_DIVISORS = {"per_token": 1, "per_1k_tokens": 1_000, "per_thousand_tokens": 1_000,
                          "per_1m_tokens": 1_000_000, "per_million_tokens": 1_000_000}
_TOKEN_RATE_FIELDS = ("prompt", "completion", "cache_read", "cache_write", "cache_write_1h")
_PRICING_ALIASES = {
    "prompt": ("prompt", "input", "input_cost_per_token", "prompt_token_cost"),
    "completion": ("completion", "output", "output_cost_per_token", "completion_token_cost"),
    "request": ("request", "request_cost"),
    "cache_read": ("cache_read", "cached_prompt", "input_cache_read", "cache_read_cost_per_token"),
    "cache_write": ("cache_write", "cache_creation", "input_cache_write", "cache_write_cost_per_token"),
    "cache_write_1h": ("cache_write_1h", "input_cache_write_1h"),
}


def _per_token(source: dict[str, Any], fields: dict[str, str], scale: Callable[[float], float]) -> dict[str, Any]:
    return {target: str(scale(float(source[key]))) for target, key in fields.items() if source.get(key) is not None}


def _normalize_token_rates(pricing: dict[str, Any], unit: Any) -> dict[str, Any]:
    """Rescale token rates to per-token strings; without a unit, a rate >= $0.001/token is a per-million quote."""
    rates: dict[str, float] = {}
    for key in _TOKEN_RATE_FIELDS:
        try:
            rates[key] = float(pricing[key])
        except (KeyError, TypeError, ValueError):
            continue
    divisor = _PRICING_UNIT_DIVISORS.get(str(unit or "").strip().lower())
    if divisor is None:
        divisor = 1_000_000 if any(v >= 0.001 for v in rates.values()) else 1
    if divisor != 1:
        pricing.update({key: str(value / divisor) for key, value in rates.items()})
    return pricing


def extract_pricing(payload: dict[str, Any]) -> dict[str, Any]:
    """Per-token pricing of one ``/models`` object (Novita, DeepInfra and generic shapes), or {}."""
    novita = {"prompt": "input_token_price_per_m", "completion": "output_token_price_per_m"}
    if any(payload.get(k) is not None for k in novita.values()):
        return _per_token(payload, novita, lambda v: v / 10_000 / 1_000_000)
    metadata = payload.get("metadata")
    deepinfra = metadata.get("pricing") if isinstance(metadata, dict) else None
    deepinfra_fields = {"prompt": "input_tokens", "completion": "output_tokens", "cache_read": "cache_read_tokens"}
    if isinstance(deepinfra, dict) and any(k in deepinfra for k in deepinfra_fields.values()):
        return _per_token(deepinfra, deepinfra_fields, lambda v: v / 1_000_000)
    for mapping in _nested_dicts(payload):
        normalized = {str(key).lower(): value for key, value in mapping.items()}
        pricing = {target: next(normalized[a] for a in aliases if normalized.get(a) not in (None, ""))
                   for target, aliases in _PRICING_ALIASES.items()
                   if any(normalized.get(a) not in (None, "") for a in aliases)}
        if pricing:
            return _normalize_token_rates(pricing, normalized.get("unit"))
    return {}


def _entry(model: dict[str, Any], model_id: str, context_length: int | None) -> dict[str, Any]:
    owner = model.get("owned_by")
    optional = (("context_length", context_length), ("max_completion_tokens", _first_int(model, _MAX_COMPLETION_KEYS)),
                ("pricing", extract_pricing(model) or None),
                ("owned_by", owner.strip().lower() if isinstance(owner, str) else None))
    return {"name": model.get("name", model_id), **{k: v for k, v in optional if v is not None}}


def _add_aliases(entries: dict[str, dict[str, Any]], model_id: str, entry: dict[str, Any]) -> None:
    entries[model_id] = entry
    if "/" in model_id:
        entries.setdefault(model_id.split("/", 1)[1], entry)


@dataclass(frozen=True, slots=True)
class Listing:
    """A parsed ``/models`` answer: entries by id (``vendor/x`` also as ``x``) and the ``owned_by`` values."""

    entries: dict[str, dict[str, Any]] = field(hash=False)
    owners: frozenset[str] = frozenset()
    ids: tuple[str, ...] = ()

    @classmethod
    def of_entries(cls, entries: dict[str, dict[str, Any]]) -> Listing:
        """A listing rebuilt from its stored entries (the disk memo keeps only those)."""
        owners = {owner for entry in entries.values() if isinstance(owner := entry.get("owned_by"), str)}
        return cls(entries, frozenset(owners), tuple(entries))


def _parse_listing(payload: dict[str, Any]) -> Listing:
    entries: dict[str, dict[str, Any]] = {}
    owners, ids = set(), []
    for model in payload.get("data", []) if isinstance(payload.get("data"), list) else []:
        model_id = model.get("id") if isinstance(model, dict) else None
        if not model_id:
            continue
        ids.append(str(model_id))
        if isinstance(model.get("owned_by"), str):
            owners.add(model["owned_by"].strip().lower())
        _add_aliases(entries, model_id, _entry(model, model_id, _first_int(model, CONTEXT_LENGTH_KEYS)))
    return Listing(entries, frozenset(owners), tuple(ids))


def _parse_lmstudio(payload: dict[str, Any]) -> Listing:
    entries: dict[str, dict[str, Any]] = {}
    for model in payload.get("models", []) if isinstance(payload.get("models"), list) else []:
        model_id = (model.get("key") or model.get("id")) if isinstance(model, dict) else None
        if not model_id:
            continue
        entry = _entry(model, model_id, _lmstudio_loaded(model))
        _add_aliases(entries, model_id, entry)
        if isinstance(alt := model.get("id"), str) and alt and alt != model_id:
            _add_aliases(entries, alt, entry)
    return Listing(entries, frozenset({"organization_owner"}))


def _lmstudio_loaded(model: dict[str, Any]) -> int | None:
    """The first loaded instance's context (the runtime window), else None."""
    for inst in model.get("loaded_instances", []) or []:
        cfg = inst.get("config", {}) if isinstance(inst, dict) else None
        if isinstance(cfg, dict) and (ctx := positive_int(cfg.get("context_length"))):
            return ctx
    return None


# ── server kind ───────────────────────────────────────────────────────────────────────────────────
_KIND_BY_PROVIDER = {"ollama": ServerKind.OLLAMA, "ollama-cloud": ServerKind.OLLAMA, "lmstudio": ServerKind.LMSTUDIO}
_KIND_BY_PORT = {11434: ServerKind.OLLAMA, 1234: ServerKind.LMSTUDIO}
_KIND_BY_OWNER = {"organization_owner": ServerKind.LMSTUDIO, "llamacpp": ServerKind.LLAMACPP,
                  "vllm": ServerKind.VLLM, "library": ServerKind.OLLAMA}


def kind_hint(base_url: str, provider: str = "") -> ServerKind | None:
    """The server kind the provider or URL alone names (no request)."""
    if kind := _KIND_BY_PROVIDER.get((provider or "").strip().lower()):
        return kind
    endpoint = Endpoint.parse((base_url or "").strip())
    if endpoint is None:
        return None
    if host_matches(endpoint.url, "ollama.com"):
        return ServerKind.OLLAMA
    if endpoint.path.endswith("/api/v1"):
        return ServerKind.LMSTUDIO
    return _KIND_BY_PORT.get(endpoint.port) if endpoint.is_local() else None


def kind_from_listing(listing: Listing | None) -> ServerKind | None:
    """The server kind a ``/models`` answer names: its ``owned_by`` values, or Ollama's ``name:tag`` ids."""
    if listing is None:
        return None
    for owner, kind in _KIND_BY_OWNER.items():
        if owner in listing.owners:
            return kind
    return ServerKind.OLLAMA if listing.ids and all(":" in i for i in listing.ids) else None


# ── the probes ─────────────────────────────────────────────────────────────────────────────────────
def models_listing(base_url: str, api_key: object = "", *, force: bool = False) -> tuple[Listing | None, bool]:
    """``(listing or None, reachable)`` for *base_url*'s OpenAI-compatible ``/models``."""
    target = _Target.of(base_url, api_key)
    if target is None:
        return None, True
    local = is_local_url(target.url)
    disk_key = target.endpoint.url if not target.slot else (
        None if target.slot.startswith("minted:") else f"{target.endpoint.url} [{target.slot}]")

    def fetch() -> Answer:
        path = store.cache_file("endpoint_model_metadata.json")
        if not local and not force and disk_key is not None:
            memo = store.ttl_get(path, disk_key, _ENDPOINT_DISK_TTL_S, ts_key="at", value_key="models")
            if isinstance(memo, dict):
                return Answer(True, Listing.of_entries(memo))
        verify, headers = transport.resolve_verify(target.url), target.headers()
        alternate = target.url[:-3].rstrip("/") if target.url.endswith("/v1") else target.url + "/v1"
        answer = Answer(False)
        for candidate in dict.fromkeys((target.url, alternate)):
            answer = _http_json("GET", candidate + "/models", headers, verify=verify, timeout=(5, 10),
                                params=_MODELS_QUERY_BY_HOST.get(target.endpoint.host))
            if answer.ok or not answer.reachable or answer.payload in (401, 403):
                break
        if not answer.ok or not isinstance(answer.payload, dict):
            return Answer(False, None, answer.reachable)
        listing = _parse_listing(answer.payload)
        if listing.entries and not local and disk_key is not None:
            store.ttl_put(path, disk_key, listing.entries, _ENDPOINT_DISK_TTL_S, ts_key="at", value_key="models")
        return Answer(True, listing)

    answer = probed(target.key_for(Probe.MODELS), fetch, force=force)
    return (answer.payload if answer.ok else None), answer.reachable


def lmstudio_listing(base_url: str, api_key: object = "", *, force: bool = False) -> Listing | None:
    target = _Target.of(base_url, api_key)
    if target is None:
        return None
    answer = probed(target.key_for(Probe.LMSTUDIO), lambda: _parsed(
        _http_json("GET", target.root + "/api/v1/models", target.headers(),
                   verify=transport.resolve_verify(target.url), timeout=(5, 10)), _parse_lmstudio), force=force)
    return answer.payload if answer.ok else None


def _parsed(answer: Answer, parse: Callable[[dict], Listing]) -> Answer:
    return Answer(True, parse(answer.payload)) if answer.ok and isinstance(answer.payload, dict) else Answer(False, None, answer.reachable)


def ollama_show(base_url: str, model: str, api_key: object = "") -> dict[str, Any] | None:
    """Ollama's ``/api/show`` payload for *model* at *base_url*'s server, or None."""
    target = _Target.of(base_url, api_key)
    if target is None or not model:
        return None
    answer = probed(target.key_for(Probe.OLLAMA_SHOW, model), lambda: _http_json(
        "POST", target.root + "/api/show", target.headers(), verify=transport.resolve_verify(target.url),
        json={"name": model}))
    return answer.payload if answer.ok and isinstance(answer.payload, dict) else None


def ollama_context(data: dict[str, Any], *, gguf_first: bool, minimum: int | None = None) -> int | None:
    """``parameters.num_ctx`` is the RUNTIME window (Modelfile), ``model_info.*.context_length`` the GGUF
    training max. Local users control num_ctx (prefer it); hosted operators may cap it (GGUF first)."""
    def num_ctx():
        for line in str(data.get("parameters", "")).split("\n"):
            parts = line.strip().split()
            if "num_ctx" in line and len(parts) >= 2 and parts[-1].isdigit():
                yield int(parts[-1])

    def gguf():
        info = data.get("model_info")
        for key, value in (info.items() if isinstance(info, dict) else ()):
            if "context_length" in key and isinstance(value, (int, float)):
                yield int(value)

    for reader in ((gguf, num_ctx) if gguf_first else (num_ctx, gguf)):
        for ctx in reader():
            if minimum is None or ctx >= minimum:
                return ctx
    return None


def llamacpp_context(model: str, base_url: str, api_key: object = "") -> int | None:
    """llama.cpp's RUNTIME n_ctx: ``/props`` for a loaded model (``autoload=false``: a probe must not load
    or keep alive a model), else the ``--ctx-size`` the router will launch it with."""
    target = _Target.of(base_url, api_key)
    if target is None:
        return None

    def fetch() -> Answer:
        verify, headers = transport.resolve_verify(target.url), target.headers()
        for path in (f"/props?model={quote(model)}&autoload=false", "/props"):
            answer = _http_json("GET", target.root + path, headers, verify=verify)
            if not answer.reachable:
                return answer
            settings = answer.payload.get("default_generation_settings") if answer.ok and isinstance(answer.payload, dict) else None
            if isinstance(settings, dict) and (n_ctx := positive_int(settings.get("n_ctx"))):
                return Answer(True, n_ctx)
        listing = _http_json("GET", target.root + "/models", headers, verify=verify)
        rows = listing.payload.get("data") if listing.ok and isinstance(listing.payload, dict) else None
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and model_id_matches(str(row.get("id", "")), model):
                status = row.get("status") if isinstance(row.get("status"), dict) else {}
                args = [str(a) for a in status.get("args") or []] if isinstance(status.get("args"), list) else []
                for flag, value in pairwise(args):
                    if flag in ("--ctx-size", "-c") and value.isdigit() and int(value) > 0:
                        return Answer(True, int(value))
        return Answer(False)

    answer = probed(target.key_for(Probe.LLAMACPP, model), fetch)
    return answer.payload if answer.ok else None


def anthropic_context(model: str, base_url: str, api_key: Any) -> int | None:
    """``max_input_tokens`` from Anthropic ``/v1/models``, asked with ``x-api-key``. OAuth-shaped tokens
    (sent as bearer tokens, 401 here) and ``key_cmd`` callables are never sent."""
    from agent.anthropic_credentials import _is_oauth_token

    endpoint = Endpoint.parse(base_url)
    if endpoint is None or not api_key or not isinstance(api_key, str) or _is_oauth_token(api_key):
        return None
    root = endpoint.url.removesuffix("/v1")
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    answer = probed((Probe.ANTHROPIC, endpoint, "", transport.fingerprint(api_key)), lambda: _http_json(
        "GET", root + "/v1/models?limit=1000", headers, verify=transport.resolve_verify(base_url), timeout=(5, 10)))
    rows = answer.payload.get("data") if answer.ok and isinstance(answer.payload, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("id") == model and (ctx := positive_int(row.get("max_input_tokens"))):
            return ctx
    return None


def model_id_matches(candidate: str, model: str) -> bool:
    """Exact, or ``publisher/slug`` (LM Studio native ids) whose slug equals the configured name."""
    return candidate == model or ("/" in candidate and candidate.rsplit("/", 1)[1] == model)


def listing_context(listing: Listing | None, model: str) -> int | None:
    """*model*'s window in a listing: its own row, the only row, or a row whose id contains the model's
    tokens (or is contained in them) as one run."""
    if not listing or not listing.entries:
        return None
    entries = listing.entries
    matched = entries.get(model)
    if matched is None and len(entries) == 1:
        matched = next(iter(entries.values()))
    elif matched is None and model:
        want = ModelId.parse(model).tokens
        matched = next((entry for key, entry in entries.items()
                        if _token_run(want, ModelId.parse(key).tokens) or _token_run(ModelId.parse(key).tokens, want)), None)
    ctx = matched.get("context_length") if matched else None
    return ctx if isinstance(ctx, int) else None


def _token_run(needle: tuple, haystack: tuple) -> bool:
    texts = [t for _, t in needle]
    hay = [t for _, t in haystack]
    return bool(texts) and any(hay[i:i + len(texts)] == texts for i in range(len(hay) - len(texts) + 1))


def endpoint_listing(base_url: str, api_key: object = "", *, provider: str = "", force: bool = False) -> Listing | None:
    """The catalog *base_url* publishes: LM Studio's native list when the URL or provider names LM
    Studio, else the OpenAI-compatible listing."""
    if kind_hint(base_url, provider) is ServerKind.LMSTUDIO:
        return lmstudio_listing(base_url, api_key, force=force)
    return models_listing(base_url, api_key, force=force)[0]


def server_kind(base_url: str, api_key: object = "", provider: str = "") -> ServerKind | None:
    """The kind of server at *base_url*: from the provider or URL, else from its ``/models`` answer. The
    kind is a fact about the server, not the credential, so a listing any credential already fetched
    this process answers it without a request."""
    hint = kind_hint(base_url, provider)
    if hint is ServerKind.LMSTUDIO:
        return hint if lmstudio_listing(base_url, api_key) is not None else None
    endpoint = Endpoint.parse((base_url or "").strip().rstrip("/"))
    known = next((answer for key, answer in list(_memo.items())
                  if key[0] is Probe.MODELS and key[1] == endpoint and answer.ok), None)
    if known is not None:
        return kind_from_listing(known.payload) or hint
    listing, reachable = models_listing(base_url, api_key)
    return (kind_from_listing(listing) or hint) if reachable else None


def server_context(model: str, base_url: str, api_key: object = "", provider: str = "") -> tuple[int | None, bool]:
    """``(window, from_typed_probe)`` the server at *base_url* reports for *model*: the probe its kind
    answers (``True``: LM Studio's loaded instance, Ollama's num_ctx / GGUF max, llama.cpp's n_ctx),
    else its ``/models`` row (``False``)."""
    hint = kind_hint(base_url, provider)
    listing, reachable = (None, True) if hint is ServerKind.LMSTUDIO else models_listing(base_url, api_key)
    if not reachable:
        return None, False
    reader = _TYPED_CONTEXT.get(kind_from_listing(listing) or hint)
    if reader is not None and (ctx := reader(model, base_url, api_key)):
        return ctx, True
    return listing_context(listing, model), False


def _ollama_model_context(model: str, base_url: str, api_key: object) -> int | None:
    data = ollama_show(base_url, model, api_key)
    local = is_local_url(base_url)
    return ollama_context(data, gguf_first=not local, minimum=None if local else 1024) if data else None


def _lmstudio_context(model: str, base_url: str, api_key: object) -> int | None:
    return _lmstudio_model_context(lmstudio_listing(base_url, api_key), model)


_TYPED_CONTEXT: dict[ServerKind | None, Callable[[str, str, object], int | None]] = {
    ServerKind.LMSTUDIO: _lmstudio_context, ServerKind.OLLAMA: _ollama_model_context, ServerKind.LLAMACPP: llamacpp_context,
}


def _lmstudio_model_context(listing: Listing | None, model: str) -> int | None:
    if listing is None:
        return None
    entry = next((e for key, e in listing.entries.items() if model_id_matches(key, model)), None)
    return positive_int(entry.get("context_length")) if entry else None


# ── OpenRouter catalog (global; refreshed hourly, a failed fetch is not retried this process) ───────
_openrouter: dict[str, Any] = {"data": {}, "at": 0.0, "failed": False}
_openrouter_lock = threading.Lock()


def fetch_model_metadata(force_refresh: bool = False) -> dict[str, dict[str, Any]]:
    """The OpenRouter catalog by model id (and canonical slug): memory, then a fresh disk copy, then one
    fetch; a failed fetch serves any stale copy and is not retried this process unless forced."""
    with _openrouter_lock:
        now = time.time()
        held, age = _openrouter["data"], now - _openrouter["at"]
        if not force_refresh and held and age < _OPENROUTER_TTL_S:
            return held
        if not force_refresh and not held:
            disk_age = store.openrouter_disk_age()
            if disk_age is not None and (disk_age < _OPENROUTER_TTL_S or transport.is_offline() or _openrouter["failed"]):
                if disk := store.load_openrouter_disk_cache():
                    _openrouter.update(data=disk, at=now - disk_age)
                    return disk
        if transport.is_offline() or (_openrouter["failed"] and not force_refresh):
            return held
        catalog = _fetch_openrouter()
        if catalog is None:
            _openrouter["failed"] = True
            if not held:
                held = store.load_openrouter_disk_cache()
                _openrouter.update(data=held, at=now - min(store.openrouter_disk_age() or 0.0, _OPENROUTER_TTL_S))
            return held
        _openrouter.update(data=catalog, at=now, failed=False)
        store.write_json(store.openrouter_cache_path(), catalog)
        return catalog


def _fetch_openrouter() -> dict[str, dict[str, Any]] | None:
    from hermes_constants import OPENROUTER_MODELS_URL

    # (connect, read): a flat timeout blocks per retry stage through proxies that 403 CONNECT (#46620).
    answer = _http_json("GET", OPENROUTER_MODELS_URL, {}, verify=transport.resolve_verify(), timeout=(5, 10))
    if not answer.ok or not isinstance(answer.payload, dict):
        logger.warning("Failed to fetch model metadata from OpenRouter")
        return None
    catalog: dict[str, dict[str, Any]] = {}
    for model in answer.payload.get("data", []):
        if not isinstance(model, dict):
            continue
        model_id = model.get("id", "")
        top = model.get("top_provider") if isinstance(model.get("top_provider"), dict) else {}
        entry = {"context_length": model.get("context_length", 128000),
                 "max_completion_tokens": top.get("max_completion_tokens", 4096),
                 "name": model.get("name", model_id), "pricing": model.get("pricing", {})}
        canonical = model.get("canonical_slug", "")
        for alias in ((model_id, canonical) if canonical and canonical != model_id else (model_id,)):
            _add_aliases(catalog, alias, entry)
    logger.debug("Fetched metadata for %s models from OpenRouter", len(catalog))
    return catalog


def fetch_endpoint_model_metadata(base_url: str, api_key: object = "", force_refresh: bool = False) -> dict[str, dict[str, Any]]:
    """Model metadata (name, context_length, max_completion_tokens, pricing) an endpoint's ``/models``
    publishes, by id; {} for OpenRouter (use :func:`fetch_model_metadata`), for anything that is not a
    URL (pricing passes whatever route it was handed), or when it publishes none."""
    if not isinstance(base_url, str) or not base_url.strip() or host_matches(base_url, "openrouter.ai"):
        return {}
    listing = endpoint_listing(base_url, api_key, force=force_refresh)
    return dict(listing.entries) if listing else {}
