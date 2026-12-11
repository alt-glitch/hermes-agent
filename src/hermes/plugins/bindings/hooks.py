"""`Hooks`: one profile's plugin hooks and the one rule per event (`hermes_plugin.hooks`).

Notify events go to one background worker per profile, in order, each hook under the hook deadline: an
observer (a tracing exporter, a push notifier) that is slow or stuck never holds up a turn. Gate, contribute
and transform events run inline under the deadline, because the turn needs their answer. Each failure is
logged once per (plugin, event); `tool.before` fails closed (a safety check that cannot decide blocks).
"""

from __future__ import annotations

import dataclasses
import logging
import queue
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes_plugin import Ref

    from hermes.plugins.runtime.host import Plugins

log = logging.getLogger(__name__)
_STOP = object()


class Hooks:
    def __init__(self, plugins: Plugins) -> None:
        from hermes_plugin.hooks import EVENTS

        self.plugins = plugins
        self.rules = {name: rule for name, (_cls, rule) in EVENTS.items()}
        self.handlers: dict[str, list[tuple[str, Ref]]] = {}
        for entry, hook in plugins.each_enabled(lambda m: m.hooks):
            self.handlers.setdefault(hook.event, []).append((entry.id, hook.handler))
        self._reported: set[tuple[str, str]] = set()
        self._queue: queue.Queue[Any] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()

    def wants(self, event: str) -> bool:
        return bool(self.handlers.get(event))

    def fire(self, name: str, event: Any) -> Any:
        """Run every hook on *name*; the combined answer per the event's rule (None for notify)."""
        handlers = self.handlers.get(name)
        if not handlers:
            return None
        rule = self.rules[name]
        if rule == "notify":
            self._enqueue(name, event, handlers)
            return None
        if rule == "gate":
            return self._gate(name, event, handlers)
        if rule == "contribute":
            return self._contribute(name, event, handlers)
        return self._transform(name, event, handlers)

    def _call(self, plugin_id: str, ref: Ref, name: str, event: Any) -> Any:
        from hermes.plugins.runtime.call import Failed

        result = self.plugins.call(plugin_id, ref, event, self.plugins.activation(plugin_id).handle,
                                   deadline=self.plugins.hook_timeout)
        if isinstance(result, Failed) and (plugin_id, name) not in self._reported:
            self._reported.add((plugin_id, name))
            log.warning("plugin %s: %s hook failed: %s", plugin_id, name, result.reason)
        return result

    def _gate(self, name: str, event: Any, handlers: list[tuple[str, Ref]]) -> Any:
        from hermes_plugin.hooks import Block, Rewrite

        from hermes.plugins.runtime.call import Failed

        args: Mapping[str, Any] = event.args
        changed = False
        for plugin_id, ref in handlers:
            answer = self._call(plugin_id, ref, name, dataclasses.replace(event, args=args))
            if isinstance(answer, Failed):
                return Block(f"plugin {plugin_id}'s safety check failed ({answer.reason}), so the call was blocked")
            if isinstance(answer, Block):
                return answer
            if isinstance(answer, Rewrite) and isinstance(answer.args, Mapping):
                args, changed = dict(answer.args), True
        return Rewrite(args) if changed else None

    def _contribute(self, name: str, event: Any, handlers: list[tuple[str, Ref]]) -> str:
        parts = [answer.strip() for plugin_id, ref in handlers
                 if isinstance(answer := self._call(plugin_id, ref, name, event), str) and answer.strip()]
        return "\n\n".join(parts)

    def _transform(self, name: str, event: Any, handlers: list[tuple[str, Ref]]) -> str | None:
        result: str | None = None
        for plugin_id, ref in handlers:
            current = event if result is None else dataclasses.replace(event, result=result)
            answer = self._call(plugin_id, ref, name, current)
            if isinstance(answer, str):
                result = answer
        return result

    def _enqueue(self, name: str, event: Any, handlers: list[tuple[str, Ref]]) -> None:
        with self._lock:
            if self._worker is None:
                self._worker = threading.Thread(target=self._drain, name="hermes-plugin-hooks", daemon=True)
                self._worker.start()
        self._queue.put((name, event, tuple(handlers)))

    def _drain(self) -> None:
        while (item := self._queue.get()) is not _STOP:
            name, event, handlers = item
            for plugin_id, ref in handlers:
                self._call(plugin_id, ref, name, event)
            self._queue.task_done()
        self._queue.task_done()

    def close(self, timeout: float = 5.0) -> None:
        """Deliver what is queued (up to *timeout*), then stop the worker."""
        with self._lock:
            worker, self._worker = self._worker, None
        if worker is None:
            return
        self._queue.put(_STOP)
        worker.join(timeout)


class ToolHookBridge:
    """`tool.before` / `tool.after` in the shape the tool dispatcher asks for (`hermes.tools.ToolHooks`)."""

    def __init__(self, hooks: Hooks) -> None:
        self.hooks = hooks

    def before(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any]) -> tuple[Any, str]:
        """(new args or None, block reason or "")."""
        if not self.hooks.wants("tool.before"):
            return None, ""
        from hermes_plugin.hooks import Block, Rewrite, ToolBefore

        answer = self.hooks.fire("tool.before", ToolBefore(session_id, call_id, name, dict(args)))
        if isinstance(answer, Block):
            return None, answer.reason
        return (dict(answer.args), "") if isinstance(answer, Rewrite) else (None, "")

    def after(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any], result: str, status: str,
              duration_ms: int) -> str | None:
        if not (self.hooks.wants("tool.after")):
            return None
        from hermes_plugin.hooks import ToolAfter

        return self.hooks.fire("tool.after", ToolAfter(session_id, call_id, name, dict(args), result, status,
                                                       duration_ms))
