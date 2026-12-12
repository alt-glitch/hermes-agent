"""MCP checklist edits preserve unrelated settings and future-facing exclude patterns."""

import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.mcp import _hide, detail
from hermes.core.config.store import ConfigStore
from hermes.core.redact import Redactor
from hermes.core.text import sanitize_display_text
from hermes.services.setup.menu import Choice, Nav
from hermes.tools.mcp import commands
from hermes.tools.mcp.config import ToolFilter, section

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.mcp import Configure
    from hermes.core.config.yaml import Document


def choose(name: str, tools: tuple[tuple[str, str], ...], selected: set[int]) -> frozenset[int] | None:
    redactor = Redactor()
    labels = [sanitize_display_text(_hide(redactor, f"{tool}  —  {desc}")) for tool, desc in tools]
    picked = Choice(f"Select tools for '{name}'", labels, chosen=set(selected)).pick_many()
    return None if isinstance(picked, Nav) else picked


def updated(current: Mapping[str, Any], names: Sequence[str], chosen: frozenset[int]) -> dict[str, Any]:
    """Keep exclude mode dynamic, including unlisted tools and glob exclusions."""
    filters = ToolFilter.parse(current)
    result = {k: v for k, v in current.items() if k not in ("include", "exclude")}
    if filters.include is not None or not filters.exclude:
        if len(chosen) < len(names):
            result["include"] = [names[i] for i in sorted(chosen)]
        return result
    globs = [name for name in filters.exclude if any(c in name for c in "*?[")]
    checked = {names[i] for i in chosen}
    ignored = set(filters.exclude) - set(globs) - checked
    ignored.update(name for name in names if name not in checked and filters.allows(name))
    if globs or ignored:
        result["exclude"] = globs + sorted(ignored)
    return result


def configure(ctx: Context[Configure]) -> int:
    if not sys.stdin.isatty():
        print("Error: 'hermes mcp configure' requires an interactive terminal.", file=sys.stderr)
        return 1
    name = ctx.args.name
    entry = detail.lookup(ctx, name, "Available")
    return 0 if entry is None else edit(ctx, name, entry)


def edit(ctx: Context[object], name: str, entry: Mapping[str, Any], *, plugin: bool = False) -> int:
    if not detail.writable(ctx, name, plugin=plugin):
        return 1
    print(f"\n  Connecting to '{name}' to discover tools...")
    found = detail.probe(ctx, name, entry)
    if not found.ok:
        print(f"  ✗ Failed to connect: {_hide(Redactor(), found.error)}")
        return 1
    if not found.tools:
        print("  ⚠ Server reports no tools.")
        return 0
    current = section(entry, "tools")
    filters = ToolFilter.parse(current)
    names = [tool for tool, _ in found.tools]
    selected = {index for index, tool in enumerate(names) if filters.allows(tool)}
    print(f"  Currently {len(selected)}/{len(names)} tools enabled for '{name}'.\n")
    chosen = choose(name, found.tools, selected)
    if chosen is None or chosen == selected:
        print("  No changes made.")
        return 0
    result = updated(current, names, chosen)
    actual = ToolFilter.parse(result)
    blocked = sorted(names[i] for i in chosen if not actual.allows(names[i]))
    if blocked:
        print(f"  ⚠ Still excluded by glob: {', '.join(blocked)}")

    def persist(doc: Document) -> None:
        configured = section(doc.data, "mcp_servers").get(name)
        if plugin:
            path = ("plugins", "mcp_tools", name)
            before = section(section(section(doc.data, "plugins"), "mcp_tools"), name)
            override = {k: v for k, v in before.items() if k in ("include", "exclude")}
            if configured is not None or override != current:
                raise commands.Refused(f"Server '{name}' changed during selection. Try again.")
        else:
            if configured != entry:
                raise commands.Refused(f"Server '{name}' changed during selection. Try again.")
            path = ("mcp_servers", name, "tools")
        for key in ("include", "exclude"):
            if key in result:
                doc.set((*path, key), result[key])
            else:
                doc.delete((*path, key))
        if doc.get(path) == {}:
            doc.delete(path)

    try:
        ConfigStore(ctx.home.path).update(persist)
    except (ValueError, OSError) as error:
        print(f"  ✗ {error}")
        return 1
    print(f"  ✓ Updated config: {sum(actual.allows(t) for t in names)}/{len(names)} tools enabled")
    return 0
