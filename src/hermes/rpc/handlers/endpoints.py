"""Create, edit, activate and remove the serving profile's named endpoints.

IDs read from config are literal YAML keys. In particular, a dot in a host name is not a
configuration path separator. New keys belong in .env, never in a list result or in config.yaml.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.core.config import layers
from hermes.core.config.env import UNWRITABLE
from hermes.core.config.secret_refs import endpoint_key_env, provider_key_env
from hermes.core.endpoint import Endpoint
from hermes.core.fs import CorruptFile, FileLock, LockTimeout, atomic_write
from hermes.core.scalars import parse_bool
from hermes.model.credentials.store import AuthStore
from hermes.model.custom_endpoints import aliases, slug
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services

type Entry = dict[str, object]
type Mutation = m.SaveEndpoint | m.EndpointRef
_ADDRESS = ("api", "url", "base_url", "baseUrl")
_CREDENTIAL = ("key_env", "api_key_env", "api_key", "key_cmd", "keyEnv", "apiKeyEnv", "apiKey")
_HEADERS = ("headers", "extra_headers", "default_headers")
_MIRROR = (*_CREDENTIAL, *_HEADERS, "base_url", "api_mode", "context_length")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.ENDPOINTS_LIST)(list_endpoints)
    handlers.add(m.ENDPOINTS_SAVE)(save)
    handlers.add(m.ENDPOINTS_REMOVE)(remove)
    handlers.add(m.ENDPOINTS_ACTIVATE)(activate)


def _id(raw: str) -> str:
    return re.sub("[^a-zA-Z0-9_-]+", "-", raw.strip()).strip("-_").lower() or "custom"


def _legacy_env_name(key: str) -> str:
    slug = re.sub("[^A-Z0-9]+", "_", key.upper()).strip("_")
    return f"HERMES_CUSTOM_{slug}_API_KEY" if slug else "HERMES_CUSTOM_API_KEY"


def _text(entry: Mapping[str, object], *names: str) -> str:
    return next((str(entry[name]).strip() for name in names if entry.get(name)), "")


def _map(value: object) -> Entry:
    return value if isinstance(value, dict) else {}


def _models(entry: Entry) -> tuple[str, ...]:
    listed = entry.get("models")
    names = [_text(entry, "model", "default_model", "default")]
    if isinstance(listed, dict | list):
        names.extend(str(key).strip() for key in listed)
    return tuple(dict.fromkeys(name for name in names if name))


def _endpoint(raw: str) -> Endpoint:
    try:
        parsed = Endpoint.parse(raw)
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.base_url") from None
    if parsed.scheme not in ("http", "https") or parsed.userinfo or parsed.query:
        raise Fail("invalid_params", "Use an HTTP or HTTPS URL without credentials or a query.", path="$.base_url")
    return parsed


@dataclass(frozen=True, slots=True)
class Record:
    key: str
    path: tuple[str, ...]
    entry: Entry
    active: bool

    @property
    def url(self) -> str:
        return _text(self.entry, *_ADDRESS)

    def describe(self, main: Entry) -> m.CustomEndpoint:
        entry = self.entry
        models = _models(entry)
        model = models[0] if models else ""
        specific = _map(_map(entry.get("models")).get(model))
        context = specific.get("context_length", entry.get("context_length"))
        if self.active and model == main.get("default"):
            context = main.get("context_length", context)
        try:
            url = _endpoint(self.url).url
        except Fail:
            url = ""  # Never copy an embedded credential into the renderer.
        return m.CustomEndpoint(
            id=self.key, name=_text(entry, "name") or self.key, base_url=url, model=model, models=models,
            context_length=context if isinstance(context, int) and context > 0 else None,
            api_mode=_text(entry, "api_mode", "transport"),
            discover_models=parse_bool(entry.get("discover_models"), True),
            active=self.active, has_key=bool(_text(entry, *_CREDENTIAL)))


def _model(config: Mapping[str, object]) -> Entry:
    return _map(layers.canonical_model(dict(config)).get("model"))


def named_entries(config: Mapping[str, object]) -> Iterator[tuple[str, tuple[str, str], Entry]]:
    """The picker and editor must agree on names. Keep literal keys, list indexes and raw
    fields for the writer, without applying defaults to a user-owned provider block.
    """
    for key, value in _map(layers.get(config, "providers")).items():
        if isinstance(value, dict):
            yield str(key), ("providers", str(key)), value
    legacy = layers.get(config, "custom_providers")
    for index, item in enumerate(legacy if isinstance(legacy, list) else []):
        entry = _map(item)
        if name := _text(entry, "name"):
            yield name, ("custom_providers", str(index)), entry


def _records(config: Mapping[str, object]) -> dict[str, Record]:
    model = _model(config)
    provider = slug(_text(model, "provider"))
    found: dict[str, Record] = {}
    for name, path, entry in named_entries(config):
        address = _text(entry, *_ADDRESS)
        if not address:
            continue
        if path[0] == "providers":
            active = provider in aliases(_text(entry, "name"), name)
            found[name] = Record(name, path, entry, active)
        else:
            active = (provider in aliases(name) or
                      (provider == "custom" and _text(model, "base_url").rstrip("/") == address.rstrip("/")))
            key = _id(name)
            found.setdefault(key, Record(key, path, entry, active))
    if provider == "custom" and _text(model, "base_url") and not any(record.active for record in found.values()):
        found.setdefault("custom", Record("custom", ("model",), model, True))
    return found


def _revision(home: Home, snapshot: config_files.Snapshot) -> str:
    """A CLI rotation can change only .env. Include its file version, never a hash of the key."""
    try:
        info = config_files.store(home).env_path.stat()
    except FileNotFoundError:
        return snapshot.revision
    return config_files.revision_of(f"{snapshot.revision}:{info.st_ino}:{info.st_mtime_ns}:{info.st_size}")


def _describe(home: Home, snapshot: config_files.Snapshot) -> m.EndpointList:
    main = _model(snapshot.user)
    return m.EndpointList(revision=_revision(home, snapshot),
                          endpoints=tuple(row.describe(main) for row in _records(snapshot.user).values()))


def list_endpoints(call: Call[Services], params: m.Empty) -> m.EndpointList:
    home = call.services.home
    return _describe(home, config_files.read(home))


def _find(doc: Document, key: str) -> Record:
    record = _records(doc.data).get(key)
    if record is None:
        raise Fail("not_found", "Custom endpoint not found.", path="$.id")
    return record


def clear_model_route(doc: Document, *, clear_context: bool) -> None:
    """Remove every mirror of the previous provider before the next route is resolved.

    Canonicalization brings legacy root addresses back under model; a surviving
    address or credential header there takes precedence over a named endpoint.
    """
    for name in ("provider", "base_url", "api_base"):
        doc.delete((name,))
    for name in ("provider", *_ADDRESS, "api_base", "api_mode", "apiMode", "transport", *_CREDENTIAL, *_HEADERS):
        doc.delete(("model", name))
    if clear_context:
        doc.delete(("context_length",))
        doc.delete(("model", "context_length"))


def _select(doc: Document, key: str, entry: Entry) -> None:
    models = _models(entry)
    if not models:
        raise Fail("invalid_params", "Choose a default model first.", path="$.model")
    clear_model_route(doc, clear_context=True)
    doc.set(("model", "provider"), "custom:" + slug(key).removeprefix("custom:"))
    doc.set(("model", "default"), models[0])
    if entry.get("context_length"):
        doc.set(("model", "context_length"), entry["context_length"])


def _used(value: object, name: str) -> bool:
    if isinstance(value, Mapping):
        return any(_used(v, name) for v in value.values())
    if isinstance(value, list):
        return any(_used(v, name) for v in value)
    return isinstance(value, str) and (value == name or name in layers.refs(value))


def _bind_pool(home: Home, record: Record, *, changing: bool) -> None:
    """Bind older, unaddressed pool rows before moving an endpoint or freeing its name."""
    names = {"custom:" + slug(name).removeprefix("custom:")
             for name in (record.key, _text(record.entry, "name")) if name}
    store = AuthStore.at(home.path)
    snapshot = store.read()
    if snapshot.corrupt:
        raise Fail("conflict", "Restore auth.json before changing the endpoint address.")
    rows = [row for name in names for row in snapshot.rows(name) if row.secret]
    if rows and changing:
        raise Fail("conflict", "Set a new key or clear the old one before changing the endpoint address.")
    unbound = {row.provider for row in rows if not row.base_url}
    if not unbound:
        return
    if unbound.intersection(snapshot.lent.pools):
        raise Fail("conflict", "Update the inherited credentials in the default profile before moving this endpoint.")

    def bind(document: Entry) -> None:
        pools = _map(document.get("credential_pool"))
        for name in unbound:
            entries = pools.get(name, [])
            if not isinstance(entries, list):
                raise Fail("conflict", "Restore the credential pool before changing the endpoint address.")
            for row in entries:
                if isinstance(row, dict) and not row.get("base_url"):
                    row["base_url"] = record.url

    AuthStore(store.path).transact(bind)


def _managed_key(record: Record | None) -> str | None:
    """Only retire or overwrite names generated for this provider. User-chosen variables stay intact."""
    if not record:
        return None
    candidates = [provider_key_env(record.key), _legacy_env_name(record.key)]
    with suppress(Fail):  # Malformed entries can still be removed.
        candidates.append(endpoint_key_env(_endpoint(record.url).url))
    return next((name for name in candidates
                 if any(_used(record.entry.get(field), name) for field in _CREDENTIAL)), None)


def _save(home: Home, doc: Document, params: m.SaveEndpoint) -> tuple[str, str] | None:
    name, model = params.name.strip(), params.model.strip()
    if not name or not model:
        raise Fail("invalid_params", "Provide an endpoint name and model.")
    if isinstance(params.context_length, int) and params.context_length < 0:
        raise Fail("invalid_params", "Context must be a positive number.", path="$.context_length")
    url = _endpoint(params.base_url)
    key = params.id if params.editing else _id(params.id or name)
    before = _find(doc, key) if params.editing else None
    if not before and (key in _records(doc.data) or key in _map(doc.get(("providers",)))):
        raise Fail("conflict", "A provider with this ID already exists. Edit it or choose another ID.")
    entry = dict(before.entry) if before and before.path != ("model",) else {}
    if before and before.path == ("model",):
        entry = {k: v for k, v in before.entry.items() if k in _MIRROR}
    submitted = params.api_key.strip() if params.api_key is not None else None
    if submitted and (UNWRITABLE.search(submitted) or layers.is_reference(submitted) or "••••" in submitted):
        raise Fail("invalid_params", "Enter the new API key itself.", path="$.api_key")
    moving = before and any(_endpoint(str(before.entry[field])).origin != url.origin
                            for field in _ADDRESS if before.entry.get(field))
    if before and moving:
        if submitted is None and _text(entry, *_CREDENTIAL, *_HEADERS):
            raise Fail("conflict", "Set a new key or clear the old one before changing the endpoint address.")
        _bind_pool(home, before, changing=submitted is None)
        for field in _HEADERS:
            entry.pop(field, None)
    for field in (*_ADDRESS, "api_mode", "transport"):
        entry.pop(field, None)
    entry.update(name=name, model=model, base_url=url.url, discover_models=params.discover_models)
    if "default_model" in entry:
        entry["default_model"] = model
    if params.api_mode:
        entry["api_mode"] = params.api_mode
    models = dict(_map(entry.get("models")))
    for candidate in (*_models(entry), *params.models):
        if candidate.strip():
            models.setdefault(candidate.strip(), {})
    selected = dict(_map(models.get(model)))
    if params.context_length != "keep":
        for level in (entry, selected):
            if params.context_length:
                level["context_length"] = params.context_length
            else:
                level.pop("context_length", None)
    models[model] = selected
    entry["models"] = models
    env_name = _managed_key(before) or provider_key_env(key)
    if moving:
        # Stage a new origin under a different name. Even a process exit between
        # the two file replacements cannot make the old URL read the new key.
        env_name = endpoint_key_env(url.url)
    if submitted is not None:
        for field in _CREDENTIAL:
            entry.pop(field, None)
    if before and before.path[0] == "custom_providers":
        doc.delete(before.path)
    if params.make_default or (before and before.active):
        main = _model(doc.data)
        unchanged = before and before.active and main.get("default") == model and params.context_length == "keep"
        previous = main.get("context_length")
        _select(doc, key, entry)
        if unchanged:
            if previous is None:
                doc.delete(("model", "context_length"))
            else:
                doc.set(("model", "context_length"), previous)
    target = ("providers", key)
    doc.set(target, entry)
    if submitted:
        if _used(doc.data, env_name):
            raise Fail("conflict", "Another setting uses that credential name. Choose a different provider ID.")
        store = config_files.store(home)
        # After an abrupt exit a staged, unreferenced key may already be present.
        # Only the same submitted value can resume that operation.
        if env_name in config_files.environ(home) and not (
            env_name == _managed_key(before) or store.env().get(env_name) == submitted
        ):
            raise Fail("conflict", "A credential with this ID already exists. Choose another provider ID.")
        doc.set((*target, "key_env"), env_name)
        return env_name, submitted
    return None


def _publish(call: Call[Services], params: Mutation,
             change: Callable[[Document], tuple[str, str] | None]) -> m.EndpointList:
    home = call.services.home
    store = config_files.store(home)
    staged: bytes | None = None
    original: bytes | None = None

    def prepare(doc: Document) -> None:
        nonlocal staged, original
        pending = change(doc)
        if pending:
            original = store.env_path.read_bytes() if store.env_path.exists() else None
            store.set_secret(*pending)
            staged = store.env_path.read_bytes()

    try:
        # Use the same lock order as ConfigStore. Retire an old key only after
        # the new route is durable. Restore staged bytes if publication fails.
        with FileLock.beside(store.config_path), FileLock.beside(store.env_path):
            current = config_files.read(home)
            if params.revision != _revision(home, current):
                raise Fail("conflict", "Settings changed. Reload the endpoint before saving.")
            previous = _managed_key(_records(current.user).get(params.id))
            try:
                snapshot = config_files.write(home, prepare, revision=current.revision)
                if previous and not _used(snapshot.user, previous):
                    store.delete_secret(previous)
            except (Fail, OSError, CorruptFile, LockTimeout):
                # A failed directory sync or old-key cleanup can follow a successful
                # atomic replace. Never roll back the key the published route reads.
                published = config_files.read(home)
                if published.revision != current.revision:
                    config_files.changed(call.services, "providers", "custom_providers", "model")
                    detail = "The endpoint changed but the save did not finish. Reload to verify it."
                    if previous and not _used(published.user, previous):
                        detail += f" Check Keys for the previous credential {previous}."
                    raise Fail("conflict", detail) from None
                if staged is not None and staged != original and store.env_path.read_bytes() == staged:
                    if original is None:
                        store.env_path.resolve().unlink()
                    else:
                        atomic_write(store.env_path, original)
                raise
            result = _describe(home, snapshot)
    except (OSError, CorruptFile, LockTimeout):
        raise Fail("conflict", "Unable to update the endpoint's credentials. Check this profile and retry.") from None
    config_files.changed(call.services, "providers", "custom_providers", "model")
    return result


def save(call: Call[Services], params: m.SaveEndpoint) -> m.EndpointList:
    return _publish(call, params, lambda doc: _save(call.services.home, doc, params))


def remove(call: Call[Services], params: m.EndpointRef) -> m.EndpointList:
    def change(doc: Document) -> None:
        record = _find(doc, params.id)
        _bind_pool(call.services.home, record, changing=False)
        if record.path != ("model",):
            doc.delete(record.path)
        if record.active:
            clear_model_route(doc, clear_context=True)
    return _publish(call, params, change)


def activate(call: Call[Services], params: m.EndpointRef) -> m.EndpointList:
    def change(doc: Document) -> None:
        record = _find(doc, params.id)
        _endpoint(record.url)
        if record.path == ("model",):
            return
        key = _text(record.entry, "name") if record.path[0] == "custom_providers" else record.key
        _select(doc, key, record.entry)
    return _publish(call, params, change)
