"""`hermes config check`: the config version, which known environment settings are set, and what
in the saved configuration looks wrong. Read-only: nothing is written, not even a missing file.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

from hermes.cli.commands._config_keys import env_settings
from hermes.cli.commands._config_read import BOLD, CYAN, DIM, GREEN, YELLOW, Profile, load
from hermes.cli.context import NotBuilt
from hermes.core.config import migrations, schema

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


def _toolset_warnings(ctx: Context, written: Mapping[str, Any]) -> list[str]:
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
    lines = _toolset_warnings(ctx, written)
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


def migrate(ctx: Context) -> int:
    """Main's interactive pass, for a config at the current version: the settings not set yet are
    listed and nothing is asked (main's questions are about settings new since an older version, or
    about skill settings: not built). The version-independent steps run silently, as main's start-up
    pass runs them before this command looks."""
    p = load(ctx)
    lines = ["", p.paint("🔄 Checking configuration for updates...", CYAN, BOLD), ""]
    current, latest = config_version(p), schema.CONFIG_VERSION
    missing, unset = missing_options(p.config), _unset_settings(p)
    if current > latest:  # a newer build's stamp: no step is due on it
        if missing or unset:
            raise NotBuilt("hermes config migrate (a config written by a newer version)")
    elif current < latest:
        raise NotBuilt("hermes config migrate (from an older config version)")
    else:
        _refuse_unbuilt_parts(p, ctx.environ)
        migrated = _ladder(p)
        if migrated.changed:
            _write(p, migrated.doc)
    if not missing and not unset:
        sys.stdout.write("\n".join([*lines, p.paint("✓ Configuration is up to date!", GREEN), "", ""]))
        return 0
    if missing:
        lines += ["", f"  {len(missing)} new config option(s) will be added with defaults"]
    if unset:
        lines += ["", f"  \u2139\ufe0f  {len(unset)} optional API key(s) not configured:"]
        lines += [f"     • {s.name}" + (f" (enables: {', '.join(s.tools[:2])})" if s.tools else "")
                  for s in env_settings() if s.name in unset]
    lines += ["", ""]
    if missing:
        lines.append(p.paint("✓ Configuration updated!", GREEN))
    sys.stdout.write("\n".join([*lines, "", ""]))
    return 0


def _refuse_unbuilt_parts(p: Profile, environ: Mapping[str, str]) -> None:
    """What main's pass would also do here and this build cannot yet: each says so before any write."""
    home = p.home.path
    if p.written.get("mcp_servers"):
        raise NotBuilt("hermes config migrate (with MCP servers: their security check)")
    if p.written.get("platform_toolsets"):
        raise NotBuilt("hermes config migrate (with platform_toolsets saved)")
    skills = p.written.get("skills")
    if any(home.glob("skills/**/SKILL.md")) or (isinstance(skills, dict) and skills.get("external_dirs")):
        raise NotBuilt("hermes config migrate (with skills that may declare settings)")
    env_path = home / ".env"
    if env_path.exists():
        text = env_path.read_bytes().decode("utf-8-sig", errors="replace")
        rows = text.splitlines(keepends=True)
        tidy = [(row.rstrip("\r\n") if not row.strip() or row.strip().startswith("#") else row.strip()) + "\n"
                for row in rows]
        if tidy != [row.replace("\r\n", "\n").replace("\r", "\n") for row in rows]:
            raise NotBuilt("hermes config migrate (a .env whose lines need normalizing)")
    browser = [name for name in (*environ, *p.dotenv) if name.startswith("AGENT_BROWSER_")]
    if browser and not (home / "config.yaml").exists():
        raise NotBuilt("hermes config migrate (agent-browser settings in .env)")


def _ladder(p: Profile) -> migrations.Migrated:
    path = p.home.path / "config.yaml"
    text = path.read_text(encoding="utf-8") if path.exists() else None
    # A missing file reads as current: only the version-independent steps run, on nothing.
    raw = p.written if text is not None else {"_config_version": schema.CONFIG_VERSION}
    migrated = migrations.migrate(raw, migrations.Context(
        defaults=schema.defaults(), home_label=str(p.home.path), config_text=text))
    if migrated.effects or migrated.refusal or migrated.warnings:
        raise NotBuilt("hermes config migrate (a step with effects outside config.yaml)")
    return migrated


def _write(p: Profile, doc: Mapping[str, Any]) -> None:
    from hermes.core.config.store import ConfigStore

    if p.managed or p.managed_env:
        raise NotBuilt("hermes config migrate (under an administrator's managed settings)")
    ConfigStore(p.home.path).update(lambda current: current.replace(dict(doc)))


def _unset_settings(p: Profile) -> list[str]:
    """Optional settings setup would offer: not advanced, not set."""
    return [s.name for s in env_settings() if not s.advanced and not p.env_value(s.name)]
