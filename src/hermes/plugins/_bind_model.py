"""Plugin model providers as rows of the model layer's provider table (`hermes.model.Catalog`).

A `[[provider]]` with a `wire` is an endpoint like any built-in row. One with a `transport` is a row whose
`Provider.transport` calls the plugin: the model layer folds what it yields as a chat-completions stream,
so recovery, fallback and the transcript treat it as any provider. Rows are made from manifests alone;
the plugin is imported the first time a request goes to one of its providers.

The transport runs on a worker thread and the turn waits on its chunks: the user's interrupt and the read
timeout apply even to plugin code that never returns, and an abandoned worker is counted against the
plugin's stuck budget (`_call.MAX_STUCK`), as for every other plugin call.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from hermes.model import ApiMode, Cancelled, Classified, ModelError, Provider, Reason
from hermes.model._catalog import WIRES
from hermes.plugins._call import describe

if TYPE_CHECKING:
    from hermes_plugin import ModelProvider
    from hermes_plugin.provider import ProviderCall

    from hermes.model import Cancel, Catalog, ChatRequest, Route
    from hermes.plugins._host import Plugins

# A transport provider has no HTTP endpoint; its route carries a host under the reserved `.invalid` top-level
# domain (RFC 2606), so no HTTP client can ever reach anything with it.
INVALID_HOST = "plugin.invalid"
_POLL = 0.2
_DONE = object()


def provider_rows(plugins: Plugins) -> tuple[Provider, ...]:
    """The enabled plugins' providers as table rows, in plugin order."""
    rows = []
    for entry, provider in plugins.each_enabled(lambda m: m.providers):
        rows.append(_row(plugins, entry.id, provider))
    return tuple(rows)


def catalog(plugins: Plugins | None, base: Catalog | None = None) -> tuple[Catalog, tuple[str, ...]]:
    """*base* (the shipped table) with the profile's plugin providers; the ids refused because a built-in
    or an earlier plugin has them."""
    from hermes.model import catalog as shipped

    table = base or shipped()
    if plugins is None:
        return table, ()
    rows = provider_rows(plugins)
    return table.with_rows(rows) if rows else (table, ())


def _row(plugins: Plugins, plugin_id: str, declared: ModelProvider) -> Provider:
    if declared.transport is None:
        return Provider(id=declared.id, wire=WIRES[declared.wire], display=declared.label,
                        base_url=declared.base_url, keys=(declared.key_env,) if declared.key_env else (),
                        aux_model=declared.aux_model, context_window=declared.context_window)
    return Provider(id=declared.id, wire=ApiMode.CHAT, display=declared.label,
                    base_url=f"https://{declared.id}.{INVALID_HOST}", auth="plugin", aux_model=declared.aux_model,
                    context_window=declared.context_window,
                    transport=PluginTransport(plugins, plugin_id, declared))


class PluginTransport:
    """`hermes.model.Transport` for one plugin provider."""

    def __init__(self, plugins: Plugins, plugin_id: str, declared: ModelProvider) -> None:
        self.plugins, self.plugin_id, self.declared = plugins, plugin_id, declared

    def __call__(self, route: Route, request: ChatRequest, cancel: Cancel, /) -> Iterable[Mapping[str, Any]]:
        from hermes.plugins._load import Unavailable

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
            credential = Credential(kind=str(route.credential.kind), secret=route.credential.secret.value,
                                    label=getattr(route.credential, "label", "") or "")
        reasoning = Reasoning(route.reasoning.enabled, route.reasoning.effort or "") if route.reasoning else None
        model = self.declared.aliases.get(route.model, route.model)
        return ProviderCall(
            provider=route.provider, model=model, messages=request.messages, tools=request.tools, plugin=handle,
            session_id=request.session_id or "", purpose=route.purpose.value, task=route.task or "",
            max_tokens=request.max_tokens, temperature=request.temperature, reasoning=reasoning,
            response_format=request.response_format, cache_ttl=request.cache_ttl, timeout=float(timeout),
            credential=credential, environ=self.environ(), cancelled=lambda: cancel.is_set)

    def environ(self) -> dict[str, str]:
        """The child allowlist over the profile's environment, plus the names the provider declares."""
        from hermes.tools.exec import child_environ

        base = {**self.plugins.environ, **self.plugins.store.env().raw}
        return child_environ(base, self.declared.env)


def _pump(fn: Any, call: ProviderCall, cancel: Cancel, timeout: float, stuck: Any, name: str
          ) -> Iterator[Mapping[str, Any]]:
    """The transport's chunks, produced on a worker thread; raises `Cancelled`, or `ModelError` for a raise,
    a non-dict chunk, or *timeout* seconds without one."""
    from hermes.plugins._call import MAX_STUCK

    if stuck.count() >= MAX_STUCK:
        raise _error(Reason.plugin_unavailable,
                     f"{MAX_STUCK} earlier calls into the plugin never returned; restart Hermes")
    chunks: queue.Queue[Any] = queue.Queue(maxsize=256)
    worker = threading.Thread(target=_produce, args=(fn, call, chunks), name=f"hermes-plugin:{name}", daemon=True)
    worker.start()
    waited_since = time.monotonic()
    while True:
        if cancel.is_set:
            _abandon(worker, stuck)
            raise Cancelled(cancel.reason or "interrupted")
        try:
            item = chunks.get(timeout=_POLL)
        except queue.Empty:
            if time.monotonic() - waited_since > timeout:
                _abandon(worker, stuck)
                raise _error(Reason.timeout, f"the provider sent nothing for {timeout:.0f} s") from None
            continue
        waited_since = time.monotonic()
        if item is _DONE:
            return
        if isinstance(item, BaseException):
            raise _translate(item) from item
        if not isinstance(item, Mapping):
            raise _error(Reason.format_error, f"the plugin's transport yielded {type(item).__name__}, not a dict")
        yield item


def _produce(fn: Any, call: ProviderCall, chunks: queue.Queue[Any]) -> None:
    try:
        for chunk in fn(call):
            chunks.put(chunk)
            if call.cancelled():
                break
    except BaseException as error:  # every failure of plugin code becomes the turn's error, never the host's
        chunks.put(error)
        return
    chunks.put(_DONE)


def _abandon(worker: threading.Thread, stuck: Any) -> None:
    worker.join(0.5)
    if worker.is_alive():
        stuck.add(worker)


def _translate(error: BaseException) -> ModelError:
    from hermes_plugin.provider import ProviderError

    if isinstance(error, ModelError):
        return error
    if isinstance(error, ProviderError):
        reason = Reason(error.reason) if error.reason in Reason.__members__ else Reason.unknown
        return ModelError(Classified(reason, error.status, str(error), error.retry_after,
                                     fallback=error.fallback is not False))
    return _error(Reason.unknown, describe(error))


def _error(reason: Reason, message: str) -> ModelError:
    return ModelError(Classified(reason, None, message))
