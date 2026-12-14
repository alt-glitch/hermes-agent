"""`hermes plugins ...`: the command surface (help pages in `contracts/cli/hermes__plugins*.txt`).

Wording follows `main`'s where the command means the same thing under API 1 (`hermes_cli/plugins_cmd*.py`);
commands built on `main`'s old contract (update feeds, idle tasks, packs, adopt) say what replaced them.
Install, update, validate and doctor are in `installation.commands`.
"""

import json
import sys
from typing import TYPE_CHECKING, Any

from hermes.plugins import requirements
from hermes.plugins.installation.commands import (
    check_updates,
    doctor,
    install,
    install_plugin,
    update,
    update_plugins,
    validate,
)
from hermes.plugins.scope import left_out

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes_plugin import Manifest

    from hermes.cli.context import Context
    from hermes.core.home import Home
    from hermes.plugins.runtime.host import Plugins

__all__ = [
    "adopt", "auto_update", "browse", "capabilities", "check_updates", "config", "disable", "doctor", "enable",
    "enable_plugin", "idle_tasks", "install", "install_plugin", "interactive", "list_", "pack", "prepare", "remove",
    "search", "show", "trust_update_url", "update", "update_plugins", "validate",
]

GATEWAY_HINT = ("No running gateway answered. If one is running, restart it for this to take effect:\n"
                "  hermes gateway restart")


def unknown(name: str) -> str:
    if reason := left_out(name):
        return reason
    return (f"No plugin named '{name}'. Run `hermes plugins list` to see the exact names. To add one: "
            "`hermes plugins install <owner/repo>`.")


def _open(ctx: Context) -> Plugins:
    return _plugins(ctx.home, ctx.environ)


def _plugins(home: Home, environ: Mapping[str, str]) -> Plugins:
    from pathlib import Path

    from hermes.plugins.runtime.host import Plugins

    return Plugins.open(home, environ, cwd=Path.cwd())


def _rows(plugins: Plugins, args: Any) -> list[dict[str, str]]:
    rows = []
    for entry in plugins.entries:
        if getattr(args, "enabled", False) and entry.state.value != "enabled":
            continue
        if (getattr(args, "no_bundled", False) or getattr(args, "user", False)) and entry.origin.value == "bundled":
            continue
        manifest = entry.manifest
        rows.append({"name": entry.id, "status": entry.state.value,
                     "version": manifest.version if manifest else "", "description":
                     "; ".join(entry.problems) if entry.problems or not manifest else
                     _unprepared(plugins, entry.id, manifest) or manifest.description,
                     "source": entry.source})
    return rows


def _unprepared(plugins: Plugins, plugin_id: str, manifest: Manifest) -> str:
    """Why an enabled plugin does not load: its Python packages are not prepared for this build ("" when they are,
    or it is not enabled)."""
    from hermes.plugins.installation import prepared

    entry = plugins.entry(plugin_id)
    if entry is None or not entry.usable or not requirements.pins(manifest):
        return ""
    missing = requirements.unmet(manifest, plugins.home, plugins.environ)
    if not missing:
        return ""
    failed = prepared.failure(plugins.home, plugin_id)
    why = f"; the last try failed: {failed.reason}" if failed is not None else ""
    return f"not loaded: needs {', '.join(missing)}{why}. Run `hermes plugins enable {plugin_id}` to prepare them."


def list_(ctx: Context) -> int:
    from hermes.cli.box_table import console_width, table

    plugins = _open(ctx)
    args = ctx.args
    if not plugins.entries:
        print("No plugins installed.\nInstall with: hermes plugins install owner/repo")
        return 0
    rows = _rows(plugins, args)
    if getattr(args, "json", False):
        print(json.dumps(rows, indent=2))
        return 0
    if getattr(args, "plain", False):
        for row in rows:
            print(f"{row['status']:12} {row['source']:8} {row['version']:8} {row['name']}")
        return 0
    if not rows:
        print("No plugins matched the selected filters.")
        return 0
    lines = table("Plugins", ("Name", "Status", "Version", "Description", "Source"),
                  [(r["name"], r["status"], r["version"], r["description"], r["source"]) for r in rows],
                  console_width(ctx.environ))
    print("\n" + "\n".join(lines) + "\n")
    print("Compact view: hermes plugins list --plain\nEnable/disable: hermes plugins enable/disable <name>\n"
          "Plugins are opt-in by default — only 'enabled' plugins load.")
    return 0


def show(ctx: Context) -> int:
    from hermes.plugins.installation import catalog

    name = ctx.args.name
    entry = _open(ctx).entry(name)
    if entry is None:
        catalogued = catalog.find(name)
        if catalogued is None:
            print(unknown(name))
            return 1
        return _show_catalog(catalogued)
    manifest = entry.manifest
    print()
    print(entry.id + (f" v{manifest.version}" if manifest else ""))
    if manifest and manifest.description:
        print(manifest.description)
    print(f"Status: {entry.state.value}")
    print(f"Source: {entry.source}")
    print(f"Path: {entry.path}")
    if entry.origin.value == "port":
        print(f"Stands in for: {ctx.home.path / 'plugins' / entry.id} (written for the previous plugin API; left "
              "as it is, so the previous Hermes still loads it)")
    for problem in entry.problems:
        print(f"Problem: {problem}")
    if manifest is not None:
        print(f"Plugin API: {manifest.api}")
        offers = manifest.contributions()
        print("Contributes: " + (", ".join(f"{n} {kind}" for kind, n in offers.items()) if offers else "(nothing)"))
        if manifest.tools:
            print("Tools: " + ", ".join(t.name for t in manifest.tools))
        if manifest.secrets:
            print("Secrets: " + ", ".join(s.name for s in manifest.secrets))
        if manifest.settings:
            print(f"Settings: {len(manifest.settings)} — see them with hermes plugins config {entry.id}")
        print("Runs in: the Hermes process (plugins run with your permissions)")
    print()
    return 0


def _show_catalog(entry: Any) -> int:
    print(f"{entry.name} [{entry.tier}]" + (f" — {entry.title}" if entry.title else ""))
    print(entry.description)
    print(f"Repo: {entry.repo}" + (f"  Subdir: {entry.subdir}" if entry.subdir else ""))
    print(f"Pinned SHA: {entry.sha}")
    if entry.version:
        print(f"Version: {entry.version}")
    if entry.tools:
        print("Tools: " + ", ".join(entry.tools))
    print(f"Install: hermes plugins install {entry.name}")
    return 0


def enable(ctx: Context) -> int:
    return enable_plugin(ctx.home, ctx.environ, ctx.args.name,
                         allow_tool_override=getattr(ctx.args, "allow_tool_override", False))


def enable_plugin(home: Home, environ: Mapping[str, str], name: str, *, allow_tool_override: bool = False) -> int:
    """`hermes plugins enable NAME`: prints its own report and returns the exit code."""
    from hermes.plugins.installation.ops import PluginOpError
    from hermes.plugins.installation.ops import enable as turn_on

    entry = _plugins(home, environ).entry(name)
    if entry is None:
        print(unknown(name))
        return 1
    if allow_tool_override:
        print("Note: plugin API 1 has no tool overrides; a plugin's tools never replace built-in ones.")
    if entry.state.value == "enabled" and not (entry.manifest and requirements.unmet(entry.manifest, home, environ)):
        print(f"Plugin '{name}' is already enabled.")
        return 0
    try:  # (an enabled plugin whose packages were never prepared for this build gets them here, as its error says)
        turn_on(home, name, environ)
    except PluginOpError as error:
        print(f"Error: {error}")
        return 1
    print(f"✓ Plugin {name} enabled.")
    return 0


def disable(ctx: Context) -> int:
    from hermes.plugins.installation.ops import disable as turn_off

    name = ctx.args.name
    entry = _open(ctx).entry(name)
    if entry is None:
        print(unknown(name))
        return 1
    if entry.state.value == "disabled":
        print(f"Plugin '{name}' is already disabled.")
        return 0
    turn_off(ctx.home, name)
    print(f"⊘ Plugin {name} disabled.")
    print(GATEWAY_HINT)
    return 0


def remove(ctx: Context) -> int:
    from hermes.plugins.installation.ops import PluginOpError
    from hermes.plugins.installation.ops import remove as delete
    from hermes.plugins.runtime.discover import plugins_root
    from hermes.plugins.runtime.handle import data_folder

    name = ctx.args.name
    try:
        delete(ctx.home, name)
    except PluginOpError:
        print(unknown(name))
        return 1
    print()
    print(f"✗ Plugin {name} removed from {plugins_root(ctx.home)}")
    print(f"Its settings and its data folder ({data_folder(ctx.home.path, name)}) are kept.")
    print()
    return 0


def search(ctx: Context) -> int:
    from hermes.plugins.installation import catalog

    found = catalog.search(getattr(ctx.args, "term", "") or "")
    if getattr(ctx.args, "json", False):
        print(json.dumps([{"name": e.name, "tier": e.tier, "category": e.category, "description": e.description,
                           "version": e.version, "sha": e.sha, "tools": list(e.tools)} for e in found], indent=2))
        return 0
    return _catalog_table(ctx, found)


def browse(ctx: Context) -> int:
    from hermes.plugins.installation import catalog

    return _catalog_table(ctx, list(catalog.entries()))


def _catalog_table(ctx: Context, found: list[Any]) -> int:
    from hermes.cli.box_table import console_width, table

    if not found:
        print("No catalog entries matched.")
        return 0
    rows = [(e.name, e.category, e.tier, e.description, f"{e.version} @ {e.sha[:8]}" if e.version else e.sha[:8],
             f"{len(e.tools)} tools" if e.tools else "") for e in found]
    print("\n".join(table("Plugin catalog", ("Name", "Category", "Tier", "Description", "Pin", "Provides"), rows,
                          console_width(ctx.environ))))
    print(f"\n{len(found)} entries. Install one with: hermes plugins install <name>")
    return 0


def config(ctx: Context) -> int:
    from hermes.plugins.runtime.handle import Settings, secret_setting_env

    plugins = _open(ctx)
    name = ctx.args.name
    entry = plugins.entry(name)
    if entry is None or entry.manifest is None:
        print(unknown(name))
        return 1
    manifest = entry.manifest
    if not manifest.settings and not manifest.secrets:
        print(f"{name} declares no settings.")
        return 0
    values = plugins.activation(name).handle.settings if entry.usable else {}
    print(f"{name} settings (config.yaml: plugins.entries.{name}.settings):")
    for setting in manifest.settings:
        problem = values.problem(setting.key) if isinstance(values, Settings) else None
        shown = ("(set in .env)" if setting.type == "secret" else f"refused: {problem}" if problem else
                 json.dumps(values.get(setting.key, setting.default)))
        where = f" [{secret_setting_env(manifest, setting)}]" if setting.type == "secret" else (
            f" [env {setting.env}]" if setting.env else "")
        print(f"  {setting.key} ({setting.type}) = {shown}{where}")
        if setting.description:
            print(f"      {setting.description}")
    for secret in manifest.secrets:
        print(f"  secret {secret.name}" + (f": {secret.description}" if secret.description else ""))
    if not sys.stdin.isatty():
        return 0
    print("Change a setting with: hermes config set plugins.entries.<plugin>.settings.<key> <value>")
    return 0


def capabilities(ctx: Context) -> int:
    plugins = _open(ctx)
    name = getattr(ctx.args, "name", None)
    entries = [e for e in plugins.entries if e.manifest is not None and (name is None or e.id == name)]
    if name is not None and not entries:
        print(unknown(name))
        return 1
    if not entries:
        print("No plugins declare or hold capabilities.")
        return 0
    print("Under plugin API 1 a plugin's capabilities are what its plugin.toml declares (there is nothing "
          "separate to grant):")
    for entry in entries:
        assert entry.manifest is not None
        offers = entry.manifest.contributions()
        print(f"  {entry.id}: " + (", ".join(f"{n} {kind}" for kind, n in offers.items()) or "nothing"))
    return 0


def prepare(ctx: Context) -> int:
    """`hermes plugins prepare [--all-profiles]` (unlisted): what an update runs with the new build."""
    from hermes.plugins.installation import prepared

    def say(line: str) -> None:
        print(line, flush=True)

    if getattr(ctx.args, "all_profiles", False):
        return prepared.every_profile(ctx.home, ctx.environ, say)
    prepared.prepare_enabled(ctx.home, ctx.environ, say)
    return 0


def idle_tasks(ctx: Context) -> int:
    print("No plugin idle tasks have been seeded in this profile.")
    return 0


def auto_update(ctx: Context) -> int:
    state = getattr(ctx.args, "state", None)
    if state is not None:
        print("Unattended plugin updates are not part of this build; update with: hermes plugins update")
        return 1
    print("Plugin auto-update: off (update plugins with `hermes plugins update`)")
    return 0


def adopt(ctx: Context) -> int:
    print(f"Not needed: a plugin directory you placed yourself is listed as installed by hand. To have Hermes "
          f"track where it came from, reinstall it: hermes plugins install <source> --force "
          f"(plugin {ctx.args.name} keeps its settings and data).")
    return 1


def trust_update_url(ctx: Context) -> int:
    print("Plugin API 1 has no self-hosted update feeds; `hermes plugins update` fetches from where the plugin "
          "was installed.")
    return 1


def pack(ctx: Context) -> int:
    print("Plugin packs are not part of this build.")
    return 1


def interactive(ctx: Context) -> int:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Interactive mode requires a terminal.")
        return 1
    return list_(ctx)
