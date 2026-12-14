"""The provider table: `providers.toml` parsed once into frozen `Provider` rows.

A row says where a provider lives (endpoint, key variables, sign-in kind), which wire it speaks and
which request quirks it takes. Model-dependent quirks are rules on the row: the first rule whose
pattern matches the model id overlays its fields (`Provider.for_model`).
"""

import dataclasses
import functools
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from importlib import resources
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core.endpoint import ALIASES
from hermes.model.types import ApiMode, Minted

if TYPE_CHECKING:
    from hermes.core.endpoint import Endpoint
    from hermes.core.json import JsonObject
    from hermes.core.units import Seconds
    from hermes.model.cancel import Cancel
    from hermes.model.types import ChatRequest, Route


class Transport(Protocol):
    """A provider that is code rather than an HTTP endpoint (a plugin's `[[provider]] transport`): one
    request in, OpenAI `chat.completion.chunk` dicts out, folded by the chat-completions accumulator.
    Raises `ModelError` for a failure it can classify; `Cancelled` when *cancel* is set."""

    def __call__(self, route: Route, request: ChatRequest, cancel: Cancel, /) -> Iterable[Mapping[str, Any]]: ...


class PrepareMessages(Protocol):
    """A plugin chat endpoint may prepare the outgoing messages for a single HTTP attempt."""

    def accepts(self, provider: str, wire: ApiMode, endpoint: Endpoint, /) -> bool: ...

    def __call__(self, messages: list[JsonObject], cancel: Cancel, timeout: Seconds, /) -> list[JsonObject]: ...


WIRES: Mapping[str, ApiMode] = {
    "chat": ApiMode.CHAT, "anthropic": ApiMode.ANTHROPIC, "responses": ApiMode.RESPONSES,
    "bedrock": ApiMode.BEDROCK, "gemini": ApiMode.GEMINI,
}


@dataclass(frozen=True, slots=True)
class Rule:
    pattern: re.Pattern[str]
    fields: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Provider:
    """One provider (or, with `id == ""`, an endpoint known only by its host)."""

    id: str
    wire: ApiMode
    display: str = ""
    base_url: str = ""
    base_url_env: str = ""
    keys: tuple[str, ...] = ()
    # Other variables a key of this provider may sit in, honoured only when the value has the provider's
    # shape (variable -> prefix): `OPENAI_API_KEY` is a legacy home for an OpenRouter key (`sk-or-`).
    shaped_keys: Mapping[str, str] = field(default_factory=dict)
    auth: str = "api_key"
    hosts: tuple[str, ...] = ()
    models: str = "as_is"
    reasoning: str = "none"
    default_effort: str = ""
    supports_reasoning: str = "never"
    max_tokens: int | None = None
    max_tokens_param: str = ""
    temperature: str = "pass"
    headers: Mapping[str, str] = field(default_factory=dict)
    session_header: str = ""
    session_body: bool = False
    tags: bool = False
    body: Mapping[str, Any] = field(default_factory=dict)
    prepare: str = ""
    qwen_metadata: bool = False
    cache_markers: str = ""
    prompt_cache_key: bool = False
    forwards_max_tokens: bool = False
    aux_model: str = ""
    rule_wire: bool = False
    rules: tuple[Rule, ...] = ()
    responses: str = ""
    cache_retention: str = ""
    context_window: int | None = None  # tokens, when the provider states one for all its models
    transport: Transport | None = field(default=None, compare=False, repr=False)  # never from TOML
    prepare_messages: PrepareMessages | None = field(default=None, compare=False, repr=False)
    # a token minted per request in place of a key (Vertex, Entra ID): resolved per route by `routing`, never TOML
    mint: Minted | None = field(default=None, compare=False, repr=False)

    def for_model(self, model: str) -> Provider:
        """This row with every rule matching *model* applied, in order; `rule_wire` notes a wire a
        rule chose (it outranks the endpoint's own)."""
        name = model.strip().lower()
        fields: dict[str, Any] = {}
        for rule in self.rules:
            if rule.pattern.search(name):
                fields.update(rule.fields)
        if "wire" in fields:
            fields["rule_wire"] = True
        return dataclasses.replace(self, **fields, rules=()) if self.rules else self

    def serves_host(self, host: str) -> bool:
        return any(host == pattern or host.endswith("." + pattern) for pattern in self.hosts)


@dataclass(frozen=True, slots=True)
class Catalog:
    providers: Mapping[str, Provider]
    endpoints: Mapping[str, Provider]
    names: Mapping[str, str] = MappingProxyType({})
    """Other spellings of an added (plugin) provider's id -> the id; built-in spellings live in
    `hermes.core.endpoint.ALIASES`."""

    def canonical(self, provider: str) -> str:
        """*provider* (already folded by `ProviderId.parse`) or the added provider it is another name of."""
        return self.names.get(provider, provider)

    def endpoint_for(self, host: str) -> Provider | None:
        """The quirks of an endpoint reached by URL alone; the most specific host wins."""
        matches = [pattern for pattern in self.endpoints if host == pattern or host.endswith("." + pattern)]
        return self.endpoints[max(matches, key=len)] if matches else None

    def with_rows(self, rows: Iterable[Provider], names: Mapping[str, Iterable[str]] = MappingProxyType({})
                  ) -> tuple[Catalog, tuple[str, ...]]:
        """This table with *rows* added (a plugin's providers) and their other *names* (row id -> spellings),
        and the ids and names refused because Hermes already reads that name as a provider (a row here, a
        built-in's alias, an earlier name): an added row or name never replaces one."""
        providers, spellings = dict(self.providers), dict(self.names)
        clashes: list[str] = []
        for row in rows:
            if row.id in providers or row.id in spellings or not row.id:
                clashes.append(row.id)
                continue
            providers[row.id] = row
            for name in names.get(row.id, ()):
                if name in providers or name in spellings or name in ALIASES.entries:
                    clashes.append(name)
                else:
                    spellings[name] = row.id
        return Catalog(MappingProxyType(providers), self.endpoints, MappingProxyType(spellings)), tuple(clashes)


_NAMES = frozenset(f.name for f in dataclasses.fields(Provider)) - {
    "id", "rules", "rule_wire", "transport", "prepare_messages",
}


def _typed(raw: dict[str, Any]) -> dict[str, Any]:
    unknown = set(raw) - _NAMES
    if unknown:
        raise ValueError(f"unknown provider fields: {sorted(unknown)}")
    if "wire" in raw:
        raw["wire"] = WIRES[raw["wire"]]
    for name in ("keys", "hosts"):
        if name in raw:
            raw[name] = tuple(raw[name])
    for name in ("headers", "body", "shaped_keys"):
        if name in raw:
            raw[name] = MappingProxyType(dict(raw[name]))
    return raw


def _row(provider_id: str, raw: Mapping[str, Any]) -> Provider:
    fields = dict(raw)
    rules = tuple(Rule(re.compile(str(rule.pop("model"))), MappingProxyType(_typed(dict(rule))))
                  for rule in (dict(r) for r in fields.pop("rule", ())))
    return Provider(id=provider_id, rules=rules, **_typed(fields))


def parse(text: str) -> Catalog:
    data = tomllib.loads(text)
    endpoints = data.pop("endpoints", {})
    return Catalog(MappingProxyType({pid: _row(pid, raw) for pid, raw in data.items()}),
                   MappingProxyType({host: _row("", raw) for host, raw in endpoints.items()}))


@functools.cache
def catalog() -> Catalog:
    """The shipped table, read on first use."""
    return parse(resources.files("hermes.model").joinpath("providers.toml").read_text(encoding="utf-8"))


def providers() -> tuple[Provider, ...]:
    """Every provider row, in table order."""
    return tuple(catalog().providers.values())
