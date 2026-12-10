"""The tool registry: built-in specs plus runtime registrations, lookup and dispatch.

Built-in tools are ``ToolSpec`` data in ``tools/specs/`` and load without importing any handler.
Plugins and MCP servers register at runtime (``register()`` keeps the plugin API signature) into
the process-global map or a profile's overlay, and a session can add its own overlay. A handler
is imported the first time it is dispatched.

Plugin ownership rule: a plugin may not replace a tool it does not own unless it passes
``override=True`` AND the operator opted that plugin in (``plugins.entries.<id>.allow_tool_override``);
a different toolset may never shadow a name without ``override=True``. MCP toolsets repave their
own tools on every refresh.
"""

from __future__ import annotations

import inspect
import json
import logging
import sys
import threading
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from typing import Any, Optional

from hermes_constants import hermes_home_key, normalize_scope
from tools.context import hosted_tool_refusal, run_async
from tools.spec import RenderCtx, ToolSpec, ref_module, resolve, spec_from_schema

logger = logging.getLogger(__name__)

# The entry type other subsystems annotate with.
ToolEntry = ToolSpec

_session_tool_scope: ContextVar[Any] = ContextVar("session_tool_scope", default=None)


@contextmanager
def session_tool_scope(scope):
    """Execution-owned overlay, additive to the profile registry."""
    token = _session_tool_scope.set(scope)
    try:
        yield
    finally:
        _session_tool_scope.reset(token)


def current_session_tool_scope():
    return _session_tool_scope.get()


def _session_slot_key() -> Optional[str]:
    return normalize_scope(_session_tool_scope.get())


# A tool error body only trims runaway interpolated exceptions (static messages are ~115 chars).
_MAX_TOOL_ERROR_CHARS = 2048
_TOOL_ERROR_TRUNCATION_MARKER = "… [truncated]"
_MAX_LOGGED_ERROR_CHARS = 8192


def _bound_error_text(text: str) -> str:
    if len(text) <= _MAX_TOOL_ERROR_CHARS:
        return text
    logger.debug("tool error body truncated for context (%d chars): %s", len(text), text[:_MAX_LOGGED_ERROR_CHARS])
    return text[:_MAX_TOOL_ERROR_CHARS] + _TOOL_ERROR_TRUNCATION_MARKER


def _bound_json_error_result(result: str) -> str:
    """Trim an oversized ``error`` field in a JSON string result: handlers that ``json.dumps`` an
    exception directly bypass ``tool_error``'s cap, and the cap must hold at the dispatch boundary."""
    if len(result) <= _MAX_TOOL_ERROR_CHARS or '"error"' not in result:
        return result
    try:
        payload = json.loads(result)
    except ValueError:
        return result
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, str) or len(error) <= _MAX_TOOL_ERROR_CHARS:
        return result
    payload["error"] = _bound_error_text(error)
    return json.dumps(payload, ensure_ascii=False)


def tool_error(message, **extra) -> str:
    """``'{"error": "<message>", **extra}'`` with the body bounded."""
    return json.dumps({"error": _bound_error_text(str(message)), **extra}, ensure_ascii=False)


def tool_result(data=None, **kwargs) -> str:
    """JSON-encode a dict positional arg *or* keyword arguments (not both)."""
    return json.dumps(data if data is not None else kwargs, ensure_ascii=False)


# A check gets this long and then counts as unavailable. Its thread stays parked, and later checks
# in the same profile answer False at once instead of waiting or starting another: a hung probe
# would otherwise hold a session's first turn before its provider request, silently.
CHECK_DEADLINE_SECONDS = 10.0
_hung: set[tuple[Any, str]] = set()
_reported: set[tuple[Any, str]] = set()
_checks_lock = threading.Lock()


def _report_once(ref: Any, what: str, exc: BaseException | None = None) -> None:
    from agent.secret_scope import UnscopedSecretError

    if isinstance(exc, UnscopedSecretError):
        # Expected at boot under multiplexing: no profile secret scope exists yet, so the check fails closed.
        logger.debug("availability check %s ran with no secret scope; tool unavailable", getattr(ref, "__qualname__", ref))
        return
    with _checks_lock:
        if (key := (ref, what)) in _reported:
            return
        _reported.add(key)
    logger.warning("availability check %s %s; its tools are unavailable", getattr(ref, "__qualname__", ref), what,
                   exc_info=exc is not None and not isinstance(exc, SystemExit))


def check_available(ref: Any) -> bool:
    """One availability verdict, bounded and isolated: a check that raises anything (SystemExit included)
    or does not answer within ``CHECK_DEADLINE_SECONDS`` answers False, reported once. The check runs
    under the caller's context variables (profile and secret scope)."""
    key = (ref, hermes_home_key())
    with _checks_lock:
        if key in _hung:
            return False
    outcome: dict[str, Any] = {}

    def run() -> None:
        try:
            outcome["value"] = bool(resolve(ref)())
        except BaseException as exc:  # health: allow BLE001 -- a check's failure is its own tools' only
            outcome["error"] = exc
        finally:
            with _checks_lock:
                outcome["done"] = True
                _hung.discard(key)

    worker = threading.Thread(target=copy_context().run, args=(run,), name="availability-check", daemon=True)
    worker.start()
    worker.join(CHECK_DEADLINE_SECONDS)
    with _checks_lock:
        if not outcome.get("done"):
            _hung.add(key)
    if not outcome.get("done"):
        _report_once(ref, f"did not answer within {CHECK_DEADLINE_SECONDS:.0f}s")
        return False
    if "error" in outcome:
        error = outcome["error"]
        _report_once(ref, f"raised {type(error).__name__}", error)
        return False
    return outcome["value"]


def is_available(spec: ToolSpec, memo: Optional[dict] = None) -> bool:
    """*spec*'s verdict, shared through *memo* by tools that use the same check in one build."""
    if spec.available is None:
        return True
    if memo is not None and spec.available in memo:
        return memo[spec.available]
    verdict = check_available(spec.available)
    if memo is not None:
        memo[spec.available] = verdict
    return verdict


def _kwargs_accepted_by(handler: Callable, kwargs: dict) -> dict:
    """*kwargs* narrowed to what *handler* declares; all of them when it takes ``**kwargs`` or cannot be
    introspected. A narrow ``handle(args)`` plugin handler must not break on context the dispatcher adds."""
    try:
        parameters = inspect.signature(handler).parameters
    except (TypeError, ValueError):
        return kwargs
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return kwargs
    keyword_kinds = {inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY}
    return {k: v for k, v in kwargs.items() if k in parameters and parameters[k].kind in keyword_kinds}


class _PluginOverridePolicy:
    """Identity-bearing operator opt-in for one plugin generation (unload revokes by identity)."""

    __slots__ = ("allowed",)

    def __init__(self, allowed: bool) -> None:
        self.allowed = bool(allowed)


_OVERRIDE_DENIED_MSG = ("Plugin module {owner!r} cannot override built-in tool {name!r} "
                        "without operator opt-in (allow_tool_override).")


def _overrides_render(overrides: Callable[[], Any], name: str) -> Callable[[dict, RenderCtx], dict]:
    """A plugin's zero-argument ``dynamic_schema_overrides`` as a render: its dict is merged onto the
    schema; one that raises leaves the static schema."""
    def render(fn: dict, _ctx: RenderCtx) -> dict:
        try:
            extra = overrides()
        except (Exception, SystemExit) as exc:
            logger.warning("dynamic_schema_overrides for tool %s raised %s; using static schema", name, exc,
                           exc_info=True)
            return fn
        return {**fn, **extra} if isinstance(extra, dict) else fn
    return render


class ToolRegistry:
    def __init__(self) -> None:
        self._builtin: dict[str, ToolSpec] | None = None
        self._tools: dict[str, ToolSpec] = {}                  # process-global runtime registrations
        self._scoped_tools: dict[str, dict[str, ToolSpec]] = {}  # per profile (and per session) overlays
        self._plugin_override_policy: dict[tuple[Optional[str], str], _PluginOverridePolicy] = {}
        self._plugin_module_scopes: dict[str, set[Optional[str]]] = {}
        self._toolset_aliases: dict[str, str] = {}
        self._lock = threading.RLock()
        # Bumped on every mutation; memoized tool lists key on it.
        self._generation = 0

    # ---- the tables ---------------------------------------------------------------------

    @property
    def builtin(self) -> dict[str, ToolSpec]:
        if self._builtin is None:
            from tools.specs import builtin_specs
            with self._lock:
                if self._builtin is None:
                    self._builtin = {spec.name: spec for spec in builtin_specs()}
        return self._builtin

    @staticmethod
    def current_scope_key() -> str:
        return hermes_home_key()

    def _slot(self, scope: Optional[str], *, create: bool = False) -> dict[str, ToolSpec]:
        scope = normalize_scope(scope)
        if scope is None:
            return self._tools
        if create:
            return self._scoped_tools.setdefault(scope, {})
        return self._scoped_tools.get(scope, {})

    def _merged(self, scope: Optional[str] = None) -> dict[str, ToolSpec]:
        """Built-ins, then global registrations, then one profile's overlay (and, for the implicit
        scope, the current session's overlay): later layers win."""
        merged = {**self.builtin, **self._tools, **self._scoped_tools.get(hermes_home_key(scope), {})}
        if scope is None:
            merged.update(self._scoped_tools.get(_session_slot_key(), {}))
        return merged

    def _lookup(self, name: str, scope_key: Optional[str], *, implicit: bool = False) -> Optional[ToolSpec]:
        if implicit and name in (session := self._scoped_tools.get(_session_slot_key(), {})):
            return session[name]
        if name in (scoped := self._scoped_tools.get(scope_key, {})):
            return scoped[name]
        return self._tools.get(name) or self.builtin.get(name)

    def _snapshot_entries(self) -> list[ToolSpec]:
        with self._lock:
            return list(self._merged(None).values())

    def get_entry(self, name: str, *, scope: Optional[str] = None) -> Optional[ToolSpec]:
        """The active profile's spec by name, falling back to global and built-in."""
        with self._lock:
            return self._lookup(name, scope or self.current_scope_key(), implicit=scope is None)

    def snapshot_registration(self, name: str, *, scope: Optional[str] = None) -> Optional[ToolSpec]:
        """The runtime registration in exactly that slot (no fallback, no built-ins)."""
        with self._lock:
            return self._slot(scope).get(name)

    def get_all_entries(self) -> list[ToolSpec]:
        return self._snapshot_entries()

    def get_all_tool_names(self) -> list[str]:
        return sorted(spec.name for spec in self._snapshot_entries())

    def get_registered_toolset_names(self) -> list[str]:
        return sorted({spec.toolset for spec in self._snapshot_entries()})

    def get_tool_names_for_toolset(self, toolset: str) -> list[str]:
        return sorted(spec.name for spec in self._snapshot_entries() if spec.toolset == toolset)

    def get_tool_to_toolset_map(self) -> dict[str, str]:
        return {spec.name: spec.toolset for spec in self._snapshot_entries()}

    def get_schema(self, name: str) -> Optional[dict]:
        spec = self.get_entry(name)
        return dict(spec.schema) if spec else None

    def get_toolset_for_tool(self, name: str) -> Optional[str]:
        spec = self.get_entry(name)
        return spec.toolset if spec else None

    def get_emoji(self, name: str, default: str = "⚡") -> str:
        spec = self.get_entry(name)
        return (spec.emoji if spec else "") or default

    def get_max_result_size(self, name: str, default: float) -> int | float:
        spec = self.get_entry(name)
        return default if spec is None or spec.max_result_chars is None else spec.max_result_chars

    def get_deadline_floor(self, name: str, args: dict) -> Optional[float]:
        """Seconds one call may legitimately block, as the tool declares it; None when it declares
        nothing or the declaration fails (a plugin's broken floor must not take dispatch down)."""
        spec = self.get_entry(name)
        if spec is None or spec.deadline_floor is None:
            return None
        try:
            value = float(resolve(spec.deadline_floor)(args if isinstance(args, dict) else {}) or 0)
        except Exception:
            logger.warning("Tool %s: deadline_floor() failed; ignoring", name, exc_info=True)
            return None
        return value if 0 < value < float("inf") else None

    def is_builtin(self, entry: ToolSpec) -> bool:
        """A tool Hermes ships: defined in the ``tools`` package and not an MCP server's tool."""
        return not entry.toolset.startswith("mcp-") and ref_module(entry.handler).partition(".")[0] == "tools"

    # ---- toolset aliases ----------------------------------------------------------------

    def register_toolset_alias(self, alias: str, toolset: str) -> None:
        with self._lock:
            existing = self._toolset_aliases.get(alias)
            if existing and existing != toolset:
                logger.warning("Toolset alias collision: '%s' (%s) overwritten by %s", alias, existing, toolset)
            self._toolset_aliases[alias] = toolset
            self._generation += 1

    def get_registered_toolset_aliases(self) -> dict[str, str]:
        with self._lock:
            return dict(self._toolset_aliases)

    def get_toolset_alias_target(self, alias: str) -> Optional[str]:
        with self._lock:
            return self._toolset_aliases.get(alias)

    def _drop_aliases_if_empty(self, toolset: str) -> None:
        if any(spec.toolset == toolset for slot in (self._tools, *self._scoped_tools.values()) for spec in slot.values()):
            return
        for alias in [a for a, target in self._toolset_aliases.items() if target == toolset]:
            del self._toolset_aliases[alias]

    # ---- plugin ownership ---------------------------------------------------------------

    def register_plugin_override_policy(self, module_namespace: str, allowed: bool, *,
                                        scope: Optional[str] = None) -> _PluginOverridePolicy:
        scope = normalize_scope(scope)
        with self._lock:
            policy = _PluginOverridePolicy(allowed)
            self._plugin_override_policy[(scope, module_namespace)] = policy
            self._plugin_module_scopes.setdefault(module_namespace, set()).add(scope)
            return policy

    def snapshot_plugin_override_policy(self, module_namespace: str, *,
                                        scope: Optional[str] = None) -> Optional[_PluginOverridePolicy]:
        with self._lock:
            return self._plugin_override_policy.get((normalize_scope(scope), module_namespace))

    def restore_plugin_override_policy(self, module_namespace: str, current: _PluginOverridePolicy,
                                       previous: Optional[_PluginOverridePolicy], *,
                                       scope: Optional[str] = None) -> bool:
        key = (normalize_scope(scope), module_namespace)
        with self._lock:
            if self._plugin_override_policy.get(key) is not current:
                return False
            if previous is None:
                self._plugin_override_policy.pop(key, None)
            else:
                self._plugin_override_policy[key] = previous
            return True

    def _override_allowed(self, scope: Optional[str], owner: str) -> bool:
        policy = self._plugin_override_policy.get((scope, owner))
        if policy is None and scope is not None:
            policy = self._plugin_override_policy.get((None, owner))
        return bool(policy and policy.allowed)

    def _plugin_namespace_of_module(self, module: str) -> Optional[str]:
        with self._lock:
            matches = [ns for ns in self._plugin_module_scopes if module == ns or module.startswith(f"{ns}.")]
        if matches:
            return max(matches, key=len)
        # A module of a plugin still loading (no policy recorded yet) is plugin code all the same.
        return ".".join(module.split(".")[:2]) if module.startswith("hermes_plugins.") else None

    def _plugin_scope_of(self, owner: str) -> Optional[str]:
        with self._lock:
            scopes = self._plugin_module_scopes.get(owner)
            if not scopes:
                return None
            if (active := self.current_scope_key()) in scopes:
                return active
            if len(scopes) == 1:
                return next(iter(scopes))
        raise PermissionError(f"Plugin module {owner!r} is active in multiple profiles and cannot "
                              "register outside one of those scopes.")

    def plugin_scope_for_module(self, module_namespace: str) -> Optional[str]:
        owner = self._plugin_namespace_of_module(module_namespace)
        return self._plugin_scope_of(owner or module_namespace)

    def plugin_scope_for_callable(self, callback: Callable) -> Optional[str]:
        module = ref_module(callback)
        return self.plugin_scope_for_module(module) if module else None

    @staticmethod
    def _caller_module() -> str:
        """Module of the registry method's caller: ``deregister`` gets only a name, so the frame is
        the only witness of who asks."""
        return sys._getframe(2).f_globals.get("__name__", "") or ""

    # ---- registration -------------------------------------------------------------------

    def register(self, name: str, toolset: str, schema: dict, handler: Callable,
                 check_fn: Callable | None = None, requires_env: list | None = None, is_async: bool = False,
                 description: str = "", emoji: str = "", max_result_size_chars: float | None = None,
                 dynamic_schema_overrides: Callable | None = None, override: bool = False,
                 scope: Optional[str] = None, execution_timeout: float | None = None,
                 compat_args: Iterable[str] = (), self_checked_args: Iterable[str] = (),
                 deadline_floor: Callable | None = None, default_platforms: Iterable[str] = ()) -> None:
        """Register a runtime tool (plugin or MCP). ``override=True`` opts a plugin into replacing an
        existing tool; a plugin also needs the operator's opt-in to replace one it does not own."""
        caller = self._caller_module()
        builtin = self.builtin.get(name)
        if builtin is not None and builtin.toolset == toolset and caller.startswith("tools."):
            return  # a built-in module re-declaring its own spec
        spec = spec_from_schema(
            name, toolset, schema, handler, available=check_fn, is_async=is_async,
            requires_env=tuple(requires_env or ()), emoji=emoji, max_result_chars=max_result_size_chars,
            render=_overrides_render(dynamic_schema_overrides, name) if dynamic_schema_overrides else None,
            deadline_floor=deadline_floor, compat_args=frozenset(compat_args),
            self_checked_args=frozenset(self_checked_args), execution_timeout=execution_timeout,
            default_platforms=frozenset(map(str, default_platforms)),
            summary=description if description and description != schema.get("description") else None)
        owner = self._plugin_namespace_of_module(caller) or self._plugin_namespace_of_module(ref_module(handler))
        if scope is None and owner is not None:
            scope = self._plugin_scope_of(owner)
        scope = normalize_scope(scope)
        with self._lock:
            target = self._slot(scope, create=True)
            existing = self._lookup(name, scope)
            denied = owner is not None and not self._override_allowed(scope, owner)
            shadows_global = owner is not None and scope is not None and name not in target and (
                name in self._tools or name in self.builtin)
            if shadows_global:
                if not override:
                    logger.error("Tool registration REJECTED: plugin %r attempted to shadow global tool %r "
                                 "without override=True", owner, name)
                    return
                if denied:
                    raise PermissionError(_OVERRIDE_DENIED_MSG.format(owner=owner, name=name))
            if existing is not None and existing.toolset != toolset:
                if not override:
                    logger.error("Tool registration REJECTED: '%s' (toolset '%s') would shadow existing tool from "
                                 "toolset '%s'. Pass override=True to register() if the replacement is intentional, "
                                 "or deregister the existing tool first.", name, toolset, existing.toolset)
                    return
                if denied:
                    logger.error("Tool registration REJECTED: plugin %r attempted to override built-in tool %r "
                                 "(existing toolset %r) without operator opt-in. Set "
                                 "plugins.entries.<plugin_id>.allow_tool_override: true in config.yaml to allow it.",
                                 owner, name, existing.toolset)
                    raise PermissionError(_OVERRIDE_DENIED_MSG.format(owner=owner, name=name))
                logger.info("Tool '%s': toolset '%s' overriding existing toolset '%s' (override=True opt-in)",
                            name, toolset, existing.toolset)
            target[name] = spec
            self._generation += 1

    def deregister(self, name: str, *, scope: Optional[str] = None) -> None:
        """Remove a runtime tool. A plugin may only remove its own tools in its own profile scope,
        unless the operator opted it in; ``mcp-*`` toolsets repave their own tools freely."""
        caller = self._caller_module()
        owner = self._plugin_namespace_of_module(caller)
        owner_scope = self._plugin_scope_of(owner) if owner is not None else None
        scope = normalize_scope(scope)
        with self._lock:
            if owner is not None and scope is not None and scope != owner_scope:
                raise PermissionError(f"Plugin module {caller!r} cannot deregister tools outside its own profile scope.")
            if scope is None:
                scope = owner_scope
            target = self._slot(scope)
            spec = target.get(name)
            if spec is None:
                if scope is not None and owner is not None and (name in self._tools or name in self.builtin):
                    raise PermissionError(f"Scoped plugin module {caller!r} cannot deregister process-global tool "
                                          f"{name!r}; register a scoped override instead.")
                return
            if not spec.toolset.startswith("mcp-") and owner is not None:
                spec_owner = self._plugin_namespace_of_module(ref_module(spec.handler))
                if spec_owner != owner and not self._override_allowed(owner_scope, owner):
                    logger.error("Tool deregistration REJECTED: plugin %r attempted to remove tool %r (toolset %r) it "
                                 "does not own, without operator opt-in. Set plugins.entries.%s.allow_tool_override: "
                                 "true in config.yaml to allow it.", caller, name, spec.toolset, caller)
                    raise PermissionError(f"Plugin module {caller!r} cannot deregister tool {name!r} (toolset "
                                          f"{spec.toolset!r}) without operator opt-in (allow_tool_override).")
            del target[name]
            if scope is not None and not target:
                self._scoped_tools.pop(scope, None)
            self._drop_aliases_if_empty(spec.toolset)
            self._generation += 1

    def move_to_scope(self, names, scope: str) -> None:
        """Hand process-global registrations to *scope*'s overlay (a process that starts serving
        several profiles gives its launch profile's MCP tools to that profile)."""
        with self._lock:
            moved = {name: self._tools.pop(name) for name in names if name in self._tools}
            if moved:
                self._slot(scope, create=True).update(moved)
                self._generation += 1

    def restore_registration(self, name: str, current: ToolSpec, previous: Optional[ToolSpec], *,
                             scope: Optional[str] = None) -> bool:
        """Put back *previous* if *current* is still the registration (identity check: a newer
        registration under the same name must survive an older plugin's unload)."""
        with self._lock:
            target = self._slot(scope, create=True)
            if target.get(name) is not current:
                return False
            if previous is None:
                target.pop(name, None)
            else:
                target[name] = previous
            if normalize_scope(scope) is not None and not target:
                self._scoped_tools.pop(normalize_scope(scope), None)
            self._drop_aliases_if_empty(current.toolset)
            self._generation += 1
        return True

    # ---- definitions --------------------------------------------------------------------

    def get_definitions(self, tool_names: set[str], quiet: bool = False) -> list[dict]:
        """Definitions of the named tools that are available, in name order, rendered as for a
        session that has every registered tool (the argument checks read parameters, not prose)."""
        entries = self._merged(None)
        memo: dict = {}
        ctx = RenderCtx(frozenset(entries))
        out = []
        for name in sorted(tool_names):
            spec = entries.get(name)
            if spec is None or not is_available(spec, memo):
                continue
            if (definition := spec.definition(ctx)) is not None:
                out.append(definition)
        return out

    def definition_for(self, name: str) -> Optional[dict]:
        """*name*'s base definition, before any per-session render, without the availability gate."""
        spec = self.get_entry(name)
        return {"type": "function", "function": {**spec.schema, "name": spec.name}} if spec else None

    # ---- dispatch -----------------------------------------------------------------------

    @staticmethod
    def _normalize_handler_result(name: str, result):
        """A string or the multimodal envelope; anything else becomes a string error so hooks,
        budgets and persistence never get a value they cannot size."""
        if isinstance(result, str):
            return _bound_json_error_result(result)
        if isinstance(result, dict) and result.get("_multimodal") is True and isinstance(result.get("content"), list):
            return result
        result_type = type(result).__name__
        logger.error("Tool %s handler returned unsupported result type: %s", name, result_type)
        return tool_error(f"Tool handler returned unsupported result type: {result_type}",
                          error_type="tool_result_contract", tool=name, result_type=result_type)

    def dispatch(self, name: str, args: dict, *, scope: Optional[str] = None, **kwargs) -> str | dict:
        """Run a tool's handler: async handlers bridged, results normalized, every exception
        returned as ``{"error": ...}``."""
        if refusal := hosted_tool_refusal(name):
            return tool_error(refusal)
        spec = self.get_entry(name, scope=scope)
        if spec is None:
            return tool_error(f"Unknown tool: {name}")
        from tools.arg_validation import check_tool_args, flag_unknown_args
        refusal, unknown, valid = check_tool_args(spec, args)
        if refusal is not None:
            return refusal
        try:
            handler = resolve(spec.handler)
            kwargs = _kwargs_accepted_by(handler, kwargs)
            result = run_async(handler(args, **kwargs)) if spec.is_async else handler(args, **kwargs)
            return flag_unknown_args(self._normalize_handler_result(name, result), name, unknown, valid)
        except (Exception, SystemExit) as e:  # a plugin handler's sys.exit() ends its call, not the host
            logger.exception("Tool %s dispatch error: %s", name, _bound_error_text(str(e)))
            from storage_user_copy import error_type_name
            from tools.results import _sanitize_tool_error
            return tool_error(_sanitize_tool_error(f"Tool execution failed: {error_type_name(e)}: {e}"))

    # ---- toolset views for `hermes tools`, doctor and banners ---------------------------------

    def _toolset_groups(self) -> dict[str, list[ToolSpec]]:
        groups: dict[str, list[ToolSpec]] = {}
        for spec in self._snapshot_entries():
            groups.setdefault(spec.toolset, []).append(spec)
        return groups

    def is_toolset_available(self, toolset: str) -> bool:
        memo: dict = {}
        return any(is_available(s, memo) for s in self._toolset_groups().get(toolset, []))

    def check_toolset_requirements(self) -> dict[str, bool]:
        memo: dict = {}
        return {ts: any(is_available(s, memo) for s in members) for ts, members in sorted(self._toolset_groups().items())}

    def get_available_toolsets(self) -> dict[str, dict]:
        memo: dict = {}
        return {ts: {"available": any(is_available(s, memo) for s in members), "tools": [s.name for s in members],
                     "description": "", "requirements": _unique_env(members)}
                for ts, members in self._toolset_groups().items()}

    def check_tool_availability(self, quiet: bool = False):
        """(available toolsets, unavailable toolset info)."""
        memo: dict = {}
        available, unavailable = [], []
        for ts, members in sorted(self._toolset_groups().items()):
            if any(is_available(s, memo) for s in members):
                available.append(ts)
            else:
                unavailable.append({"name": ts, "env_vars": list(members[0].requires_env),
                                    "tools": [s.name for s in members]})
        return available, unavailable


def _unique_env(entries: list[ToolSpec]) -> list:
    out: list = []
    for spec in entries:
        out.extend(v for v in spec.requires_env if v not in out)
    return out


registry = ToolRegistry()


def invalidate_check_fn_cache() -> None:
    """An availability input changed with no file changing (an MCP server's config, a credential):
    memoized tool lists rebuild."""
    with registry._lock:
        registry._generation += 1
        _verdicts.clear()


def check_fn_cache_epoch() -> int:
    return registry._generation


# Last verdict per check, for the dashboard's non-blocking availability column.
_verdicts: dict[Callable, bool] = {}


def _check_fn_cached(fn: Callable[[], Any]) -> bool:
    _verdicts[fn] = verdict = check_available(fn)
    return verdict


def get_cached_check_fn_result(fn: Callable[[], Any]) -> Optional[bool]:
    return _verdicts.get(fn)


def no_cache_check_fn(fn: Callable) -> Callable:
    """Verdicts are never cached across builds; kept for modules that still decorate their checks."""
    return fn


def discover_builtin_tools() -> list[str]:
    """Load the built-in tool specs (no handler module is imported); returns the spec modules."""
    from tools.specs import SPEC_MODULES
    _ = registry.builtin
    return list(SPEC_MODULES)
