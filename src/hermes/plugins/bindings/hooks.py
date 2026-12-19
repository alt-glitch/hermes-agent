"""`Hooks`: one profile's plugin hooks and the one rule per event (`hermes_plugin.hooks`).

Chat notifications go to one background worker per profile, in order, each hook under the hook deadline: an
observer (a tracing exporter, a push notifier) that is slow or stuck never holds up a turn. Gate, contribute
and transform events run inline under the deadline, because the turn needs their answer. Each failure is
logged once per (plugin, event); `tool.before` fails closed (a safety check that cannot decide blocks).
"""

import dataclasses
import logging
import queue
import threading
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes_plugin.hooks import EVENTS, Block, CuratorEnd, Rewrite, SessionEnd, ToolAfter, ToolBefore, ToolStart

from hermes.plugins.runtime.call import Failed, call
from hermes.plugins.runtime.discover import has_any
from hermes.plugins.runtime.host import Lists, Plugins

if TYPE_CHECKING:
    from hermes_plugin import Ref

    from hermes.core.home import Home
    from hermes.core.ids import SessionId
    from hermes.core.profiles.ownership import ProfileOwner

log = logging.getLogger(__name__)
_STOP = object()


class Hooks:
    def __init__(self, plugins: Plugins) -> None:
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
        result = self.plugins.call(plugin_id, ref, event, self.plugins.activation(plugin_id).handle,
                                   deadline=self.plugins.hook_timeout)
        if isinstance(result, Failed) and (plugin_id, name) not in self._reported:
            self._reported.add((plugin_id, name))
            if name == "curator.end":
                log.warning("plugin %s: %s hook failed", plugin_id, name)
            else:
                log.warning("plugin %s: %s hook failed: %s", plugin_id, name, result.reason)
        return result

    def _gate(self, name: str, event: Any, handlers: list[tuple[str, Ref]]) -> Any:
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


def notify_curator(home: Home, owner: ProfileOwner, folder: Path, dry_run: bool, check: Callable[[], None]) -> None:
    """One short-lived worker, after publication. Observer failure cannot undo a completed review."""
    if isinstance(call(_notify_curator, home, owner, folder, dry_run, check), Failed):
        log.warning("Could not notify plugins of the completed curator report.")


def _notify_curator(home: Home, owner: ProfileOwner, folder: Path, dry_run: bool, check: Callable[[], None]) -> None:
    check()
    local = home.path / "plugins"
    if local.is_symlink() or local.is_junction() or not has_any(home):
        return
    # The worker can serve several profiles. Do not inherit the launcher's
    # project, credentials or plugin instances. Drain synchronously under the
    # normal per-handler deadline before this short-lived process exits.
    with closing(Plugins.open(home, {})) as plugins:
        if plugins.owner != owner or not plugins.any_hooks:
            return
        hooks = plugins.hooks()
        event = CuratorEnd(str(folder), str(folder / "run.json"), str(folder / "REPORT.md"), dry_run)
        for plugin_id, ref in hooks.handlers.get("curator.end", ()):
            check()
            if Lists.read(plugins.store.user()).on(plugin_id):
                check()
                hooks._call(plugin_id, ref, "curator.end", event)


def notify_session_end(home: Home, environ: Mapping[str, str], session_id: SessionId, reason: str) -> None:
    """`session.end` for a conversation that ended while no Session of it was open (a chat's `/new` after the
    server put the conversation away), delivered before this returns."""
    notify_sessions_end(home, environ, (session_id,), reason)


def notify_sessions_end(home: Home, environ: Mapping[str, str], session_ids: Iterable[SessionId], reason: str) -> None:
    """`notify_session_end` for each of *session_ids* (a prune's), the profile's plugins opened once."""
    ids = tuple(session_ids)
    if not ids or not has_any(home):
        return
    with closing(Plugins.open(home, environ)) as plugins:
        if not plugins.any_hooks:
            return
        hooks = plugins.hooks()
        for session_id in ids:
            for plugin_id, ref in hooks.handlers.get("session.end", ()):
                hooks._call(plugin_id, ref, "session.end", SessionEnd(session_id, reason))


class ToolHookBridge:
    """`tool.before` / `tool.start` / `tool.after` in the shape the tool dispatcher asks for (`hermes.tools.ToolHooks`):
    `tool.start` once the call runs (every hook, script and approval let it)."""

    def __init__(self, hooks: Hooks) -> None:
        self.hooks = hooks

    def before(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any]) -> tuple[Any, str]:
        """(new args or None, block reason or "")."""
        if not self.hooks.wants("tool.before"):
            return None, ""
        answer = self.hooks.fire("tool.before", ToolBefore(session_id, call_id, name, dict(args)))
        if isinstance(answer, Block):
            return None, answer.reason
        return (dict(answer.args), "") if isinstance(answer, Rewrite) else (None, "")

    def start(self, event: ToolStart) -> None:
        if self.hooks.wants("tool.start"):
            self.hooks.fire("tool.start", event)

    def after(self, session_id: str, call_id: str, name: str, args: Mapping[str, Any], result: str, status: str,
              duration_ms: int) -> str | None:
        if not (self.hooks.wants("tool.after")):
            return None
        return self.hooks.fire("tool.after", ToolAfter(session_id, call_id, name, dict(args), result, status,
                                                       duration_ms))
