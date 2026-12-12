"""The tools section shared by setup and the standalone command."""

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from hermes.core.config import layers
from hermes.core.home import Home
from hermes.core.text import sanitize_display_text
from hermes.services.setup import tool_providers
from hermes.services.setup.files import Files
from hermes.services.setup.flow import Ctx, Ending, Flow, ask
from hermes.services.setup.steps import Checked, Checklist, Choice, Picked, Tone
from hermes.tools.toolsets import Facts, Table, platform_toolsets, rows
from hermes.tools.toolsets.commands import SUMMARY_PLATFORMS, save_platform

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document


def plugin_table(home: Home, environ: Mapping[str, str]) -> Table:
    """Expose shipped rows once, plus toolsets from this profile's enabled plugins."""
    from hermes.plugins import Plugins, has_any, plugin_toolsets

    table = Table.load()
    if not has_any(home):
        return table
    host = Plugins.open(home, environ)
    try:
        bundled = {t.key for t in table.plugins}
        extra = [t for t in plugin_toolsets(host) if t.key not in bundled]
    finally:
        host.close()
    return Table.load(plugins=(*table.plugins, *extra)) if extra else table


def _enabled(table: Table, config: Mapping[str, object], facts: Facts, platform: str) -> frozenset[str]:
    active = platform_toolsets(table, config, platform, facts, include_default_mcp=False)
    return frozenset(key for key, _, _ in rows(table, platform)
                     if key in active and key not in table.config_only)


def _save(files: Files, table: Table, facts: Facts, previous: dict[str, frozenset[str]],
          selected: frozenset[str]) -> None:
    """Commit one checklist in a single locked update, merging unrelated edits made while it was open."""
    def edit(doc: Document) -> None:
        for platform, before in previous.items():
            config = layers.user_layer(doc.data)
            current = _enabled(table, config, facts, platform)
            offered = frozenset(k for k, _, _ in rows(table, platform))
            after = selected & offered
            updated = ((current - (before - after)) | (after - before)) - table.config_only
            if (updated != current - table.config_only or len(previous) > 1
                    or doc.get(("platform_toolsets", platform)) is None):
                save_platform(doc, table, config, platform, updated)

    files.store.update(edit)


def _configure(ctx: Ctx, files: Files, table: Table, facts: Facts, previous: dict[str, frozenset[str]],
               *, first: bool = False) -> Flow[None]:
    platform = next(iter(previous)) if len(previous) == 1 else None
    label = table.platforms[platform].label if platform else "All platforms"
    choices = [r for r in rows(table, platform) if r[0] not in table.config_only
               and any(table.allowed(r[0], p) for p in previous)]
    before = frozenset().union(*previous.values())
    names = tuple(sanitize_display_text(f"{title}  —  {detail}" if detail else title) for _, title, detail in choices)
    indices = frozenset(i for i, (key, _, _) in enumerate(choices) if key in before)
    picked = yield from ask(Checklist(f"Tools for {label}", names, indices), "tools.checklist")
    assert isinstance(picked, Checked)
    enabled = frozenset(choices[i][0] for i in picked.indices)
    if not first and enabled == before:
        ctx.info(f"No changes to {label}")
        return
    for key in sorted((enabled if first else enabled - before) & tool_providers.CONFIGURABLE):
        if first or tool_providers.needs_setup(ctx, files, key):
            yield from tool_providers.choose(ctx, files, key)
    _save(files, table, facts, previous, enabled)
    ctx.success(f"Saved {label} configuration")


def _metrics(config: Mapping[str, object]) -> str:
    enabled = layers.get(config, "telemetry", "shared_metrics", "enabled")
    send = layers.get(config, "telemetry", "shared_metrics", "send")
    return ("sending to Nous" if send else "collecting locally") if enabled else "off"


def configure(ctx: Ctx, files: Files, *, first: bool = False,
              mcp: Callable[[], None] | None = None) -> Flow[None]:
    """A first install goes straight to each platform's checklist. Returning users pick a section."""
    from hermes.services.setup.wizard import DOCS, telemetry_section

    ctx.say()
    ctx.say("☤ Hermes Tool Configuration", Tone.HEADER)
    ctx.info("Enable or disable tools per platform.", "Tools that need API keys will be configured when enabled.",
             f"Guide: {DOCS}/user-guide/features/tools", None)
    table = plugin_table(Home.at(ctx.home), ctx.environ)
    while True:
        env = {**ctx.environ, **files.store.env().raw}
        config = files.store.load(lookup=env.get).data
        facts = Facts.read(ctx.home, env)
        platforms = ["cli", *(p for p, name in SUMMARY_PLATFORMS if env.get(name))]
        active = {p: _enabled(table, config, facts, p) for p in platforms}
        if first:
            for p in platforms:
                yield from _configure(ctx, files, table, facts, {p: active[p]}, first=True)
            return
        totals = {p: sum(k not in table.config_only for k, _, _ in rows(table, p)) for p in platforms}
        labels = {p: f"Configure {table.platforms[p].label}  ({len(active[p])}/{totals[p]} enabled)"
                  for p in platforms}
        if len(platforms) > 1:
            labels["all"] = "Configure all platforms (global)"
        labels["provider"] = "Reconfigure an existing tool's provider or API key"
        labels["metrics"] = f"Configure shared metrics  ({_metrics(config)})"
        if mcp:
            labels["mcp"] = "Configure MCP server tools"
        labels["done"] = "Done"
        picked = yield from ask(Choice("Select an option:", tuple(labels.values())), "tools.menu")
        assert isinstance(picked, Picked)
        action = list(labels)[picked.index]
        if action == "done":
            ctx.info("Changes take effect on next 'hermes' or gateway restart.")
            return
        if action == "provider":
            yield from tool_providers.reconfigure(ctx, files, table)
        elif action == "metrics":
            yield from telemetry_section(ctx, files)
        elif action == "mcp" and mcp:
            mcp()
        else:
            previous = active if action == "all" else {action: active[action]}
            yield from _configure(ctx, files, table, facts, previous)


def standalone(ctx: Ctx, mcp: Callable[[], None] | None) -> Flow[Ending]:
    files = Files(ctx.home)
    yield from configure(ctx, files, mcp=mcp)
    files.finish()
    return Ending()
