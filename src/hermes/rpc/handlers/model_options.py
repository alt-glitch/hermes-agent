"""Edits to fallback routes and named MoA presets preserve provider-specific fields without echoing private data."""

import hashlib
import ipaddress
import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.core.config import layers
from hermes.core.config.views import AuxiliarySection, ModelSection
from hermes.core.endpoint import Endpoint
from hermes.model.routing import is_local
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.MODELS_PRESET)(update)
    handlers.add(m.MODELS_FALLBACKS)(fallbacks)


def _slot(previous: object, slot: m.PresetSlot) -> dict[str, Any]:
    provider, model = slot.provider.strip(), slot.model.strip()
    if not provider or not model or provider.lower() == "moa":
        raise Fail("invalid_params", "Select a non-MoA provider and a model for each slot.")
    if slot.reasoning_effort not in ("", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"):
        raise Fail("invalid_params", "Choose a valid reasoning effort.")
    old = previous if isinstance(previous, Mapping) else {}
    # A changed route must never take along a private endpoint, its headers or its key.
    row = dict(old) if old.get("provider") == provider and old.get("model") == model else {}
    row.update(provider=provider, model=model)
    if not slot.enabled or "enabled" in row:
        row["enabled"] = slot.enabled
    if slot.reasoning_effort:
        row["reasoning_effort"] = slot.reasoning_effort
    else:
        row.pop("reasoning_effort", None)
    return row


def update(call: Call[Services], params: m.UpdatePreset) -> m.Ok:
    name = params.name.strip()
    if not name or any(c in name for c in "\r\n\x00"):
        raise Fail("invalid_params", "Give the preset a name.")

    def change(doc: Document) -> None:
        moa = layers.user_layer(doc.data)["moa"]
        if not isinstance(moa, dict) or not isinstance(presets := moa.get("presets"), dict):
            raise Fail("conflict", "Repair moa.presets in config.yaml before editing.")
        key = ("moa", "presets", name)
        if params.remove:
            if name not in presets or len(presets) == 1:
                raise Fail("conflict", "Keep at least one preset.")
            doc.delete(key)
            if moa.get("default_preset") == name:
                doc.set(("moa", "default_preset"), next(k for k in presets if k != name))
            if moa.get("active_preset") == name:
                doc.delete(("moa", "active_preset"))
            return
        if not params.aggregator or not any(entry.enabled for entry in params.references):
            raise Fail("invalid_params", "Choose an aggregator and at least one enabled reference model.")
        # A user presets map replaces the built-in map as a whole. Materialize it
        # once when adding the first custom preset, or the original default disappears.
        if not isinstance(doc.get(("moa", "presets")), dict):
            doc.set(("moa", "presets"), presets)
        previous = presets.get(name, {})
        if not isinstance(previous, dict) or not isinstance(refs := previous.get("reference_models", []), list):
            raise Fail("conflict", "Repair this preset in config.yaml before editing.")
        rows = []
        seen: set[int] = set()
        for entry in params.references:
            index = entry.original
            if index is not None:
                if not 0 <= index < len(refs) or index in seen:
                    raise Fail("invalid_params", "Invalid original reference index.")
                seen.add(index)
            rows.append(_slot(refs[index] if index is not None else None, entry))
        doc.set((*key, "enabled"), params.enabled)
        doc.set((*key, "aggregator"), _slot(previous.get("aggregator"), params.aggregator))
        doc.set((*key, "reference_models"), rows)
        if params.make_default:
            doc.set(("moa", "default_preset"), name)

    config_files.write(call.services.home, change, params.revision)
    config_files.changed(call.services, "moa")
    return m.Ok()


def fallbacks(call: Call[Services], params: m.UpdateFallbacks) -> m.SavedConfig:
    """Apply the user's two selections to the original, unredacted rows under the config lock."""
    def change(doc: Document) -> None:
        stored = doc.data.get("fallback_providers")
        previous = stored if isinstance(stored, list) else [] if stored is None else [stored]
        seen: set[int] = set()
        rows: list[object] = []
        for entry in params.entries:
            index = entry.original
            if index is not None:
                if not 0 <= index < len(previous) or index in seen:
                    raise Fail("invalid_params", "Each original fallback index must exist and appear only once.")
                seen.add(index)
            choice = entry.choice
            if choice is None:
                if index is None:
                    raise Fail("invalid_params", "Choose a provider and a model for a new fallback.")
                rows.append(previous[index])
                continue
            provider, model = choice.provider.strip(), choice.model.strip()
            if not provider or not model:
                raise Fail("invalid_params", "Choose both a provider and a model.")
            old = previous[index] if index is not None else None
            # The model may change on a pinned local gateway. Keep its private route
            # in that case, but never transfer it to a different provider.
            row = dict(old) if isinstance(old, Mapping) and old.get("provider") == provider else {}
            row.update(provider=provider, model=model)
            rows.append(row)
        doc.set(("fallback_providers",), rows)

    saved = config_files.write(call.services.home, change, params.revision)
    config_files.changed(call.services, "fallback_providers")
    return m.SavedConfig(revision=saved.revision)


def _local_pin(url: str) -> bool:
    """A deliberately local or LAN route has no paid-provider warning."""
    try:
        endpoint = Endpoint.parse(url)
    except ValueError:
        return False
    host = endpoint.host
    if is_local(endpoint) or host.endswith((".docker.internal", ".containers.internal", ".lima.internal")):
        return True
    if "." not in host and ":" not in host:
        return True
    try:
        return ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def auxiliary_pins(config: Mapping[str, object]) -> dict[str, str]:
    """Opaque dismissal identities. A new provider, model or endpoint re-arms the notice."""
    main = ModelSection.of(config).provider.strip().lower()
    if not main:
        return {}
    pins = {}
    # Include plugin tasks kept as unknown fields by the typed auxiliary view.
    for task, row in AuxiliarySection.of(config).to_tree().items():
        if not isinstance(row, Mapping):
            continue
        provider = str(row.get("provider") or "").strip().lower()
        endpoint = str(row.get("base_url") or "").strip().rstrip("/")
        if provider in ("", "auto", "main", main) or (endpoint and _local_pin(endpoint)):
            continue
        identity = (main, task, provider, row.get("model"), endpoint)
        pins[str(task)] = hashlib.sha256(json.dumps(identity, default=str).encode()).hexdigest()
    return pins
