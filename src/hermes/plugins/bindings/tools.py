"""Plugin tools as `ToolSpec` rows: the schema comes from the manifest (no import to build `tools[]`), the
handler is a wrapper that activates the plugin on the first call and runs its function through the call
boundary.

A plugin tool may not take a name a built-in tool or an earlier plugin already has: the clash is dropped
and reported, never an override (`main` gated overrides and was bypassed twice: 3101222312, 12f5624a76).
"""

import json
from collections.abc import Iterable, Mapping
from functools import partial
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes_plugin import Tool

    from hermes.core.home import Home
    from hermes.plugins.runtime.host import Plugins
    from hermes.tools import ToolContext, ToolSpec
    from hermes.tools.toolsets import PluginToolset, Table


def tool_specs(plugins: Plugins, builtin: frozenset[str] = frozenset()) -> tuple[tuple[ToolSpec, ...], list[str]]:
    """Every enabled plugin's tools, and the clashes that were dropped (for doctor and logs)."""
    from hermes.tools import ToolSpec

    taken = set(builtin)
    specs: list[ToolSpec] = []
    clashes: list[str] = []
    for entry, tool in plugins.each_enabled(lambda m: m.tools):
        if tool.name in taken:
            owner = "a built-in tool" if tool.name in builtin else "another plugin's tool"
            clashes.append(f"{entry.id}: tool {tool.name} is not offered: {owner} has that name")
            continue
        taken.add(tool.name)
        schema = {"name": tool.name, "description": tool.description, "parameters": dict(tool.parameters)}
        specs.append(ToolSpec(name=tool.name, toolset=tool.toolset, schema=schema,
                              handler=partial(_run, plugins, entry.id, tool), parallel_safe=tool.parallel_safe,
                              max_result_chars=tool.max_result_chars, third_party=True,
                              available=partial(_available, plugins, entry.id, tool) if tool.available else None))
    return tuple(specs), clashes


def _run(plugins: Plugins, plugin_id: str, tool: Tool, args: Mapping[str, Any], ctx: ToolContext) -> str:
    from hermes_plugin import SettingError, ToolCall, ToolError

    from hermes.plugins.runtime.call import Failed
    from hermes.tools.registry.dispatch import tool_error

    entry = plugins.entry(plugin_id)
    if entry is None or not entry.usable:
        return tool_error(f"{tool.name} belongs to the plugin {plugin_id}, which is disabled. The tool was NOT "
                          "invoked.")
    handle = plugins.activation(plugin_id).handle
    call = ToolCall(name=tool.name, plugin=handle, session_id=ctx.session_id or "", cwd=ctx.cwd,
                    platform=ctx.platform, progress=ctx.progress, surface=ctx.surface or ctx.platform,
                    mask=partial(_browser_mask, ctx))
    result = plugins.call(plugin_id, tool.handler, dict(args), call)
    if isinstance(result, Failed):
        if isinstance(result.error, ToolError | SettingError):  # words for the model: the tool's or a setting's
            return tool_error(str(result.error))
        plugins.activation(plugin_id).handle.log.warning("tool %s failed: %s", tool.name, result.reason)
        return tool_error(f"Tool execution failed in plugin {plugin_id}: {result.reason}")
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, ensure_ascii=False)
    except (TypeError, ValueError):
        return tool_error(f"plugin {plugin_id} returned a {type(result).__name__}, which is not text or JSON")


def _available(plugins: Plugins, plugin_id: str, tool: Tool, ctx: Any) -> bool:
    """A tool's `available(plugin)` check, called while building a surface (it activates the plugin): bounded,
    and False when it fails."""
    assert tool.available is not None
    result = plugins.call(plugin_id, tool.available, plugins.activation(plugin_id).handle, deadline=2.0)
    return result is True


def plugin_toolsets(plugins: Plugins) -> tuple[PluginToolset, ...]:
    """Enabled plugins' toolsets as rows of the toolset table (`hermes.tools.toolsets.PluginToolset`), for
    `hermes tools` and `/tools` to list and switch them as `main` lists plugin toolsets."""
    from hermes.tools.toolsets import PluginToolset

    keys: dict[str, list[str]] = {}
    described: dict[str, str] = {}
    for entry, tool in plugins.each_enabled(lambda m: m.tools):
        keys.setdefault(tool.toolset, []).append(tool.name)
        assert entry.manifest is not None
        described.setdefault(tool.toolset, entry.manifest.description)   # the first plugin that names it
    return tuple(PluginToolset(key, key, tuple(names), description=described[key]) for key, names in keys.items())


def plugin_table(home: Home, environ: Mapping[str, str], *, registered: Iterable[tuple[str, str]] = ()) -> Table:
    """Expose shipped rows once, plus toolsets from this profile's enabled plugins. *registered*: the
    `(toolset, tool)` pairs of the spec rows, so a toolset lists the tools that register into it."""
    from hermes.plugins.runtime.discover import has_any
    from hermes.plugins.runtime.host import Plugins
    from hermes.tools.toolsets import Table

    registered = tuple(registered)
    table = Table.load(registered=registered)
    if not has_any(home):
        return table
    host = Plugins.open(home, environ)
    try:
        bundled = {t.key for t in table.plugins}
        extra = [t for t in plugin_toolsets(host) if t.key not in bundled]
    finally:
        host.close()
    return Table.load(registered=registered, plugins=(*table.plugins, *extra)) if extra else table


def _browser_mask(ctx: ToolContext, text: str) -> str:
    """`ToolCall.redact`: what Hermes' browser tools pass their results through (the conversation's vault fills
    included). The browser package loads only when a plugin asks."""
    from hermes.tools.browser import masker

    return masker(ctx)(text)
