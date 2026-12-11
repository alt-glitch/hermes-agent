"""What an upgrading user's plugins are, and what the rewrite does with them: one table, counts only.

    .venv/bin/python scripts/compat/plugins_table.py --fixtures DIR [--official DIR] [--json OUT]

Reads every profile of every home under --fixtures (read-only: nothing is run, imported or written
there) and prints, per plugin, how many profiles have it installed, enabled and depend on it, for
what (the model provider, a fallback or side-task provider, a toolset, a platform, the memory
provider, hooks), and what the rewrite does with it today. Homes are private: a plugin is named only
when it is in the public official catalog (--official, the hermes-official-plugins checkout); any
other plugin is shown by its kind and a number. Profile names are never printed.

Old-contract plugins are read statically (their manifest and a scan of their Python for
`ctx.register_*` calls), never imported.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from hermes.model import RouteError, RouteRequest, resolve

_YAML = YAML(typ="safe")
_REG = re.compile(r"\b(?:ctx|context)\.register_([a-z_]+)\s*\(")
_HOOK = re.compile(r"register_hook\(\s*['\"]([a-z_]+)['\"]")
_TOOLSET = re.compile(r"toolset\s*=\s*['\"]([A-Za-z0-9_\-]+)['\"]")
_PROVIDER_NAME = re.compile(r"\bname\s*=\s*['\"]([a-z0-9_\-]+)['\"]\s*,\s*(?:aliases|display_name|api_mode)\b")
_PLATFORM = re.compile(r"register_platform\(\s*(?:name\s*=\s*)?['\"]([a-z0-9_\-]+)['\"]")
# Public plugins outside the official catalog that may be named (the operator's own, already in the tree).
PUBLIC = frozenset({"hermes-tern"})
MANIFESTS = ("plugin.toml", "plugin.yaml", "plugin.yml", "plugin.json")
USES = ("provider", "fallback", "toolset", "platform", "memory", "hooks", "tools", "other")


@dataclass
class Plugin:
    """One installed plugin directory as read statically."""

    name: str
    manifest: str
    kind: str
    registers: Counter[str] = field(default_factory=Counter)
    hooks: set[str] = field(default_factory=set)
    providers: set[str] = field(default_factory=set)
    toolsets: set[str] = field(default_factory=set)
    platforms: set[str] = field(default_factory=set)
    mcp: bool = False
    skills: bool = False


def load_yaml(path: Path) -> Any:
    try:
        return _YAML.load(path.read_text(errors="replace"))
    except Exception:
        return None


def read_plugin(path: Path) -> Plugin | None:
    manifest = next((m for m in MANIFESTS if (path / m).is_file()), "")
    if not manifest:
        return None
    meta: Any = {}
    if manifest.startswith("plugin.y"):
        meta = load_yaml(path / manifest) or {}
    elif manifest == "plugin.json":
        try:
            meta = json.loads((path / manifest).read_text())
        except ValueError:
            meta = {}
    name = str(meta.get("name") or path.name) if isinstance(meta, dict) else path.name
    plugin = Plugin(name=name, manifest=manifest, kind=str(meta.get("kind") or "") if isinstance(meta, dict) else "")
    for source in path.rglob("*.py"):
        parts = source.relative_to(path).parts
        if parts[0] in {"tests", "test", "node_modules", ".git", "evals"}:
            continue
        text = source.read_text(errors="replace")
        plugin.registers.update(_REG.findall(text))
        plugin.hooks.update(_HOOK.findall(text))
        plugin.platforms.update(_PLATFORM.findall(text))
        if "register_tool" in text:
            plugin.toolsets.update(_TOOLSET.findall(text))
        plugin.providers.update(_PROVIDER_NAME.findall(text))
    plugin.mcp = (path / "mcp.json").is_file() or (path / ".mcp.json").is_file()
    plugin.skills = (path / "skills").is_dir()
    if not plugin.kind:
        plugin.kind = derive_kind(plugin)
    if plugin.kind == "model-provider" and not plugin.providers:
        plugin.providers.add(plugin.name)
    if plugin.registers["memory_provider"]:
        plugin.providers.discard(plugin.name)
    return plugin


def derive_kind(plugin: Plugin) -> str:
    if plugin.manifest == "plugin.json":
        return "mcp+skills" if plugin.mcp else "skills"
    if plugin.registers["memory_provider"]:
        return "memory"
    if plugin.registers["platform"]:
        return "platform"
    if plugin.providers:
        return "model-provider"
    return "standalone"


def official_names(root: Path | None) -> set[str]:
    names: set[str] = set()
    if root is None:
        return names
    for folder in root.iterdir():
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        names.add(folder.name)
        meta = load_yaml(folder / "plugin.yaml") if (folder / "plugin.yaml").is_file() else None
        if isinstance(meta, dict) and meta.get("name"):
            names.add(str(meta["name"]))
        if (folder / "plugin.json").is_file():
            with contextlib.suppress(ValueError, KeyError):
                names.add(str(json.loads((folder / "plugin.json").read_text())["name"]))
    return names


def profiles(home: Path) -> list[Path]:
    out = [home]
    root = home / "profiles"
    if root.is_dir():
        out += sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    return [p for p in out if (p / "config.yaml").is_file()]


def provider_routes(config: dict[str, Any]) -> tuple[str, set[str]]:
    """The primary provider and every other provider the profile names (fallbacks, side tasks, delegation)."""
    model = config.get("model")
    primary = str(model.get("provider") or "") if isinstance(model, dict) else ""
    others: set[str] = set()
    for entry in config.get("fallback_providers") or []:
        if isinstance(entry, dict) and entry.get("provider"):
            others.add(str(entry["provider"]))
    for key in ("fallback_model", "delegation"):
        section = config.get(key)
        if isinstance(section, dict) and section.get("provider"):
            others.add(str(section["provider"]))
    aux = config.get("auxiliary")
    if isinstance(aux, dict):
        for section in aux.values():
            if isinstance(section, dict) and section.get("provider") not in (None, "", "auto", "main"):
                others.add(str(section["provider"]))
    return primary, others - {primary}


def toolsets_named(config: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for value in (
        (config.get("platform_toolsets") or {}).values() if isinstance(config.get("platform_toolsets"), dict) else ()
    ):
        names.update(str(v) for v in value or () if isinstance(v, str))
    if isinstance(config.get("toolsets"), list):
        names.update(str(v) for v in config["toolsets"])
    return names


def platforms_named(config: dict[str, Any]) -> set[str]:
    section = config.get("platforms")
    if isinstance(section, dict):
        return {k for k, v in section.items() if not (isinstance(v, dict) and v.get("enabled") is False)}
    return set()


def rewrite_state(path: Path) -> str:
    """What this build does with the directory today."""
    from hermes.plugins.runtime.discover import Origin, port_of, read

    found = read(path, Origin.USER)
    if found is None:
        return "not a plugin"
    if found.previous_api and port_of(path.name) is not None:
        return "loads (shipped port)"
    if found.previous_api:
        return "not loaded (previous API)"
    if found.problems:
        return "invalid"
    return "loads"


def builtin_serves(provider: str) -> bool:
    try:
        resolve(RouteRequest(provider=provider, model="m", base_url=""), {"OPENROUTER_API_KEY": "x"})
    except RouteError as error:
        return "UNSUPPORTED" not in str(getattr(error, "problem", "")).upper()
    return True


def survey(fixtures: Path, official: set[str]) -> dict[str, Any]:
    rows: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "kind": "",
            "official": False,
            "installed": 0,
            "enabled": 0,
            "data": 0,
            "config_only": 0,
            "uses": Counter(),
            "state": Counter(),
        }
    )
    turn = {"profiles": 0, "turn_ok_today": 0, "blocked_by_plugin": 0, "blocked_other": 0}
    feature_loss: Counter[str] = Counter()
    for home in sorted(p for p in fixtures.iterdir() if p.is_dir()):
        for profile in profiles(home):
            config = load_yaml(profile / "config.yaml") or {}
            plugins_cfg = config.get("plugins") if isinstance(config.get("plugins"), dict) else {}
            enabled = set(plugins_cfg.get("enabled") or [])
            named = enabled | set(plugins_cfg.get("disabled") or []) | set((plugins_cfg.get("entries") or {}).keys())
            primary, others = provider_routes(config)
            toolsets, platforms = toolsets_named(config), platforms_named(config)
            memory = (
                str((config.get("memory") or {}).get("provider") or "")
                if isinstance(config.get("memory"), dict)
                else ""
            )
            turn["profiles"] += 1
            installed: dict[str, Plugin] = {}
            for folder in sorted((profile / "plugins").glob("*")) if (profile / "plugins").is_dir() else []:
                if not folder.is_dir() or folder.name.startswith((".", "_")):
                    continue
                plugin = read_plugin(folder)
                if plugin is None:
                    continue
                installed[folder.name] = plugin
                row = rows[plugin.name]
                row["kind"] = plugin.kind
                row["official"] = plugin.name in official or folder.name in official
                row["installed"] += 1
                state = rewrite_state(folder)
                row["state"][state] += 1
                is_on = plugin.name in enabled or folder.name in enabled or plugin.kind == "model-provider"
                row["enabled"] += is_on
                uses = profile_uses(plugin, primary, others, toolsets, platforms, memory, is_on)
                for use in uses:
                    row["uses"][use] += 1
                if not state.startswith("loads") and uses:
                    feature_loss[",".join(sorted(uses))] += 1
            data = profile / "plugin-data"
            for folder in data.glob("*") if data.is_dir() else []:
                if folder.is_dir():
                    rows[folder.name if folder.name in official else _data_owner(folder.name, installed)]["data"] += 1
            for name in named - set(installed) - {p.name for p in installed.values()}:
                if "/" not in name:
                    rows[name]["config_only"] += 1
                    rows[name]["official"] = rows[name]["official"] or name in official
            served = (
                (not primary)
                or builtin_serves(primary)
                or any(
                    primary in p.providers and rewrite_state(profile / "plugins" / d).startswith("loads")
                    for d, p in installed.items()
                )
            )
            if served:
                turn["turn_ok_today"] += 1
            elif any(primary in p.providers for p in installed.values()):
                turn["blocked_by_plugin"] += 1
            else:
                turn["blocked_other"] += 1
    return {"rows": rows, "turn": turn, "feature_loss": feature_loss}


def _data_owner(folder: str, installed: dict[str, Plugin]) -> str:
    return folder if folder in installed else f"data:{folder}"


def profile_uses(
    plugin: Plugin, primary: str, others: set[str], toolsets: set[str], platforms: set[str], memory: str, is_on: bool
) -> set[str]:
    uses: set[str] = set()
    if primary and primary in plugin.providers:
        uses.add("provider")
    if others & plugin.providers:
        uses.add("fallback")
    if not is_on:
        return uses
    if memory and plugin.registers["memory_provider"] and memory in {plugin.name, *plugin.providers}:
        uses.add("memory")
    if toolsets & (plugin.toolsets | {plugin.name}):
        uses.add("toolset")
    if platforms & plugin.platforms:
        uses.add("platform")
    if plugin.hooks:
        uses.add("hooks")
    if plugin.registers["tool"] and "toolset" not in uses:
        uses.add("tools")
    if not uses and (plugin.registers or plugin.mcp or plugin.skills):
        uses.add("other")
    return uses


def render(result: dict[str, Any], official: set[str]) -> str:
    rows = result["rows"]
    anon: dict[str, str] = {}
    counter: Counter[str] = Counter()
    head = (
        "| Plugin | Kind | Official | Installed | Enabled | Data dirs | Config only | Depended on for | Rewrite today |"
    )
    lines = [head, "|---|---|---|---|---|---|---|---|---|"]

    def label(name: str, row: dict[str, Any]) -> str:
        if row["official"] or name in PUBLIC:
            return name
        if name not in anon:
            kind = row["kind"] or "unknown"
            counter[kind] += 1
            anon[name] = f"other {kind} #{counter[kind]}"
        return anon[name]

    order = sorted(
        rows.items(),
        key=lambda kv: (-kv[1]["uses"]["provider"], -sum(kv[1]["uses"].values()), -kv[1]["installed"], kv[0]),
    )
    for name, row in order:
        if name.startswith("data:"):
            continue
        uses = ", ".join(f"{u} {row['uses'][u]}" for u in USES if row["uses"][u]) or "-"
        state = ", ".join(f"{s} {n}" for s, n in row["state"].items()) or "not installed"
        lines.append(
            f"| {label(name, row)} | {row['kind'] or '?'} | {'yes' if row['official'] else 'no'} | "
            f"{row['installed']} | {row['enabled']} | {row['data']} | {row['config_only']} | "
            f"{uses} | {state} |"
        )
    orphan = sum(r["data"] for n, r in rows.items() if n.startswith("data:"))
    turn = result["turn"]
    lines += [
        "",
        f"Profiles: {turn['profiles']}; a turn can reach the configured provider today: "
        f"{turn['turn_ok_today']}; blocked by an unloaded plugin provider: {turn['blocked_by_plugin']}; "
        f"blocked otherwise: {turn['blocked_other']}.",
        f"plugin-data folders whose plugin is not installed in that profile: {orphan}.",
        "Profile x plugin rows that lose something today, by what: "
        + ", ".join(f"{k} {v}" for k, v in sorted(result["feature_loss"].items())),
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--official", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    official = official_names(args.official)
    result = survey(args.fixtures, official)
    print(render(result, official))
    if args.json:
        args.json.write_text(
            json.dumps(result, default=lambda o: dict(o) if isinstance(o, Counter) else str(o), indent=1)
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
