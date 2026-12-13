"""Settings, model catalog, configuration and credentials in the serving profile."""

from collections.abc import Mapping
from typing import TYPE_CHECKING, Literal

from hermes.core.config import layers, schema
from hermes.core.config.env import NAME, UNWRITABLE, write_denied
from hermes.core.endpoint import ALIASES
from hermes.core.fs import LockTimeout
from hermes.model import catalog, inventory, supported_efforts, turn_request
from hermes.model.credentials import AuthStore
from hermes.model.credentials.login import free_tier
from hermes.model.fallback import fallback_chain
from hermes.model.routing import RouteError, fallback_ready, resolve
from hermes.rpc import methods as m
from hermes.rpc.handlers import (
    billing,
    command_center,
    config_files,
    effort,
    endpoints,
    maintenance,
    model_options,
    providers,
    vault,
)
from hermes.rpc.server import Call, Fail, Handlers, ParamPath
from hermes.rpc.transport.codec import Json
from hermes.rpc.types import ConfigField, Credential, ModelChoice, ModelEntry, ProviderEntry, SecretEntry
from hermes.slash import model as switches
from hermes.tools.knowledge.skills import string_list

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services

type FieldType = Literal["string", "integer", "number", "boolean", "list", "mapping", "any"]

_KINDS: Mapping[schema.Kind, FieldType] = {
    schema.Kind.TEXT: "string", schema.Kind.STR: "string", schema.Kind.INT: "integer", schema.Kind.FLOAT: "number",
    schema.Kind.BOOL: "boolean", schema.Kind.LIST: "list", schema.Kind.MAP: "mapping", schema.Kind.ANY: "any"}
_ACCEPTS: Mapping[schema.Kind, tuple[type, ...]] = {
    schema.Kind.TEXT: (str,), schema.Kind.STR: (str,), schema.Kind.INT: (int,), schema.Kind.FLOAT: (int, float),
    schema.Kind.BOOL: (bool,), schema.Kind.LIST: (list,), schema.Kind.MAP: (dict,)}


def register(handlers: Handlers[Services]) -> None:
    billing.register(handlers)
    command_center.register(handlers)
    endpoints.register(handlers)
    maintenance.register(handlers)
    model_options.register(handlers)
    providers.register(handlers)
    vault.register(handlers)
    handlers.add(m.SETUP_RUNTIME_CHECK)(runtime_check)
    handlers.add(m.MODELS_LIST)(models_list)
    handlers.add(m.MODELS_PLAN)(models_plan)
    handlers.add(m.MODELS_SET_DEFAULT)(models_set_default)
    handlers.add(m.CONFIG_GET)(config_get)
    handlers.add(m.CONFIG_SET)(config_set)
    handlers.add(m.CONFIG_SCHEMA)(config_schema)
    handlers.add(m.SECRETS_LIST)(secrets_list)
    handlers.add(m.SECRETS_SET)(secrets_set)


# Models.


def runtime_check(call: Call[Services], params: m.Empty) -> m.RuntimeCheck:
    """The static check uses the same routing and credential decisions as a turn.
    Never send back the endpoint or a resolver error, which may contain credentials.
    """
    home = call.services.home
    environ = config_files.environ(home)
    snapshot = config_files.read(home)
    config = layers.effective(snapshot.user, lookup=environ.get)
    # A named agent can borrow the root login for a turn. Setup checks its own credentials.
    auth = AuthStore(home.path / "auth.json").read()
    nous = auth.provider_state("nous")
    for request in (turn_request(config), *fallback_chain(config, environ)):
        try:
            route = resolve(request, environ, auth=auth)
        except (RouteError, ValueError):
            continue
        credential = route.credential
        if (credential and credential.provider == "nous" and credential.grant and credential.grant.row_id is None
                and free_tier.is_guest(nous) and not free_tier.free_inference_active(nous, config)):
            continue
        if fallback_ready(route):
            # An environment expansion can contain a secret, even in a model name.
            raw = snapshot.merged
            names = {turn_request(raw).model, *(row.model for row in fallback_chain(raw, {}))}
            model = route.model if request.model in names else ""
            return m.RuntimeCheck(choice=ModelChoice(provider=route.provider, model=model))
    return m.RuntimeCheck(choice=None)


def models_list(call: Call[Services], params: m.Empty) -> m.ModelCatalog:
    return _catalog(call.services.home, config_files.read(call.services.home).merged)


def models_plan(call: Call[Services], params: m.ModelCommand) -> m.ModelPlan:
    """Resolve against one profile snapshot without creating, switching or saving anything."""
    try:
        request = switches.parse(params.args)
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.args") from None
    if request.scope == "once":
        raise Fail("invalid_params", "One-turn switches are not available here. Use --session.", path="$.args")
    home = call.services.home
    profile = config_files.read(home)
    available = _catalog(home, profile.merged)
    default = available.current
    current = params.current or default
    if request.reset:
        if not default:
            raise Fail("invalid_params", "There is no profile default to restore.", path="$.args")
        return m.ModelPlan(step=m.ModelApply(choice=default, reasoning="inherit"), persist=False,
                           revision=profile.revision)
    named = request.provider
    provider = next((p.id for p in available.providers
                     if named and (p.id == named or named in p.aliases)
                     and (p.configured or (current and p.id == current.provider))), None)
    if named and not provider:
        raise Fail("invalid_params", "Choose a configured provider with /model.", path="$.args")
    step: m.ModelStep = m.ModelPick(provider=provider)
    if request.target:
        provider = provider or (current.provider if current else None) or (default.provider if default else None)
        if not provider or not any(p.id == provider for p in available.providers):
            raise Fail("invalid_params", "Supply --provider with a configured provider.", path="$.args")
        if request.reasoning:
            effort.require(provider, request.target, request.reasoning, ParamPath("$.args"))
        step = m.ModelApply(choice=ModelChoice(model=request.target, provider=provider),
                            reasoning=request.reasoning or None)
    elif request.reasoning:
        raise Fail("invalid_params", "Choose a model with --reasoning.", path="$.args")
    return m.ModelPlan(step=step, persist=request.persist(profile.user.get("model")), revision=profile.revision)


def models_set_default(call: Call[Services], params: m.SetDefaultModel) -> m.ModelCatalog:
    choice = params.choice
    home = call.services.home
    if not choice.model.strip():
        raise Fail("invalid_params", "name a model", path="$.choice.model")
    offered = {provider.id for provider in _catalog(home, config_files.read(home).merged).providers}
    if choice.provider not in offered:
        raise Fail("not_found", f"provider {choice.provider!r} is not offered here", path="$.choice.provider")

    if params.reasoning:
        effort.require(choice.provider, choice.model, params.reasoning, ParamPath("$.reasoning"))

    def change(doc: Document) -> None:
        current = layers.canonical_model(dict(doc.data)).get("model")
        previous = current.get("provider") if isinstance(current, Mapping) else None
        if previous != choice.provider:
            endpoints.clear_model_route(doc, clear_context=False)
        doc.set(("model", "default"), choice.model.strip())
        doc.set(("model", "provider"), choice.provider)
        if params.reasoning:
            doc.set(("model", "reasoning_effort"), params.reasoning)

    snapshot = config_files.write(home, change, params.revision)
    keys = ("model.reasoning_effort",) if params.reasoning else ()
    config_files.changed(call.services, "model.default", "model.provider", *keys)
    return _catalog(home, snapshot.merged)


def _catalog(home: Home, merged: Mapping[str, object]) -> m.ModelCatalog:
    """The providers `main`'s picker lists, in its order, with their labels and whether each has a
    usable credential (`hermes.model.inventory(...).picker`, read-only), then the user's named endpoints."""
    raw = merged.get("model")
    section: Mapping[str, object] = raw if isinstance(raw, dict) else {"default": raw} if isinstance(raw, str) else {}
    current_model = str(section.get("default") or "").strip()
    current_provider = str(section.get("provider") or "").strip() or "auto"
    length = section.get("context_length")
    context = length if isinstance(length, int) else None
    entries: dict[str, ProviderEntry] = {}
    seen = inventory(home.path, merged, config_files.environ(home))
    providers = catalog().providers
    for view in seen.picker:
        provider = providers.get(view.id)
        models = tuple(_model(view.id, model) for model in view.models)
        if current_model and current_provider == view.id and current_model not in view.models:
            models = (_model(view.id, current_model, context), *models)
        configured = view.usable or (view.id == "custom" and bool(section.get("base_url")))
        entries[view.id] = ProviderEntry(id=view.id, name=view.label, configured=configured, models=models,
                                         auth_type=provider.auth if provider else "",
                                         key_env=provider.keys[0] if provider and provider.keys else "",
                                         aliases=tuple(a for a, key in ALIASES.entries.items() if key == view.id
                                                       and a != key),
                                         credential=Credential(state=view.state.value, until=view.until,
                                                               source=view.source))
    for name, _path, entry in endpoints.named_entries(merged):
        slug = _slug(name)
        entries.setdefault(slug, ProviderEntry(
            id=slug, name=str(entry.get("name") or slug.removeprefix("custom:")),
            configured=bool(entry.get("base_url")), models=_entry_models(slug, entry)))
    if current_model and current_provider not in entries:
        ready = bool(seen.route and fallback_ready(seen.route))
        entries[current_provider] = ProviderEntry(id=current_provider, name=current_provider, configured=ready,
                                                  models=(_model(current_provider, current_model, context),))
    hidden = set(_names(layers.get(merged, "model_catalog", "excluded_providers")))
    return m.ModelCatalog(
        current=ModelChoice(provider=current_provider, model=current_model) if current_model else None,
        providers=tuple(entry for key, entry in entries.items() if key not in hidden or key == current_provider))


def _slug(name: str) -> str:
    normalized = "-".join(name.strip().lower().split())
    return normalized if normalized.startswith("custom:") else f"custom:{normalized}"


def _model(provider: str, name: str, context: int | None = None) -> ModelEntry:
    return ModelEntry(id=name, name=name, context_length=context, reasoning_levels=supported_efforts(provider, name))


def _entry_models(provider: str, entry: Mapping[str, object]) -> tuple[ModelEntry, ...]:
    ids: list[str] = []
    for key in ("model", "default_model"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            ids.append(value.strip())
    listed = entry.get("models")
    ids += [str(name) for name in (listed if isinstance(listed, (list, dict)) else ())]
    return tuple(_model(provider, name) for name in dict.fromkeys(ids))


def _names(value: object) -> list[str]:
    return string_list(value)


# Config.


def config_get(call: Call[Services], params: m.GetConfig) -> m.ConfigSnapshot:
    snapshot = config_files.read(call.services.home)
    merged = snapshot.merged
    values = _values(merged, params.keys)
    return m.ConfigSnapshot(values=values, explicit=_explicit(snapshot.user, values), revision=snapshot.revision,
                            auxiliary_pins={} if params.keys else model_options.auxiliary_pins(merged))


def config_set(call: Call[Services], params: m.SetConfig) -> m.ConfigSnapshot:
    changes = [(key, _path(key, f"$.changes.{key}"), value) for key, value in params.changes.items()]
    for key, path, value in changes:
        _check_kind(key, path, value)
    if not changes:
        raise Fail("invalid_params", "nothing to change", path="$.changes")

    def change(doc: Document) -> None:
        for key, path, value in changes:
            try:
                if path == ("model", "context_length"):
                    # Moving from the legacy scalar form must retain its model ID.
                    legacy = doc.get(("model",))
                    if value is not None and isinstance(legacy, str):
                        doc.set(("model",), {"default": legacy})
                    doc.delete(("context_length",))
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


def _values(merged: Mapping[str, object], keys: tuple[str, ...]) -> dict[str, Json]:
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


def _explicit(user: Mapping[str, object], values: Mapping[str, Json]) -> tuple[str, ...]:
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
    names.update(layers.refs(config_files.read(home).user))
    environ = config_files.environ(home)
    for provider in catalog().providers.values():
        names.update(key for key in provider.keys if key in environ)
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
    config_files.changed(call.services, "secrets")
    return _secret_entry(params.name, config_files.environ(call.services.home))


def _secret_entry(name: str, environ: Mapping[str, str]) -> SecretEntry:
    value = environ.get(name, "").strip()
    # A hint of a short value gives most of it away.
    return SecretEntry(name=name, present=bool(value), hint=value[-4:] if len(value) >= 16 else "")
