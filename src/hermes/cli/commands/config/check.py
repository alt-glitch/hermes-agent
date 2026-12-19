"""`hermes config check`: the config version, which known environment settings are set, and what
in the saved configuration looks wrong. Read-only: nothing is written, not even a missing file.
"""

import sys
from collections.abc import Mapping
from typing import Any

from hermes.cli.commands.config.read import BOLD, CYAN, DIM, YELLOW, Profile, load
from hermes.core.config import schema
from hermes.core.config.env_settings import env_settings

TYPE_CHECKING = False
if TYPE_CHECKING:
    from hermes.cli.context import Context

# A named map whose user copy, when present, replaces the default entries rather than adding to them.
_OPEN_SECTIONS = frozenset({("moa", "presets")})


def check(ctx: Context) -> int:
    p = load(ctx)
    current, latest = config_version(p), schema.CONFIG_VERSION
    lines = ["", p.paint("📋 Configuration Status", CYAN, BOLD), ""]
    if current >= latest:
        lines.append(f"  Config version: {current} ✓")
    else:
        lines.append(p.paint(f"  Config version: {current} → {latest} (update available)", YELLOW))
    lines += ["", p.paint("  Required:", BOLD), "", p.paint("  Optional:", BOLD)]
    for setting in env_settings():
        tools = f" → {', '.join(setting.tools[:2])}" if setting.tools else ""
        lines.append(
            f"    ✓ {setting.name}" if p.env_value(setting.name) else p.paint(f"    ○ {setting.name}{tools}", DIM)
        )
    missing = missing_options(p.config)
    if missing:
        lines += [
            "",
            p.paint(f"  {len(missing)} new config option(s) available", YELLOW),
            "    Run 'hermes config migrate' to add them",
        ]
    diagnostics = _diagnostics(ctx, p) + _disabled_platforms(p)
    if diagnostics:
        lines += ["", p.paint("  Saved configuration:", BOLD)]
        lines += [p.paint(f"    ⚠ {line}", YELLOW) for line in diagnostics]
    sys.stdout.write("\n".join(lines) + "\n\n")
    return 0


def toolset_warnings(ctx: Context[object], written: Mapping[str, Any]) -> list[str]:
    """The saved `platform_toolsets` judged against this build's toolsets, the bundled plugin toolsets and
    the toolsets of the profile's enabled plugins (`hermes.tools.toolsets.saved_warnings`)."""
    toolsets = written.get("platform_toolsets")
    if not (isinstance(toolsets, dict) and toolsets):
        return []
    from hermes.cli.commands.tools import plugin_table, previous_api_plugins
    from hermes.tools.toolsets import saved_warnings

    return saved_warnings(plugin_table(ctx), written, unloaded=frozenset(previous_api_plugins(ctx)))


def config_version(p: Profile) -> int:
    """`_config_version` of the file as written: a file without one reads 0, a missing file is current."""
    if not (p.home.path / "config.yaml").exists():
        return schema.CONFIG_VERSION
    stamp = p.written.get("_config_version")
    return stamp if isinstance(stamp, int) and not isinstance(stamp, bool) else 0


def missing_options(config: Mapping[str, Any]) -> list[str]:
    """Default options the effective configuration lacks (a section replaced by a non-mapping hides
    its defaults from every reader)."""
    found: list[str] = []

    def walk(defaults: Mapping[str, Any], current: Mapping[str, Any], base: tuple[str, ...]) -> None:
        for key, default in defaults.items():
            if key.startswith("_"):
                continue
            path = (*base, key)
            if key not in current:
                found.append(".".join(path))
            elif isinstance(default, dict) and isinstance(current[key], dict) and path not in _OPEN_SECTIONS:
                walk(default, current[key], path)

    walk(schema.defaults(), config, ())
    return found


def _disabled_platforms(p: Profile) -> list[str]:
    """`plugins.disabled` naming a platform (`platforms/<name>`, main's platform plugins) while the
    platform is configured by one of its variables: worth a mention, since disabling may have been on purpose."""
    from hermes.gateway.platforms import BY_NAME

    plugins = p.written.get("plugins")
    disabled = plugins.get("disabled") if isinstance(plugins, dict) else None
    lines = []
    for key in (str(n) for n in disabled) if isinstance(disabled, list) else ():
        spec = BY_NAME.get(key.removeprefix("platforms/")) if key.startswith("platforms/") else None
        if spec is not None and any(p.env_value(name) for name in spec.env):
            lines.append(f"platform plugin '{key}' is disabled while its required credentials are configured. "
                         f"Run `hermes plugins enable {key}` if you want it active.")
    return lines


def _diagnostics(ctx: Context, p: Profile) -> list[str]:
    written = p.written
    lines = toolset_warnings(ctx, written)
    voice = written.get("voice")
    if not isinstance(voice, dict):
        return lines
    for key, allowed, hint in (
        (
            "auto_tts_mode",
            ("all", "voice_only"),
            "Set voice.auto_tts_mode to all (audio with every reply) or voice_only (audio only after voice input)",
        ),
        (
            "submit_mode",
            ("direct", "draft"),
            "Set voice.submit_mode to direct (submit immediately) or draft (edit before sending)",
        ),
    ):
        if key not in voice:
            continue
        value = voice[key]
        if (value.strip().lower() if isinstance(value, str) else None) not in allowed:
            lines.append(f"voice.{key} must be '{allowed[0]}' or '{allowed[1]}', got {value!r}. {hint}.")
    return lines
