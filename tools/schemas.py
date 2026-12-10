"""The tool list for callers that ask by toolsets: ``get_tool_definitions`` over ``tools.surface``.

A quiet build is memoized per selection, registry generation, config and secrets files, kanban
and delegation context, profile and hosted scope, for 30 seconds (availability can change with no
file changing: a daemon starting, a binary installed). Plugin tools are discovered before the first
build, not at import.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Optional

from tools.registry import registry
from tools.spec import RenderCtx

_MEMO_SECONDS = 30.0
_MEMO_MAX = 8
_memo: dict[tuple, tuple[float, bytes]] = {}
_memo_lock = threading.Lock()
_plugins_discovered = False

# The names the last build resolved: execute_code's sandbox falls back to them.
_last_resolved_tool_names: list[str] = []


def _discover_plugins() -> None:
    global _plugins_discovered
    if not _plugins_discovered:
        from hermes_cli.plugins import discover_plugins
        discover_plugins()
        _plugins_discovered = True


def _file_version(path) -> tuple | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size, stat.st_ino)


def _memo_key(enabled: Optional[list[str]], disabled: Optional[list[str]], defer: bool) -> tuple:
    from hermes_cli.config import get_config_path, get_env_path
    from terminal_backends.hosted_scope import hosted_scope
    from tools.toolsets import _is_delegated_child_context, _is_dispatcher_owned_worker
    return (registry.current_scope_key(), frozenset(enabled) if enabled is not None else None,
            frozenset(disabled) if disabled else None, registry._generation, defer,
            _file_version(get_config_path()), _file_version(get_env_path()),
            bool(os.environ.get("HERMES_KANBAN_TASK")), _is_delegated_child_context(), _is_dispatcher_owned_worker(),
            hosted_scope() is not None)


def get_tool_definitions(enabled_toolsets: Optional[list[str]] = None, disabled_toolsets: Optional[list[str]] = None,
                         quiet_mode: bool = False, skip_tool_search_assembly: bool = False) -> list[dict[str, Any]]:
    """Tool definitions for one API call. ``enabled_toolsets=None`` means all; disabled toolsets are
    subtracted after. ``skip_tool_search_assembly`` returns every enabled tool uncollapsed (the
    Tool Search catalog reads it). Callers get their own list: they append to it."""
    global _last_resolved_tool_names
    from tools import surface
    _discover_plugins()
    defer = not skip_tool_search_assembly
    if not quiet_mode:
        built = surface.build(enabled_toolsets, disabled_toolsets, quiet=False, defer=defer)
        _last_resolved_tool_names = [t["function"]["name"] for t in built.reachable]
        return json.loads(built.wire)
    key = _memo_key(enabled_toolsets, disabled_toolsets, defer)
    now = time.monotonic()
    with _memo_lock:
        hit = _memo.get(key)
    if hit is None or now - hit[0] >= _MEMO_SECONDS:
        built = surface.build(enabled_toolsets, disabled_toolsets, quiet=True, defer=defer)
        hit = (now, built.wire)
        _last_resolved_tool_names = [t["function"]["name"] for t in built.reachable]
        with _memo_lock:
            _memo.pop(key, None)
            while len(_memo) >= _MEMO_MAX:
                _memo.pop(next(iter(_memo)))
            _memo[key] = hit
    # Decoded per call: callers append to and edit what they get, and the memo holds only bytes.
    return json.loads(hit[1])


def _clear_tool_defs_cache() -> None:
    with _memo_lock:
        _memo.clear()


def _rewriter(name: str):
    """``(definition, available names) -> definition | None``: the per-session render of *name*."""
    def rewrite(td: dict[str, Any], available) -> Optional[dict[str, Any]]:
        spec = registry.get_entry(name)
        if spec is None or spec.render is None:
            return td
        from tools.spec import resolve
        fn = resolve(spec.render)(dict(td["function"]), RenderCtx(frozenset(available)))
        return None if fn is None else {**td, "function": fn}
    return rewrite


# The tools whose served schema depends on which other tools the session has.
_DYNAMIC_SCHEMA_REWRITERS = {name: _rewriter(name) for name in (
    "execute_code", "discord", "discord_admin", "browser_cdp", "browser_exec", "browser_vault", "drive_preview",
    "delegate_task", "terminal")}


def get_all_tool_names() -> list[str]:
    return registry.get_all_tool_names()


def get_toolset_for_tool(tool_name: str) -> Optional[str]:
    return registry.get_toolset_for_tool(tool_name)


def get_available_toolsets() -> dict[str, dict]:
    return registry.get_available_toolsets()


def check_toolset_requirements() -> dict[str, bool]:
    return registry.check_toolset_requirements()


def check_tool_availability(quiet: bool = False) -> tuple[list[str], list[dict]]:
    return registry.check_tool_availability(quiet=quiet)


def __getattr__(name: str):
    # ``TOOLSET_REQUIREMENTS`` (banner): which toolsets carry an availability check. Built on access
    # because it reads the registry, which loads the built-in specs.
    if name == "TOOLSET_REQUIREMENTS":
        out: dict[str, dict] = {}
        for spec in registry.get_all_entries():
            row = out.setdefault(spec.toolset, {"name": spec.toolset, "env_vars": [], "check_fn": None,
                                                "setup_url": None, "tools": []})
            row["tools"].append(spec.name)
            row["env_vars"].extend(v for v in spec.requires_env if v not in row["env_vars"])
            if spec.available is not None and row["check_fn"] is None:
                row["check_fn"] = spec.check_fn
        return out
    raise AttributeError(name)


def wait_for_mcp_discovery(timeout: float | None = None) -> None:
    """Block until the background MCP discovery started at process start has registered its tools."""
    from hermes_cli.mcp_startup import wait_for_mcp_discovery as wait
    wait(timeout) if timeout is not None else wait()
