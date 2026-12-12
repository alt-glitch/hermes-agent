"""Settings: the model catalog and default, config values and schema, credentials, profiles.

Config and credentials go through `hermes.core.config` (`ConfigStore`: one locked
read-modify-write per change, literal secrets moved to `.env`); profiles through
`hermes.core.home.ProfileStore`, the only code that creates, deletes or renames a profile home.
One server serves one profile (`services.home`); `profiles.*` manage the others of its root.
"""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.config import layers, schema
from hermes.core.config.env import NAME, UNWRITABLE, write_denied
from hermes.core.fs import LockTimeout
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.gateway_state import read as read_gateway
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.transport.codec import Json
from hermes.rpc.types import ConfigField, Credential, ModelChoice, ModelEntry, Profile, ProviderEntry, SecretEntry

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home, ProfileId, ProfileStore
    from hermes.rpc.assembly import Services

_KINDS: Mapping[schema.Kind, Any] = {
    schema.Kind.TEXT: "string", schema.Kind.STR: "string", schema.Kind.INT: "integer", schema.Kind.FLOAT: "number",
    schema.Kind.BOOL: "boolean", schema.Kind.LIST: "list", schema.Kind.MAP: "mapping", schema.Kind.ANY: "any"}
_ACCEPTS: Mapping[schema.Kind, tuple[type, ...]] = {
    schema.Kind.TEXT: (str,), schema.Kind.STR: (str,), schema.Kind.INT: (int,), schema.Kind.FLOAT: (int, float),
    schema.Kind.BOOL: (bool,), schema.Kind.LIST: (list,), schema.Kind.MAP: (dict,)}
# The keys this build's provider resolver reads (`hermes.model.resolve`).
_PROVIDER_KEYS = ("OPENAI_API_KEY", "OPENROUTER_API_KEY")
# Endpoint settings that belong to the provider being left (`hermes model` clears them too).
_ENDPOINT_LEAVES = ("base_url", "api_key", "api_mode")
_PROFILE_DIRS = ("memories", "sessions", "skills", "skins", "logs", "plans", "workspace", "cron", "home")
_PLACEHOLDER_ENV = ("# Per-profile secrets for this Hermes profile.\n"
                    "# API keys and tokens set here override the shell environment.\n"
                    "# Behavioral settings belong in config.yaml, not here.\n")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.MODELS_LIST)(models_list)
    handlers.add(m.MODELS_SET_DEFAULT)(models_set_default)
    handlers.add(m.CONFIG_GET)(config_get)
    handlers.add(m.CONFIG_SET)(config_set)
    handlers.add(m.CONFIG_SCHEMA)(config_schema)
    handlers.add(m.SECRETS_LIST)(secrets_list)
    handlers.add(m.SECRETS_SET)(secrets_set)
    handlers.add(m.PROFILES_LIST)(profiles_list)
    handlers.add(m.PROFILES_CREATE)(profiles_create)
    handlers.add(m.PROFILES_DELETE)(profiles_delete)
    handlers.add(m.PROFILES_RENAME)(profiles_rename)
    handlers.add(m.PROFILES_ACTIVATE)(profiles_activate)


# Models.


def models_list(call: Call[Services], params: m.Empty) -> m.ModelCatalog:
    return _catalog(call.services.home, config_files.read(call.services.home).merged)


def models_set_default(call: Call[Services], params: m.SetDefaultModel) -> m.ModelCatalog:
    choice = params.choice
    home = call.services.home
    if not choice.model.strip():
        raise Fail("invalid_params", "name a model", path="$.choice.model")
    offered = {provider.id for provider in _catalog(home, config_files.read(home).merged).providers}
    if choice.provider not in offered:
        raise Fail("not_found", f"provider {choice.provider!r} is not offered here", path="$.choice.provider")

    def change(doc: Document) -> None:
        model = doc.get(("model",))
        if not isinstance(model, dict):
            doc.set(("model",), {"default": choice.model.strip(), "provider": choice.provider})
            return
        if str(model.get("provider") or "") != choice.provider:
            for leaf in _ENDPOINT_LEAVES:
                doc.delete(("model", leaf))
        doc.set(("model", "default"), choice.model.strip())
        doc.set(("model", "provider"), choice.provider)

    snapshot = config_files.write(home, change)
    config_files.changed(call.services, "model.default", "model.provider")
    return _catalog(home, snapshot.merged)


def _catalog(home: Home, merged: Mapping[str, Any]) -> m.ModelCatalog:
    """The providers `main`'s picker lists, in its order, with their labels and whether each has a
    usable credential (`hermes.model.inventory(...).picker`, read-only), then the user's named endpoints."""
    from hermes.model import inventory

    raw = merged.get("model")
    section: Mapping[str, Any] = raw if isinstance(raw, dict) else {"default": raw} if isinstance(raw, str) else {}
    current_model = str(section.get("default") or "").strip()
    current_provider = str(section.get("provider") or "").strip() or "auto"
    context = section.get("context_length") if isinstance(section.get("context_length"), int) else None
    entries: dict[str, ProviderEntry] = {}
    seen = inventory(home.path, merged, config_files.environ(home))
    for view in seen.picker:
        models = tuple(ModelEntry(id=model, name=model) for model in view.models)
        if current_model and current_provider == view.id and current_model not in view.models:
            models = (ModelEntry(id=current_model, name=current_model, context_length=context), *models)
        configured = view.usable or (view.id == "custom" and bool(section.get("base_url")))
        entries[view.id] = ProviderEntry(id=view.id, name=view.label, configured=configured, models=models,
                                         credential=Credential(state=view.state.value, until=view.until,
                                                               source=view.source))
    for slug, entry in _named_providers(merged):
        entries.setdefault(slug, ProviderEntry(
            id=slug, name=str(entry.get("name") or slug.removeprefix("custom:")),
            configured=bool(entry.get("base_url")), models=_entry_models(entry)))
    if current_model and current_provider not in entries:
        entries[current_provider] = ProviderEntry(id=current_provider, name=current_provider, configured=False,
                                                  models=(ModelEntry(id=current_model, name=current_model),))
    hidden = set(_names(layers.get(merged, "model_catalog", "excluded_providers")))
    return m.ModelCatalog(
        current=ModelChoice(provider=current_provider, model=current_model) if current_model else None,
        providers=tuple(entry for key, entry in entries.items() if key not in hidden or key == current_provider))


def _named_providers(merged: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """`providers:` entries and the legacy `custom_providers:` list, as `custom:<name>` slugs."""
    found: list[tuple[str, Mapping[str, Any]]] = []
    named = merged.get("providers")
    for name, entry in (named.items() if isinstance(named, dict) else ()):
        if isinstance(entry, dict):
            found.append((_slug(str(name)), entry))
    legacy = merged.get("custom_providers")
    for entry in (legacy if isinstance(legacy, list) else ()):
        if isinstance(entry, dict) and str(entry.get("name") or "").strip():
            found.append((_slug(str(entry["name"])), entry))
    return found


def _slug(name: str) -> str:
    normalized = "-".join(name.strip().lower().split())
    return normalized if normalized.startswith("custom:") else f"custom:{normalized}"


def _entry_models(entry: Mapping[str, Any]) -> tuple[ModelEntry, ...]:
    ids: list[str] = []
    for key in ("model", "default_model"):
        if isinstance(entry.get(key), str) and entry[key].strip():
            ids.append(entry[key].strip())
    listed = entry.get("models")
    ids += [str(name) for name in (listed if isinstance(listed, (list, dict)) else ())]
    return tuple(ModelEntry(id=name, name=name) for name in dict.fromkeys(ids))


def _names(value: Any) -> list[str]:
    from hermes.tools.knowledge.skills import string_list

    return string_list(value)


# Config.


def config_get(call: Call[Services], params: m.GetConfig) -> m.ConfigSnapshot:
    snapshot = config_files.read(call.services.home)
    values = _values(snapshot.merged, params.keys)
    return m.ConfigSnapshot(values=values, explicit=_explicit(snapshot.user, values), revision=snapshot.revision)


def config_set(call: Call[Services], params: m.SetConfig) -> m.ConfigSnapshot:
    changes = [(key, _path(key, f"$.changes.{key}"), value) for key, value in params.changes.items()]
    for key, path, value in changes:
        _check_kind(key, path, value)
    if not changes:
        raise Fail("invalid_params", "nothing to change", path="$.changes")

    def change(doc: Document) -> None:
        for key, path, value in changes:
            try:
                if value is None:
                    doc.delete(path)
                else:
                    doc.set(path, value)
            except ValueError as error:
                raise Fail("invalid_params", str(error), path=f"$.changes.{key}") from None

    snapshot = config_files.write(call.services.home, change, params.revision)
    keys = tuple(key for key, _path_, _value in changes)
    config_files.changed(call.services, *keys)
    values = _values(snapshot.merged, keys)
    return m.ConfigSnapshot(values=values, explicit=_explicit(snapshot.user, values), revision=snapshot.revision)


def config_schema(call: Call[Services], params: m.Empty) -> m.ConfigSchema:
    return m.ConfigSchema(fields=tuple(
        ConfigField(key=".".join(field.path), type=_KINDS[field.kind], secret=field.secret, description=field.doc,
                    default=None if field.secret else config_files.public(field.default, field.path))
        for field in schema.fields()))


def _values(merged: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Json]:
    if not keys:
        return {key: config_files.public(value, (key,)) for key, value in merged.items()
                if not key.startswith("_") and not config_files.is_secret((key,))}
    values: dict[str, Json] = {}
    for key in keys:
        path = _path(key, "$.keys")
        missing = object()
        value = layers.get(merged, *path, default=missing)
        if value is not missing and not config_files.is_secret(path):
            values[key] = config_files.public(value, path)
    return values


def _explicit(user: Mapping[str, Any], values: Mapping[str, Json]) -> tuple[str, ...]:
    """The keys config.yaml itself sets, so a client can tell `display.busy_input_mode: queue`
    written by the user from the default it falls back to."""
    missing = object()
    return tuple(key for key in values if layers.get(user, *key.split("."), default=missing) is not missing)


def _path(key: str, where: str) -> tuple[str, ...]:
    path = tuple(key.split("."))
    if not key or any(not part.strip() for part in path) or path[0].startswith("_"):
        raise Fail("invalid_params", f"{key!r} is not a config key", path=where)
    return path


def _check_kind(key: str, path: tuple[str, ...], value: Json) -> None:
    """Scalars must match their declared kind. A mapping may replace a scalar key (`model: name`
    and the `model:` section are both valid), so structure is the YAML editor's to judge."""
    accepts = _ACCEPTS.get(schema.kind(path))
    if value is None or accepts is None:
        return
    if isinstance(value, (dict, list)) and dict not in accepts and list not in accepts:
        return
    if (isinstance(value, bool) and bool not in accepts) or not isinstance(value, accepts):
        raise Fail("invalid_params", f"{key} takes a {_KINDS[schema.kind(path)]}", path=f"$.changes.{key}")


# Secrets.


def secrets_list(call: Call[Services], params: m.Empty) -> m.Secrets:
    home = call.services.home
    names = set(config_files.store(home).env().raw)
    names.update(layers.refs(config_files.read(home).user), _PROVIDER_KEYS)
    environ = config_files.environ(home)
    return m.Secrets(secrets=tuple(_secret_entry(name, environ) for name in sorted(names)))


def secrets_set(call: Call[Services], params: m.SetSecret) -> SecretEntry:
    if not NAME.fullmatch(params.name):
        raise Fail("invalid_params", "a name is letters, digits and _, not starting with a digit", path="$.name")
    if params.value is not None and write_denied(params.name):
        raise Fail("invalid_params", "a runtime control cannot be set as a secret", path="$.name")
    if params.value is not None and UNWRITABLE.search(params.value):
        raise Fail("invalid_params", "a value cannot hold line breaks or NUL", path="$.value")
    store = config_files.store(call.services.home)
    try:
        if params.value is None:
            store.delete_secret(params.name)
        else:
            store.set_secret(params.name, params.value)
    except LockTimeout:
        raise Fail("busy", "another program is writing .env; retry") from None
    return _secret_entry(params.name, config_files.environ(call.services.home))


def _secret_entry(name: str, environ: Mapping[str, str]) -> SecretEntry:
    value = environ.get(name, "").strip()
    # A hint of a short value gives most of it away.
    return SecretEntry(name=name, present=bool(value), hint=value[-4:] if len(value) >= 16 else "")


# Profiles.


def profiles_list(call: Call[Services], params: m.Empty) -> m.Profiles:
    from hermes.core.home import ProfileId

    home = call.services.home
    store = home.store
    try:
        named = store.profiles()
    except PermissionError:
        raise Fail("unsupported", f"{store.profiles_dir} cannot be listed by this process") from None
    active = _active(store)
    return m.Profiles(profiles=tuple(_profile(store, profile, active) for profile in [ProfileId.DEFAULT, *named]),
                      serving=home.profile.name)


def profiles_create(call: Call[Services], params: m.CreateProfile) -> Profile:
    from hermes.core.config.store import ConfigStore, copy_tree
    from hermes.core.fs import write_secret
    from hermes.core.home import RESERVED_NAMES, ProfileExists

    profile = _profile_id(params.name, "$.name")
    if profile.name in RESERVED_NAMES:
        raise Fail("invalid_params", f"{profile.name!r} is reserved; choose another name", path="$.name")
    home = call.services.home
    if params.clone_from is not None:
        return _clone_profile(home, profile, params.clone_from)
    seed = config_files.read(home).user.get("model")

    def build(staging: Any) -> None:
        for name in _PROFILE_DIRS:
            (staging / name).mkdir()
        write_secret(staging / ".env", _PLACEHOLDER_ENV)
        if seed:  # the serving profile's model, so the new one can chat at once (as `hermes profile create`)
            ConfigStore(staging).set(("model",), copy_tree(seed))

    try:
        home.store.create(profile, build)
    except ProfileExists as error:
        raise Fail("conflict", str(error), path="$.name") from None
    return _profile(home.store, profile, _active(home.store))


def _clone_profile(home: Home, profile: ProfileId, raw_source: str) -> Profile:
    """`profiles.create{clone_from}`: `hermes profile create --clone-from` without its messaging
    channels (bot tokens, allowlists and platform sections stay with the source)."""
    from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
    from hermes.core.home import ProfileExists, ProfileState
    from hermes.core.profiles import clone

    source = _profile_id(raw_source, "$.clone_from")
    if not source.is_default and home.store.state(source) is not ProfileState.LIVE:
        raise Fail("not_found", f"no profile named {source.name!r}", path="$.clone_from")
    request = clone.CloneRequest(source=home.store.home(source), launch=home, soul=DEFAULT_IDENTITY,
                                 seeded_souls=SEEDED_SOULS)

    def build(staging: Path) -> None:
        clone.build(staging, prepared)

    try:
        prepared = clone.prepare(request)
        home.store.create(profile, build)
    except clone.CloneRefused as refused:
        if refused.reason is clone.Refusal.SOURCE_MISSING:
            raise Fail("not_found", f"no profile named {source.name!r}", path="$.clone_from") from None
        raise Fail("unsupported", f"this build cannot clone {source.name!r} yet: {refused.reason.value}",
                   path="$.clone_from") from None
    except ProfileExists as error:
        raise Fail("conflict", str(error), path="$.name") from None
    return _profile(home.store, profile, _active(home.store))


def profiles_delete(call: Call[Services], params: m.ProfileRef) -> m.Deleted:
    from hermes.core.home import ProfileMissing, ProfileState

    home = call.services.home
    profile = _other_profile(home, params.name, "deleted")
    if home.store.state(profile) not in (ProfileState.LIVE, ProfileState.SHELL, ProfileState.DELETE_INCOMPLETE):
        return m.Deleted(deleted=False)
    _refuse_running_gateway(home.store, profile)
    try:
        home.store.delete(profile)
    except ProfileMissing:
        return m.Deleted(deleted=False)
    return m.Deleted(deleted=True)


def profiles_rename(call: Call[Services], params: m.RenameProfile) -> Profile:
    from hermes.core.home import RESERVED_NAMES, ProfileExists, ProfileMissing

    home = call.services.home
    old = _other_profile(home, params.name, "renamed")
    new = _profile_id(params.to, "$.to")
    if new.is_default or new.name in RESERVED_NAMES:
        raise Fail("invalid_params", f"{new.name!r} is reserved; choose another name", path="$.to")
    _refuse_running_gateway(home.store, old)
    try:
        home.store.rename(old, new)
    except ProfileMissing:
        raise Fail("not_found", f"no profile named {old.name!r}", path="$.name") from None
    except ProfileExists as error:
        raise Fail("conflict", str(error), path="$.to") from None
    return _profile(home.store, new, _active(home.store))


def profiles_activate(call: Call[Services], params: m.ProfileRef) -> Profile:
    from hermes.core.home import ProfileState

    store = call.services.home.store
    profile = _profile_id(params.name, "$.name")
    if store.state(profile) is not ProfileState.LIVE:
        raise Fail("not_found", f"no profile named {profile.name!r}", path="$.name")
    store.write_sticky(profile)
    return _profile(store, profile, profile.name)


def _profile_id(raw: str, path: str) -> ProfileId:
    from hermes.core.home import InvalidProfileName, ProfileId

    try:
        return ProfileId.parse(raw)
    except InvalidProfileName as error:
        raise Fail("invalid_params", str(error), path=path) from None


def _other_profile(home: Home, raw: str, verb: str) -> ProfileId:
    profile = _profile_id(raw, "$.name")
    if profile.is_default:
        raise Fail("invalid_params", f"the default profile cannot be {verb}", path="$.name")
    if profile == home.profile:
        raise Fail("conflict", f"this server serves {profile.name!r}; it cannot be {verb} while it runs",
                   path="$.name")
    return profile


def _refuse_running_gateway(store: ProfileStore, profile: ProfileId) -> None:
    if read_gateway(store.home(profile).path).pid is not None:
        raise Fail("busy", f"the gateway of {profile.name!r} is running; stop it first (`hermes -p {profile.name} "
                   "gateway stop`)")


def _active(store: ProfileStore) -> str:
    from hermes.core.home import InvalidProfileName, ProfileId, ProfileState

    sticky = store.read_sticky()
    try:
        profile = ProfileId.parse(sticky) if sticky else ProfileId.DEFAULT
    except InvalidProfileName:
        return "default"
    return profile.name if store.state(profile) is ProfileState.LIVE else "default"


def _profile(store: ProfileStore, profile: ProfileId, active: str) -> Profile:
    from hermes.core.config.store import ConfigStore, Unreadable

    path = store.home(profile).path
    try:
        model: Any = ConfigStore(path).user().get("model")
    except Unreadable:
        model = None
    name = model.get("default") if isinstance(model, dict) else model
    meta = _meta(path)
    return Profile(name=profile.name, path=os.fspath(path), active=active == profile.name,
                   model=str(name) if isinstance(name, str) and name.strip() else None,
                   display_name=meta.get("display_name"), description=meta.get("description"))


def _meta(path: Path) -> dict[str, str]:
    """`profile.yaml`'s presentation fields, non-empty ones only; a missing or unreadable file
    names nothing (it must never break the profile list)."""
    from hermes.core.config import yaml

    try:
        data = yaml.parse((path / "profile.yaml").read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):  # YamlError is a ValueError
        return {}
    return {key: str(data[key]).strip() for key in ("display_name", "description")
            if isinstance(data, dict) and isinstance(data.get(key), str | int | float) and str(data[key]).strip()}
