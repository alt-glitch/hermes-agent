"""Plugin model providers as rows of the model layer's provider table (`hermes.model.Catalog`).

A `[[provider]]` with a `wire` is an endpoint like any built-in row. One with a `transport` is a row whose
`Provider.transport` calls the plugin: the model layer folds what it yields as a chat-completions stream,
so recovery, fallback and the transcript treat it as any provider. Rows are made from manifests alone;
the plugin is imported the first time a request goes to one of its providers.

The transport runs on a worker thread and the turn waits on its chunks: the user's interrupt and the read
timeout apply even to plugin code that never returns, and an abandoned worker is counted against the
plugin's stuck budget (`runtime.call.MAX_STUCK`), as for every other plugin call.
"""

import json
import queue
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from hermes.core import units
from hermes.core.endpoint import Endpoint
from hermes.core.json import JsonObject, parse_json, to_json
from hermes.model import ApiMode, Cancelled, Classified, ModelError, Provider, Reason, auxiliary
from hermes.model.provider_table import WIRES
from hermes.plugins import signin
from hermes.plugins.runtime import discover
from hermes.plugins.runtime.call import MAX_STUCK, Failed, call, call_in_worker, describe
from hermes.plugins.runtime.host import Lists, Plugins, State, state_of
from hermes.plugins.runtime.load import Activation, Unavailable, package_name
from hermes.plugins.runtime.shared import shared

if TYPE_CHECKING:
    from hermes_plugin import ModelProvider
    from hermes_plugin.provider import Credential, ProviderCall

    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.core.units import Seconds
    from hermes.model import Cancel, Catalog, ChatRequest, Route
    from hermes.plugins.runtime.host import Entry

# A transport provider has no HTTP endpoint; its route carries a host under the reserved `.invalid` top-level
# domain (RFC 2606), so no HTTP client can ever reach anything with it.
INVALID_HOST = "plugin.invalid"
# A transport provider a person signs in to (`[[provider]] sign_in`): `main`'s accounts-tab providers (auth_type
# oauth_external), whose refusals say to sign in again rather than to update a key (`agent.failures`).
SIGNED_IN = "oauth_plugin"
_POLL = 0.2
_DONE = object()


def provider_rows(plugins: Plugins) -> tuple[Provider, ...]:
    """The enabled plugins' providers as table rows, in plugin order."""
    rows = []
    for entry, provider in plugins.each_enabled(lambda m: m.providers):
        rows.append(_row(plugins, entry, provider))
    return tuple(rows)


def catalog(plugins: Plugins | None, base: Catalog | None = None) -> tuple[Catalog, tuple[str, ...]]:
    """*base* (the shipped table) with the profile's plugin providers; the ids refused because a built-in
    or an earlier plugin has them."""
    from hermes.model import catalog as shipped

    table = base or shipped()
    if plugins is None:
        return table, ()
    rows = provider_rows(plugins)
    names = {declared.id: declared.names for _, declared in plugins.each_enabled(lambda m: m.providers)}
    return table.with_rows(rows, names) if rows else (table, ())


def for_home(home: Home, environ: Mapping[str, str]) -> Catalog | None:
    """The provider table a session of *home* resolves against: the shipped one with the profile's plugin
    providers (manifests only), as `hermes.agent.setup` builds it; None when the profile has no plugin."""
    if not discover.has_any(home):
        return None
    return catalog(Plugins.open(home, environ))[0]


def ask(home: Home, env: Mapping[str, str], config: Config, *, slot: str, system: str, user: str,
        max_tokens: int, timeout: Seconds) -> str:
    """`hermes.model.auxiliary.ask` against *home*'s provider table: a side task (kanban triage, a group's
    router, a profile's description) on a plugin provider reaches it as a conversation's would. The plugins are
    the process's shared set for the home (`runtime.shared`, closed at exit), so a long-lived gateway calling this
    for every routed message activates a plugin once, as `plugin.call` does."""
    table = catalog(shared(home, env))[0] if discover.has_any(home) else None
    return auxiliary.ask(home, env, config, slot=slot, system=system, user=user, max_tokens=max_tokens,
                         timeout=timeout, table=table)


def _row(plugins: Plugins, entry: Entry, declared: ModelProvider) -> Provider:
    if declared.transport is None:
        prepare = Preparation(plugins, entry, declared) if declared.prepare_messages else None
        return Provider(id=declared.id, wire=WIRES[declared.wire], display=declared.label,
                        base_url=declared.base_url, keys=declared.key_variables,
                        aux_model=declared.aux_model, context_window=declared.context_window,
                        prepare_messages=prepare)
    # (1.6) A transport that names the endpoint it reaches routes there (keys stored for it bind to it); no HTTP
    # client of Hermes' ever sends to a transport's route, so the reserved host stands in when it names none.
    return Provider(id=declared.id, wire=ApiMode.CHAT, display=declared.label,
                    base_url=declared.base_url or f"https://{declared.id}.{INVALID_HOST}",
                    base_url_env=declared.base_url_env, keys=declared.key_variables,
                    auth=SIGNED_IN if declared.sign_in is not None else "plugin", aux_model=declared.aux_model,
                    context_window=declared.context_window,
                    transport=PluginTransport(plugins, entry.id, declared))


class Preparation:
    """An optional transformation for one explicitly chosen chat endpoint."""

    def __init__(self, plugins: Plugins, entry: Entry, declared: ModelProvider) -> None:
        assert declared.prepare_messages is not None
        self.plugins, self.plugin_id, self.ref = plugins, entry.id, declared.prepare_messages
        self.declared = declared
        self.entry = entry
        self.package = package_name(entry.id, entry.path)

    def accepts(self, provider: str, wire: ApiMode, endpoint: Endpoint) -> bool:
        try:
            target = Endpoint.parse(self.declared.base_url)
        except ValueError:
            return False
        return (provider.strip().lower() == self.declared.id and wire is ApiMode.CHAT and endpoint == target
                and not endpoint.userinfo and not target.userinfo and (target.scheme == "https" or target.is_loopback))

    def _check(self) -> None:
        """Verify the current profile, installed copy and enablement before sharing any messages."""
        self.plugins.owner.check()
        found = discover.read(self.entry.path, self.entry.origin)
        if (not found or found.manifest != self.entry.manifest
                or package_name(self.plugin_id, self.entry.path) != self.package
                or state_of(found, Lists.read(self.plugins.store.user()))[0] is not State.ENABLED):
            raise ValueError("Provider plugin changed")

    def _invoke(self, activation: Activation, messages: list[JsonObject], cancel: Cancel) -> list[JsonObject]:
        self._check()
        if activation.package != self.package:
            raise ValueError("Provider plugin was replaced")
        fn = activation.resolve(self.ref)
        # Neither a nested reference held by a slow worker nor a plugin-defined
        # container returned by it can reach the transcript or the HTTP client.
        detached = json.loads(json.dumps(messages, allow_nan=False))
        self._check()
        cancel.check()
        result = fn(detached)
        if not isinstance(result, list):
            raise ValueError("Expected a list of messages")
        # json.dumps alone would silently coerce non-text keys, potentially
        # merging distinct fields. Reject them before detaching plugin types.
        clean = parse_json(json.dumps(to_json(result), allow_nan=False, ensure_ascii=False).encode())
        if not isinstance(clean, list) or not clean:
            raise ValueError("Expected chat messages")
        prepared: list[JsonObject] = []
        for item in clean:
            if not isinstance(item, dict) or item.get("role") not in (
                    "system", "developer", "assistant", "user", "tool", "function"):
                raise ValueError("Expected a chat message")
            prepared.append(item)
        self._check()
        return prepared

    def __call__(self, messages: list[JsonObject], cancel: Cancel, timeout: units.Seconds) -> list[JsonObject]:
        cancel.check()
        activation = self.plugins.activation(self.plugin_id)
        limit = min(self.plugins.hook_timeout or 30.0, timeout)
        if limit <= 0:
            raise ModelError(Classified(Reason.plugin_unavailable, message="No preparation time left.", fallback=False))
        result = call(self._invoke, activation, messages, cancel, deadline=limit, stuck=activation.stuck,
                      name=f"{self.plugin_id}:prepare_messages", cancelled=lambda: cancel.is_set)
        cancel.check()
        if isinstance(result, Failed):
            # Exception text can include the original prompt. A failure here must not
            # forward the unprepared prompt to this endpoint or to a fallback.
            reason = "timed out" if result.timed_out else "failed"
            message = f"Message preparation for plugin {self.plugin_id} {reason}."
            raise ModelError(Classified(Reason.plugin_unavailable, message=message, fallback=False))
        return result


class PluginTransport:
    """`hermes.model.Transport` for one plugin provider."""

    def __init__(self, plugins: Plugins, plugin_id: str, declared: ModelProvider) -> None:
        self.plugins, self.plugin_id, self.declared = plugins, plugin_id, declared

    def __call__(self, route: Route, request: ChatRequest, cancel: Cancel, /) -> Iterable[Mapping[str, Any]]:
        assert self.declared.transport is not None
        activation = self.plugins.activation(self.plugin_id)
        try:
            fn = activation.resolve(self.declared.transport)
        except Unavailable as missing:
            raise _error(Reason.plugin_unavailable, f"plugin {self.plugin_id} is unavailable ({missing.stage}: "
                                                    f"{missing.reason})") from None
        timeout = request.timeout or route.timeouts.read
        call = self._call(route, request, cancel, timeout)
        return _pump(fn, call, cancel, timeout, activation.stuck, f"{self.plugin_id}:{self.declared.transport}")

    def _call(self, route: Route, request: ChatRequest, cancel: Cancel, timeout: float) -> ProviderCall:
        from hermes_plugin.provider import Credential, ProviderCall, Reasoning

        handle = self.plugins.activation(self.plugin_id).handle
        credential = None
        if route.credential is not None:
            # (1.6) A key read from one of the provider's `keys` variables is an `api_key`, as a pool row of it is.
            kind = "api_key" if route.credential.source.startswith("env:") else str(route.credential.kind)
            credential = self._stored(route.credential.row_id) or Credential(
                kind=kind, secret=route.credential.secret.reveal(), extra={"source": route.credential.source})
        reasoning = Reasoning(route.reasoning.enabled, route.reasoning.effort or "") if route.reasoning else None
        model = self.declared.aliases.get(route.model, route.model)
        return ProviderCall(
            provider=route.provider, model=model, messages=request.messages, tools=request.tools, plugin=handle,
            session_id=request.session_id or "", purpose=route.purpose.value, task=route.task or "",
            max_tokens=request.max_tokens, temperature=request.temperature, reasoning=reasoning,
            response_format=request.response_format, cache_ttl=request.cache_ttl, timeout=float(timeout),
            credential=credential, environ=self.environ(), cancelled=lambda: cancel.is_set,
            base_url=route.endpoint.url if self.declared.base_url else "")

    def _stored(self, row_id: str | None) -> Credential | None:
        """The pool row the route chose, as the plugin stored it; refreshed first (once, under the store's lock,
        so several processes refresh it once) when it is within `REFRESH_MARGIN` of its `expires_at`."""
        from hermes.model.credentials import AuthStore

        if row_id is None:
            return None
        store = AuthStore.at(self.plugins.home.path)
        stored = _credential(store.read().rows(self.declared.id), row_id)
        if stored is None or self.declared.refresh is None or not _due(stored):
            return stored
        return self._refresh(store, row_id) or stored

    def _refresh(self, store: Any, row_id: str) -> Credential | None:
        found = signin.Found(self.plugins, self.plugin_id, self.declared)
        fresh: list[Credential] = []

        def change(document: dict[str, Any]) -> None:
            rows = document.get("credential_pool", {}).get(self.declared.id, [])
            row = next((r for r in rows if isinstance(r, dict) and r.get("id") == row_id), None)
            current = signin.credential_of(row) if row is not None else None
            if current is None or not _due(current):
                fresh.extend([current] if current else [])
                return
            try:
                renewed = signin.refreshed(found, current)
            except signin.SignInError as error:
                self.plugins.activation(self.plugin_id).handle.log.warning("%s", error)
                return
            assert row is not None
            _store_back(row, signin.row_fields(found, renewed, str(row.get("label") or "")), renewed)
            fresh.append(renewed)

        store.transact(change)
        return fresh[0] if fresh else None

    def environ(self) -> dict[str, str]:
        """The child allowlist over the profile's environment, plus the names the provider declares."""
        from hermes.tools.exec import child_environ

        base = {**self.plugins.environ, **self.plugins.store.env().raw}
        return child_environ(base, self.declared.env)


REFRESH_MARGIN = 120.0  # seconds before `expires_at` a stored plugin credential is refreshed


def _credential(rows: Iterable[Any], row_id: str) -> Credential | None:
    row = next((r for r in rows if r.id == row_id), None)
    return signin.credential_of(dict(row.raw)) if row is not None else None


def _store_back(row: dict[str, object], fields: Mapping[str, object], credential: Credential) -> None:
    """Write a refreshed credential's *fields* (`signin.row_fields`: the previous Hermes' row shape) into its pool
    *row* in place. A row an earlier build wrote (every plugin field under `plugin_extra`, an ISO `expires_at`) is
    rewritten in that shape too. The row's `source` (how it was signed in) stays unless the plugin names another."""
    if "source" not in credential.extra and row.get("source"):
        fields = {k: v for k, v in fields.items() if k != "source"}
    row.update(fields)
    row.pop("plugin_extra", None)
    if "expires_at_ms" in fields:
        row.pop("expires_at", None)


def _due(credential: Credential) -> bool:
    return credential.expires_at is not None and credential.expires_at - time.time() < REFRESH_MARGIN


def _pump(fn: Any, call: ProviderCall, cancel: Cancel, timeout: float, stuck: Any, name: str
          ) -> Iterator[Mapping[str, Any]]:
    """The transport's chunks, produced on a worker thread; raises `Cancelled`, or `ModelError` for a raise,
    a non-dict chunk, or *timeout* seconds without one."""
    if stuck.count() >= MAX_STUCK:
        raise _error(Reason.plugin_unavailable,
                     f"{MAX_STUCK} earlier calls into the plugin never returned; restart Hermes")
    chunks: queue.Queue[Any] = queue.Queue(maxsize=256)
    closed = threading.Event()
    request = replace(call, cancelled=lambda: closed.is_set() or call.cancelled())
    worker = threading.Thread(target=_produce, args=(fn, request, chunks), name=f"hermes-plugin:{name}", daemon=True)
    worker.start()
    try:
        waited_since = time.monotonic()
        while True:
            if cancel.is_set:
                raise Cancelled(cancel.reason or "interrupted")
            try:
                item = chunks.get(timeout=_POLL)
            except queue.Empty:
                if time.monotonic() - waited_since > timeout:
                    raise _error(Reason.timeout, f"the provider sent nothing for {timeout:.0f} s") from None
                continue
            waited_since = time.monotonic()
            if item is _DONE:
                return
            if isinstance(item, ModelError):
                raise item
            yield item
    finally:
        # A rejected chunk or an early end to parsing can strand a producer on
        # a full queue. Wake it before counting any truly unresponsive worker.
        closed.set()
        chunks.shutdown(immediate=True)
        worker.join(0.5)
        if worker.is_alive():
            stuck.add(worker)


def _produce(fn: Any, call: ProviderCall, chunks: queue.Queue[Any]) -> None:
    def stream() -> ModelError | None:
        try:
            for chunk in fn(call):
                if call.cancelled():
                    break
                if not isinstance(chunk, Mapping):
                    return _error(Reason.format_error,
                                  f"the plugin's transport yielded {type(chunk).__name__}, not a dict")
                chunks.put(dict(chunk))
        except BaseException as error:
            # Exception formatting can itself raise or hang. It shares this
            # worker's read deadline and must never run on the consuming turn.
            return _translate(error)
        return None

    failure = call_in_worker(stream)
    if isinstance(failure, Failed):
        failure = ModelError(Classified(Reason.unknown, None, "Unreadable plugin transport error", fallback=False))
    try:
        chunks.put(failure or _DONE)
    except queue.ShutDown:
        return


_SAID = 1000  # characters of a plugin's own account of a failure shown to the user (`main`'s GeminiAPIError cut)


def _translate(error: BaseException) -> ModelError:
    from hermes_plugin.provider import ProviderError

    if isinstance(error, ModelError):
        # Do not hand a plugin-defined exception (or its __str__) to the turn.
        return ModelError(error.classified, attempts=error.attempts, route=error.route, stage=error.stage)
    if isinstance(error, ProviderError):
        reason = Reason(error.reason) if error.reason in Reason.__members__ else Reason.unknown
        wait = None if error.retry_after is None else units.seconds(error.retry_after)
        # Preserve explicit fallback refusal even if the plugin overrides __str__.
        message = error.args[0] if len(error.args) == 1 and type(error.args[0]) is str else str(error)
        return ModelError(Classified(reason, error.status, message, wait, fallback=error.fallback is not False,
                                     said=message[:_SAID] if error.as_is is True else ""))
    return _error(Reason.unknown, describe(error))


def _error(reason: Reason, message: str) -> ModelError:
    return ModelError(Classified(reason, None, message))
