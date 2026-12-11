"""`hermes tools list | enable | disable | --summary`: the text each prints and the config each writes.

The caller (the `cli` package) parses argv and prints; these take the parsed values and return the text.
`change` is the only writer: one locked `ConfigStore.update` that reads the file, decides, and patches
the keys `main` writes (`platform_toolsets.<platform>`, `known_builtin_toolsets.<platform>`,
`known_plugin_toolsets.<platform>`, `agent.disabled_toolsets`, `mcp_servers.<server>.tools.exclude`).
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.tools.toolsets._platform import (
    NO_FACTS,
    Facts,
    disabled_names,
    platform_toolsets,
    saved_list,
    section,
    string_list,
)
from hermes.tools.toolsets._table import Table

if TYPE_CHECKING:
    from hermes.core.config.store import ConfigStore
    from hermes.core.config.yaml import Document

RESET, BOLD, DIM, CYAN = "\033[0m", "\033[1m", "\033[2m", "\033[36m"
RED, GREEN, YELLOW = "\033[31m", "\033[32m", "\033[33m"
# The platforms `hermes tools --summary` covers: the CLI, and each of these whose variable is set.
SUMMARY_PLATFORMS = (("telegram", "TELEGRAM_BOT_TOKEN"), ("discord", "DISCORD_BOT_TOKEN"),
                     ("slack", "SLACK_BOT_TOKEN"), ("whatsapp", "WHATSAPP_ENABLED"))


@dataclass(frozen=True, slots=True)
class _Paint:
    on: bool

    def __call__(self, text: str, *codes: str) -> str:
        return "".join(codes) + text + RESET if self.on else text


@dataclass(frozen=True, slots=True)
class Stripped:
    """An enabled toolset `agent.disabled_toolsets` cuts down without removing."""

    tools: tuple[str, ...]
    by: tuple[str, ...]
    hint: str


def rows(table: Table, platform: str | None = None) -> list[tuple[str, str, str]]:
    """The checklist rows: the configurable toolsets, then plugin toolsets, minus those scoped to other
    platforms when *platform* is given."""
    out = list(table.configurable)
    seen = {key for key, _, _ in out}
    out += [(p.key, p.label, "") for p in table.plugins if p.key not in seen]
    return [r for r in out if platform is None or table.allowed(r[0], platform)]


def label(table: Table, key: str) -> str:
    return next((lbl for k, lbl, _ in rows(table) if k == key), key)


def known_platforms(table: Table) -> frozenset[str]:
    return frozenset(table.platforms) | table.gateway_platforms


def platform_error(table: Table, platform: str, *, color: bool = False) -> str | None:
    """The line `hermes tools` prints for a `--platform` it does not know, else None."""
    if platform in known_platforms(table):
        return None
    valid = ", ".join(sorted(known_platforms(table)))
    return _Paint(color)(f"✗ Unknown platform '{platform}'. Valid: {valid}", RED)


def _entry_tools(table: Table, name: str) -> frozenset[str]:
    """The tools one `agent.disabled_toolsets` entry removes (legacy names and bundle deltas included)."""
    granted = table.grants(name) or frozenset()
    return granted & (table.grants(name, disable=True) or frozenset())


def stripped(table: Table, config: Mapping[str, Any], enabled: frozenset[str]) -> dict[str, Stripped]:
    """Enabled toolsets that some disabled entries cut down; the hint offers `hermes tools enable` only
    when that would clear every entry responsible."""
    disabled = disabled_names(config)
    report: dict[str, Stripped] = {}
    for name in sorted(enabled):
        tools = table.resolve(name) if table.known(name) else frozenset()
        by = {entry: cut for entry in disabled if (cut := tools & (table.grants(entry, disable=True) or frozenset()))}
        if not by:
            continue
        entries = sorted(by)
        clears = all(_entry_tools(table, e) <= tools for e in entries)
        hint = (f"run `hermes tools enable {name}` to restore" if clears
                else f"remove {', '.join(entries)} from agent.disabled_toolsets to restore")
        report[name] = Stripped(tuple(sorted(set().union(*by.values()))), tuple(entries), hint)
    return report


def list_text(table: Table, config: Mapping[str, Any], platform: str, facts: Facts = NO_FACTS, *,
              color: bool = False) -> str:
    """`hermes tools list --platform <platform>` (the platform already checked by `platform_error`)."""
    paint = _Paint(color)
    enabled = platform_toolsets(table, config, platform, facts, include_default_mcp=False)
    cut = stripped(table, config, enabled)
    effective = rows(table, platform)
    builtin = table.configurable_keys
    lines = [f"Built-in toolsets ({platform}):"]

    def show(entries: list[tuple[str, str, str]]) -> None:
        for key, lbl, _ in entries:
            status = paint("✓ enabled", GREEN) if key in enabled else paint("✗ disabled", RED)
            lines.append(f"  {status}  {key}  {paint(lbl, DIM)}")
            if key in cut and key in enabled:
                c = cut[key]
                lines.append(paint(f"      ⚠ {', '.join(c.tools)} removed by agent.disabled_toolsets: "
                                   f"{', '.join(c.by)} ({c.hint})", YELLOW))

    show([r for r in effective if r[0] in builtin])
    if plugin_rows := [r for r in effective if r[0] not in builtin]:
        lines += ["", f"Plugin toolsets ({platform}):"]
        show(plugin_rows)
    if servers := section(config, "mcp_servers"):
        lines += ["", "MCP servers:"]
        lines += [_server_line(paint, str(name), cfg) for name, cfg in servers.items()]
    return "\n".join(lines) + "\n"


def _server_line(paint: _Paint, name: str, cfg: Any) -> str:
    tools = section(cfg, "tools") if isinstance(cfg, Mapping) else {}
    include, exclude = tools.get("include"), tools.get("exclude") or []
    if isinstance(include, list):
        text = f"{name}  [include only: {', '.join(map(str, include)) or '(none)'}]"
    elif exclude:
        text = f"{name}  [excluded: {paint(', '.join(map(str, exclude)), YELLOW)}]"
    else:
        text = f"{name}  {paint('all tools enabled', DIM)}"
    return paint(f"  {text}", DIM)


def summary_text(table: Table, config: Mapping[str, Any], lookup: Callable[[str], str | None],
                 facts: Facts = NO_FACTS, *, color: bool = False) -> str:
    """`hermes tools --summary`: the toolsets each configured platform gets (*lookup* reads the
    environment and `.env`, which decide the configured platforms)."""
    paint = _Paint(color)
    total = len(rows(table))
    platforms = ["cli", *(p for p, var in SUMMARY_PLATFORMS if lookup(var))]
    lines = ["", paint("☤ Tool Summary", CYAN, BOLD), ""]
    for platform in platforms:
        enabled = platform_toolsets(table, config, platform, facts)
        lines.append(paint(f"  {table.platforms[platform].label}", BOLD) + paint(f"  ({len(enabled)}/{total})", DIM))
        lines += [paint(f"    ✓ {label(table, key)}", GREEN) for key in sorted(enabled)]
        if not enabled:
            lines.append(paint("    (none enabled)", DIM))
    return "\n".join(lines) + "\n\n"


# --- writing ---------------------------------------------------------------------------------------


def _put(doc: Document, top: str, key: str, value: Any) -> None:
    """Set `top.key`, replacing a `top` that is not a mapping (a hand-edited list or scalar)."""
    if isinstance(doc.get((top,)), dict):
        doc.set((top, key), value)
    else:
        doc.set((top,), {key: value})


def save_platform(doc: Document, table: Table, config: Mapping[str, Any], platform: str,
                  enabled: frozenset[str]) -> None:
    """Write *enabled* as the platform's saved list, as the `hermes tools` checklist saves it: entries
    that are neither configurable nor a platform composite (MCP servers, custom toolsets) are kept, the
    offered toolsets are recorded, and the toolsets just enabled leave `agent.disabled_toolsets`."""
    enabled = frozenset(ts for ts in enabled if table.allowed(ts, platform))
    drop = (table.configurable_keys | table.plugin_keys | {p.default_toolset for p in table.platforms.values()}
            | set(table.retired) | {"no_mcp"})
    existing = saved_list(section(config, "platform_toolsets").get(platform)) or []
    preserved = {e for e in existing if e not in drop}
    _put(doc, "platform_toolsets", platform, sorted(enabled | preserved))
    if table.plugin_keys:
        _put(doc, "known_plugin_toolsets", platform, sorted(table.plugin_keys))
    _put(doc, "known_builtin_toolsets", platform, sorted(table.configurable_keys))
    agent = config.get("agent")
    newly = enabled - preserved
    if not (isinstance(agent, Mapping) and agent.get("disabled_toolsets") and newly):
        return
    listed = string_list(agent["disabled_toolsets"])
    covered = frozenset(t for ts in newly for t in table.resolve(ts))
    remaining = [ts for ts in listed if ts not in newly and not ((cut := _entry_tools(table, ts)) and cut <= covered)]
    if remaining != listed:
        doc.set(("agent", "disabled_toolsets"), remaining)


def _exclude(doc: Document, server: str, tool: str, *, enable: bool) -> None:
    tools = section(doc.get(("mcp_servers", server)), "tools")
    exclude = [str(t) for t in tools.get("exclude") or []]
    if enable:
        exclude = [t for t in exclude if t != tool]
    elif tool not in exclude:
        exclude.append(tool)
    if isinstance(doc.get(("mcp_servers", server, "tools")), dict):
        doc.set(("mcp_servers", server, "tools", "exclude"), exclude)
    else:
        doc.set(("mcp_servers", server, "tools"), {"exclude": exclude})


def change(store: ConfigStore, table: Table, platform: str, names: Sequence[str], *, enable: bool,
           facts: Facts = NO_FACTS, color: bool = False) -> str:
    """`hermes tools enable|disable NAME... --platform <platform>`: toolset names, or `server:tool` for
    one MCP tool. Returns the lines to print (errors for the names it refused, then what it did)."""
    from hermes.core.config import layers

    paint = _Paint(color)
    lines: list[str] = []
    toolsets = [n for n in names if ":" not in n]
    targets = [n for n in names if ":" in n]
    valid = table.configurable_keys | table.plugin_keys
    unknown = [n for n in toolsets if n not in valid]
    lines += [paint(f"✗ Unknown toolset '{n}'", RED) for n in unknown]
    scoped = [n for n in toolsets if n in valid and not table.allowed(n, platform)]
    lines += [paint(f"✗ Toolset '{n}' is not available on platform '{platform}' "
                    f"(only: {', '.join(sorted(table.restrictions.get(n, ())))})", RED) for n in scoped]
    rejected = {*unknown, *scoped}
    toolsets = [n for n in toolsets if n not in rejected]
    failed: set[str] = set()

    def edit(doc: Document) -> None:
        config = layers.user_layer(doc.data)
        if toolsets:
            enabled = platform_toolsets(table, config, platform, facts, include_default_mcp=False)
            updated = enabled | set(toolsets) if enable else enabled - set(toolsets)
            save_platform(doc, table, config, platform, frozenset(updated))
        servers = section(doc.data, "mcp_servers")
        for target in targets:
            server, _, tool = target.partition(":")
            if not isinstance(servers.get(server), dict):
                failed.add(server)
                continue
            _exclude(doc, server, tool, enable=enable)

    store.update(edit)
    lines += [paint(f"✗ MCP server '{s}' not found in config", RED) for s in sorted(failed)]
    done = [n for n in names if n not in rejected and (":" not in n or n.split(":")[0] not in failed)]
    if done:
        lines.append(paint(f"✓ {'Enabled' if enable else 'Disabled'}: {', '.join(done)}", GREEN))
    return "".join(line + "\n" for line in lines)



_NO_TOOLS = "the agent will have no tools on this platform. Run `hermes tools` to reconfigure."


def saved_warnings(table: Table, config: Mapping[str, Any], *, unloaded: frozenset[str] = frozenset()) -> list[str]:
    """What `hermes config check` says about a saved `platform_toolsets` (`main`'s
    `validate_platform_toolsets`): a name no toolset, MCP server, plugin or platform bundle answers to
    (with the platform's default offered when that one is valid), a toolset scoped to other platforms,
    a value that is not a list, a platform left with no valid toolset, and a section that gives the
    agent no tools at all. A name in *unloaded* (plugins the profile has that are not loaded) is said
    to be that plugin's rather than unknown."""
    saved = section(config, "platform_toolsets")
    if not saved:
        return []
    servers = {str(name) for name in section(config, "mcp_servers")}
    extra = servers | {f"mcp-{name}" for name in servers} | {"no_mcp"}

    def valid(name: str) -> bool:
        return table.known(name) or name in extra

    out: list[str] = []
    total = 0
    for platform, raw in saved.items():
        platform = str(platform)
        default = table.default_toolset(platform)
        default_ok = (valid(default) or table.knows(platform)) and table.allowed(default, platform)
        names = saved_list(raw)
        if names is None:
            total += default_ok
            what = ("a null toolset value" if raw is None else f"invalid toolset value '{raw}'"
                    if isinstance(raw, str) else f"invalid {type(raw).__name__} toolset value")
            fallback = f"falling back to '{default}'" if default_ok else f"falling back to unknown default '{default}'"
            out.append(f"platform '{platform}' has {what} — {fallback}. Run `hermes tools` to configure explicitly.")
            if not default_ok:
                out.append(f"platform '{platform}' has no valid toolsets configured — {_NO_TOOLS}")
            continue
        good = 0
        for name in (n for n in names if n):
            bundle = name == default and table.knows(platform)
            if name in unloaded and not valid(name):
                out.append(f"platform '{platform}' references toolset '{name}' of a plugin that is not loaded "
                           "(written for the previous plugin API; see `hermes plugins list`)")
            elif not (valid(name) or bundle):
                hint = f" — did you mean '{default}'?" if default_ok else ""
                out.append(f"platform '{platform}' references unknown toolset '{name}'{hint}")
            elif table.allowed(name, platform):
                good += 1
            else:
                out.append(f"platform '{platform}' references toolset '{name}' which is not available on this platform")
        total += good
        if not good:
            reason = "is configured with an empty toolset list" if not names else "has no valid toolsets configured"
            out.append(f"platform '{platform}' {reason} — {_NO_TOOLS}")
    if not total:
        out.append("platform_toolsets resolves to zero valid toolsets — the agent will have no tools. "
                   "Run `hermes tools` to reconfigure.")
    return out
