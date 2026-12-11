"""Run with `main`'s Python (cwd = main's checkout): print `main`'s own tables as JSON rows, per surface.

- `slash`: `hermes_cli.commands.COMMAND_REGISTRY`, one row per name (command or alias) per surface it is
  offered on: `cli` unless gateway-only, `gateway` unless CLI-only (or a config gate opens it there),
  `desktop` unless its `desktop` field names a reason it is not offered.
- `tools`: every tool the built-in registry holds after `discover_builtin_tools()`, with its toolset and
  the SHA-256 of its schema (canonical JSON); `toolsets`: `toolsets.TOOLSETS`.
- `providers`: `PROVIDER_REGISTRY` after plugin providers are mirrored in; `signin`: each provider whose
  `auth_type` is not a plain API key, as `<provider>:<auth_type>`.
- `config`: every leaf key of `DEFAULT_CONFIG`, dotted.
- `plugin-hooks`: `VALID_HOOKS` (hook names, also used by shell hooks in config.yaml) and each
  `PluginContext.register_*` method (what a plugin can add).
"""

import hashlib
import inspect
import json
import sys
from pathlib import Path

ROOT = Path.cwd().resolve()


def _where(obj: object) -> str:
    try:
        path = Path(inspect.getsourcefile(obj) or "").resolve()  # type: ignore[arg-type]
        line = inspect.getsourcelines(obj)[1]  # type: ignore[arg-type]
        return f"{path.relative_to(ROOT).as_posix()}:{line}"
    except (TypeError, OSError, ValueError):
        return ""


def _line_of(path: str, needle: str) -> str:
    for number, text in enumerate((ROOT / path).read_text(encoding="utf-8").splitlines(), 1):
        if needle in text:
            return f"{path}:{number}"
    return path


def slash() -> list[dict[str, str]]:
    from hermes_cli.commands import COMMAND_REGISTRY

    rows = []
    for cmd in COMMAND_REGISTRY:
        surfaces = []
        if not cmd.gateway_only:
            surfaces.append("cli")
        if not cmd.cli_only or cmd.gateway_config_gate:
            surfaces.append("gateway")
        if cmd.desktop in (None, "hidden"):
            surfaces.append("desktop")
        where = _line_of("hermes_cli/commands.py", f'CommandDef("{cmd.name}"')
        for surface in surfaces:
            rows.append({"id": f"/{cmd.name}@{surface}", "label": cmd.description, "where": where})
            for alias in cmd.aliases:
                rows.append({"id": f"/{alias}@{surface}", "label": f"alias of /{cmd.name}", "where": where})
    return rows


def schema_hash(schema: object) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def tools() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    import toolsets
    from tools.registry import discover_builtin_tools, registry

    discover_builtin_tools()
    rows = []
    for entry in sorted(registry._snapshot_entries(), key=lambda e: e.name):
        first = (entry.description or entry.schema.get("description", "")).split("\n")[0][:160]
        rows.append({"id": entry.name, "label": f"[{entry.toolset}] schema {schema_hash(entry.schema)} {first}",
                     "where": _where(entry.handler)})
    sets = [{"id": name, "label": str(spec.get("description", "")) if isinstance(spec, dict) else "",
             "where": _line_of("toolsets.py", f'"{name}"')}
            for name, spec in sorted(toolsets.TOOLSETS.items())]
    return rows, sets


def providers() -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    from hermes_cli.auth import PROVIDER_REGISTRY

    rows, signin = [], []
    for pid in sorted(PROVIDER_REGISTRY):
        p = PROVIDER_REGISTRY[pid]
        plugin = ROOT / "plugins" / "model-providers" / pid
        where = plugin.relative_to(ROOT).as_posix() if plugin.is_dir() else _line_of("hermes_cli/auth.py", f'"{pid}"')
        rows.append({"id": pid, "label": f"{p.name} ({p.auth_type})", "where": where})
        if p.auth_type != "api_key":
            signin.append({"id": f"{pid}:{p.auth_type}", "label": f"{p.name}: {p.auth_type}", "where": where})
    return rows, signin


def config() -> list[dict[str, str]]:
    from hermes_cli.config import DEFAULT_CONFIG

    rows: list[dict[str, str]] = []

    def walk(node: object, prefix: str) -> None:
        if isinstance(node, dict) and node:
            for key, value in node.items():
                walk(value, f"{prefix}.{key}" if prefix else str(key))
        else:
            rows.append({"id": prefix, "label": f"default {json.dumps(node, default=str)[:80]}",
                         "where": "hermes_cli/config_defaults.py"})

    walk(DEFAULT_CONFIG, "")
    return rows


def plugin_hooks() -> list[dict[str, str]]:
    from hermes_cli.plugins import VALID_HOOKS
    from hermes_cli.plugins_context import PluginContext

    rows = [{"id": f"hook:{name}", "label": "plugin and shell hook event",
             "where": _line_of("hermes_cli/plugins.py", f'"{name}"')} for name in sorted(VALID_HOOKS)]
    for name, member in inspect.getmembers(PluginContext, inspect.isfunction):
        if name.startswith("register_"):
            doc = (inspect.getdoc(member) or "").split("\n")[0]
            rows.append({"id": f"ctx:{name}", "label": doc, "where": _where(member)})
    return rows


def main() -> None:
    tool_rows, toolset_rows = tools()
    provider_rows, signin_rows = providers()
    json.dump({"slash": slash(), "tools": tool_rows, "toolsets": toolset_rows, "providers": provider_rows,
               "signin": signin_rows, "config": config(), "plugin-hooks": plugin_hooks()}, sys.stdout)


if __name__ == "__main__":
    main()
