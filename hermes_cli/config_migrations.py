"""The config.yaml migration pass over the active home, on the ``hermes_core.config.migrations``
ladder. ``hermes_cli.config.migrate_config`` runs one pass (:func:`run_pass`) and writes its
document: the pass gathers once what the steps read from the home, then performs the effects the
ladder queued while it prints the ladder's lines in step order. :func:`migration_due` says whether a
pass has work; :func:`run_migrations` is the remote config backend's in-memory pass.

``hermes_cli.config`` and the step facts' modules are imported where used: ``hermes_cli.config``
imports this module from inside ``migrate_config``, and the boot probes that import
:func:`migration_due` must not pay for ``tools.toolsets``.
"""

from __future__ import annotations

import functools
import logging
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from hermes_cli.config_defaults import DEFAULT_CONFIG
from hermes_constants import display_hermes_home, get_hermes_home
from hermes_core.config.migration_table import AGENT_BROWSER_ENV_KEYS
from hermes_core.config.migrations import (
    SUPPORT_FLOOR, ClearEnv, Context, MakeDir, Migrated, RemoveEnvIfEquals, StripSoulProtocol, migrate,
)

logger = logging.getLogger(__name__)

SUPPORT_FLOOR_VERSION = SUPPORT_FLOOR


def support_floor_message() -> str:
    """What a config stamped below the support floor is told, worded as the ladder's refusal."""
    return migrate({"_config_version": 0}, Context(defaults={}, home_label=display_hermes_home())).warnings[0]


def _installed_user_plugins(home: Path) -> tuple[str, ...]:
    """Each ``<home>/plugins/<dir>`` with a plugin.yaml (or .yml), named by its manifest or else its dir."""
    from utils import fast_safe_load

    root = home / "plugins"
    found = []
    for child in sorted(root.iterdir()) if root.is_dir() else ():
        candidates = (child / "plugin.yaml", child / "plugin.yml") if child.is_dir() else ()
        manifest = next((path for path in candidates if path.exists()), None)
        if manifest is None:
            continue
        try:
            with open(manifest, encoding="utf-8-sig") as handle:
                data = fast_safe_load(handle)
        except Exception:  # an unreadable or unparsable manifest still names its plugin by its dir
            data = None
        found.append((data.get("name") if isinstance(data, dict) else None) or child.name)
    return tuple(found)


def _agent_browser_env(home: Path) -> dict[str, str]:
    """AGENT_BROWSER_* as *home* set them: its dotenv layers, then the process env for the launch
    home only (a served profile's process env is the launch profile's, not its own)."""
    from hermes_cli.env_loader import resolve_home_dotenv
    from hermes_constants import get_routing_process_hermes_home, hermes_home_key

    dotenv = resolve_home_dotenv(home)
    launch = hermes_home_key(home) == hermes_home_key(get_routing_process_hermes_home())
    found = {}
    for name, _key in AGENT_BROWSER_ENV_KEYS:
        value = (dotenv.get(name) or (os.environ.get(name) if launch else None) or "").strip()
        if value:
            found[name] = value
    return found


def browser_context(home: Path) -> Context:
    """What the v52 browser move reads: *home*'s AGENT_BROWSER_* settings and what a path in them
    was relative to (the cwd, ``~``) or inside (pm's stores). No defaults and no other step's facts.
    The paths are looked up only for a home that has such settings: an update can remove the
    directory a process runs from, and every other pass must not depend on it."""
    env = _agent_browser_env(home)
    if not env:
        return Context(defaults={}, home_label="")
    from pm import paths

    roots = {str(paths.store_root().resolve()), str(paths.writable_store_root().resolve())}
    return Context(defaults={}, home_label="", agent_browser_env=env, cwd=os.getcwd(),
                   user_home=os.path.expanduser("~"), pm_store_roots=tuple(sorted(roots)))


def _config_text() -> str | None:
    """config.yaml's text when it is a local file: only that carries the template's comment bytes."""
    from hermes_cli.config import get_config_path
    from hermes_cli.config_backend import supports_file_tooling

    if not supports_file_tooling():
        return None
    try:
        return get_config_path().read_text(encoding="utf-8-sig")  # config-reader: ok — comment bytes are the provenance
    except FileNotFoundError:
        return None


def _toolset_keys(raw: Mapping[str, Any]) -> frozenset[str]:
    """The configurable and plugin toolset keys v45 tests a saved list against. Only a saved
    ``platform_toolsets`` mapping can use them, and asking the plugin registry sets up the home's
    skeleton, which a pass that writes nothing (the remote backend's read above all) must not."""
    if not isinstance(raw.get("platform_toolsets"), dict):
        return frozenset()
    from tools.toolsets import _configurable_keys, _get_plugin_toolset_keys

    return frozenset(_configurable_keys() | _get_plugin_toolset_keys())


def _context(home: Path, raw: Mapping[str, Any], *, mcp: bool) -> Context:
    """Everything the steps read besides *raw*, from *home*. *mcp*: run the suspicious-MCP check (a
    migration pass does; the remote backend's in-memory read does not)."""
    from hermes_cli.left_core_migration.rows import LEFT_CORE, feature_in_use
    from hermes_cli.mcp_security import validate_mcp_server_entry

    core_use: dict[int, tuple[str, ...]] = {}
    for feature in LEFT_CORE:
        if feature.left_at and feature_in_use(feature, home, process_env=True):
            core_use[feature.left_at] = (*core_use.get(feature.left_at, ()), feature.plugin)
    return replace(
        browser_context(home), defaults=DEFAULT_CONFIG, home_label=display_hermes_home(),
        user_plugins=_installed_user_plugins(home), toolset_keys=_toolset_keys(raw), core_use=core_use,
        config_text=_config_text(), mcp_check=validate_mcp_server_entry if mcp else None)


def _clear_env(effect: ClearEnv, home: Path, results: dict[str, Any], quiet: bool) -> None:
    from hermes_cli.config import get_env_value, save_env_value

    for name in effect.names:
        try:  # each name on its own: one refused save leaves the others cleared
            if get_env_value(name):
                save_env_value(name, "")
                if not quiet:
                    print(effect.notice.format(name=name))
        except Exception:
            logger.debug("could not clear %s from .env", name, exc_info=True)


def _make_dir(effect: MakeDir, home: Path, results: dict[str, Any], quiet: bool) -> None:
    path = home.joinpath(*effect.parts)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        results["warnings"].append(effect.warning.format(path=path, error=exc))


def _strip_soul_protocol(effect: StripSoulProtocol, home: Path, results: dict[str, Any], quiet: bool) -> None:
    from bots.roster_probe import _hermes_root, _roster, strip_legacy_protocol

    cleaned = []
    for name, profile_dir in _roster(_hermes_root(home)):
        soul = profile_dir / "SOUL.md"
        try:
            text = soul.read_text(encoding="utf-8-sig") if soul.is_file() else ""
            if effect.heading in text:
                soul.write_text(strip_legacy_protocol(text), encoding="utf-8")
                cleaned.append(name)
        except OSError:
            continue
    if cleaned:
        profiles = ", ".join(cleaned)
        results["config_added"].append(effect.added.format(profiles=profiles))
        if not quiet:
            print(effect.notice.format(profiles=profiles))


def _remove_env_if_equals(effect: RemoveEnvIfEquals, home: Path, results: dict[str, Any], quiet: bool) -> None:
    from hermes_cli.config import get_env_value_prefer_dotenv, remove_env_value

    if (get_env_value_prefer_dotenv(effect.name) or "").strip() == effect.value:
        remove_env_value(effect.name)
        if not quiet:
            print(effect.notice)


_EFFECTS: dict[type, Callable[[Any, Path, dict[str, Any], bool], None]] = {
    ClearEnv: _clear_env, MakeDir: _make_dir, StripSoulProtocol: _strip_soul_protocol,
    RemoveEnvIfEquals: _remove_env_if_equals,
}


def _run_effects(migrated: Migrated, home: Path, results: dict[str, Any], *, quiet: bool) -> None:
    """Print the pass's lines unless *quiet*, running each effect on *home* where its step queued
    it so the output keeps step order. A failing effect is a warning: the steps after it still land."""
    from hermes_cli.config import _secure_dir

    if migrated.effects or migrated.changed:
        _secure_dir(home)  # a 0555 home must take the effects' writes and the config's
    queued: dict[int, list[Any]] = {}
    for effect in migrated.effects:
        queued.setdefault(effect.at, []).append(effect)
    for index, line in enumerate([*migrated.notices, None]):
        for effect in queued.get(index, ()):
            try:
                _EFFECTS[type(effect)](effect, home, results, quiet)
            except Exception as exc:
                warning = f"config migration side effect failed: {exc}"
                results["warnings"].append(warning)
                logger.warning("%s", warning, exc_info=True)
        if line is not None and not quiet:
            print(line)


def run_pass(raw: Mapping[str, Any], results: dict[str, Any], *, quiet: bool) -> Migrated:
    """One migration pass over *raw*, the active home's config document: the ladder with every fact
    it reads, its effects run and its lines printed (a refusal also on stderr), *results* filled as
    ``migrate_config``'s callers read them. The caller writes ``doc`` when ``changed``."""
    home = get_hermes_home()
    migrated = migrate(raw, _context(home, raw, mcp=True))
    if migrated.refusal is not None:
        sys.stderr.write(f"⚠ hermes config: {migrated.refusal}\n")
    results["config_added"].extend(migrated.added)
    results["warnings"].extend(migrated.warnings)
    if migrated.startup_notices:
        results["notices"] = list(migrated.startup_notices)
    _run_effects(migrated, home, results, quiet=quiet)
    return migrated


def migration_due(current_ver: int, latest_ver: int) -> bool:
    """Whether a migration pass has work on the on-disk config: its stamp is behind, or it is at
    the latest stamp and a step that runs whatever the stamp says would still change it. A newer
    build's stamp is never due."""
    if current_ver != latest_ver:
        return current_ver < latest_ver
    from hermes_cli.config import read_raw_config_readonly

    # Those steps read the document and the defaults alone. The stamp is the caller's (a missing
    # file reads as current); the suspicious-MCP check belongs to a pass, it does not start one.
    raw = {**read_raw_config_readonly(), "_config_version": latest_ver}
    return migrate(raw, Context(defaults=DEFAULT_CONFIG, home_label="")).changed


def run_migrations(current_ver: int, results: dict[str, Any], quiet: bool, *, config: dict[str, Any],
                   effects: list[Callable[[], None]], config_only: bool = False,
                   stop_at_failure: bool = True) -> dict[str, Any]:
    """*config* (never mutated) migrated from *current_ver* without the suspicious-MCP check: the
    remote config backend's pass, which migrates its document in memory on every read. With
    *config_only* no file changes; otherwise the pass's effects are queued on *effects* for the
    caller to run. *stop_at_failure* is that caller's; the steps are total, so nothing stops."""
    home, raw = get_hermes_home(), {**config, "_config_version": current_ver}
    migrated = migrate(raw, _context(home, raw, mcp=False))
    results["config_added"].extend(migrated.added)
    results["warnings"].extend(migrated.warnings)
    if not config_only:
        effects.append(functools.partial(_run_effects, migrated, home, results, quiet=quiet))
    return migrated.doc
