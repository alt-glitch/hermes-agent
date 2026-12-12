"""Explicit migration runs the startup ladder, then offers missing settings.

A question never holds a file lock. Each answer edits the current profile,
including any changes another writer made while the user was deciding.
"""

import json
import sys
from dataclasses import dataclass
from importlib.resources import files
from typing import TYPE_CHECKING

from hermes import cli
from hermes.cli.commands.config.check import config_version, missing_options, toolset_warnings
from hermes.cli.commands.config.keys import is_secret_key
from hermes.cli.commands.config.read import BOLD, CYAN, GREEN, YELLOW, Profile, load
from hermes.cli.commands.config.settings import declarations
from hermes.core.config import layers, schema, upgrade
from hermes.core.config.env_settings import env_settings
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.services.config_upgrade import context

if TYPE_CHECKING:
    from hermes.cli.context import Context


@dataclass(frozen=True, slots=True)
class OptionalKey:
    since: int
    description: str
    prompt: str
    url: str | None
    secret: bool


def _offer(heading: str, items: list[str], question: str) -> bool:
    if not items:
        return False
    print(f"\n  {len(items)} {heading}:")
    for item in items:
        print(f"    • {item}")
    print()
    try:
        if input(f"  {question}? [y/N]: ").strip().lower() in {"y", "yes"}:
            print()
            return True
    except EOFError, KeyboardInterrupt:
        pass
    print("  Set later with: hermes config set <key> <value>")
    return False


def _offer_keys(p: Profile, store: ConfigStore, current: int) -> bool:
    from hermes.cli.commands.auth.add import ask, secret_prompt

    data = files(cli).joinpath("data", "migration_keys.json")
    keys = {name: OptionalKey(**row) for name, row in sorted(json.loads(data.read_text(encoding="utf-8")).items())
            if row["since"] > current and not p.env_value(name)}
    items = [f"{name} — {key.description}" for name, key in keys.items()]
    if not _offer("new optional key(s) in this update", items, "Configure new keys"):
        return False
    saved = False
    for name, key in keys.items():
        print(f"  {key.description}")
        if key.url:
            print(f"  Get your key at: {key.url}")
        value = ask(f"  {key.prompt} (Enter to skip): ", secret_prompt if key.secret else input)
        if value:
            store.set_secret(name, value)
            print(f"  ✓ Saved {name}")
            saved = True
        print()
    return saved


def _offer_settings(p: Profile, store: ConfigStore, warnings: list[str]) -> bool:
    unset = []
    for setting in declarations(p):
        value = layers.get(p.config, *setting.path)
        if value is None or (isinstance(value, str) and not value.strip()):
            unset.append(setting)
    items = [f"{s.key} — {s.description} (from skill: {s.skill})" for s in unset]
    if not _offer("skill setting(s) not configured", items, "Configure skill settings"):
        return False
    saved = False
    for s in unset:
        hint = f" (default: {s.default})" if s.default else ""
        try:
            value = input(f"  {s.prompt}{hint}: ").strip() or s.default
        except EOFError, KeyboardInterrupt:
            break
        if value:
            store.set(s.path, value)
            shown = "********" if is_secret_key(s.key) else value
            print(f"  ✓ Saved {s.key} = {shown}")
            saved = True
        else:
            warnings.append(f"Skipped {s.key} — skill '{s.skill}' may ask for it later")
        print()
    return saved


def migrate(ctx: Context) -> int:
    if ctx.ignores_user_config:
        print("config.yaml is ignored (--ignore-user-config): not migrated", file=sys.stderr)
        return 0
    try:
        return _run(ctx, load(ctx))
    except (OSError, Unreadable, ValueError) as error:
        print(f"⚠ hermes config: {error}", file=sys.stderr)
        return 1


def _run(ctx: Context, p: Profile) -> int:
    print()
    print(p.paint("🔄 Checking configuration for updates...", CYAN, BOLD))
    print()
    current, latest = config_version(p), schema.CONFIG_VERSION
    missing = missing_options(p.config)
    unset = [s for s in env_settings() if not p.env_value(s.name)]
    if not missing and not unset and current >= latest:
        print(p.paint("✓ Configuration is up to date!", GREEN))
        print()
        return 0
    if current < latest:
        print(f"  Config version: {current} → {latest}")
    if missing:
        print(f"\n  {len(missing)} new config option(s) will be added with defaults")
    optional = [s for s in unset if not s.advanced]
    if optional:
        print(f"\n  \u2139\ufe0f  {len(optional)} optional API key(s) not configured:")
        for setting in optional:
            suffix = f" (enables: {', '.join(setting.tools[:2])})" if setting.tools else ""
            print(f"     • {setting.name}{suffix}")
    print()
    done = upgrade.upgrade(p.home.path, lambda raw, text: context(p.home, ctx.environ, raw, text),
                           environ=ctx.environ, explicit=True)
    warnings: list[str] = []
    if done:
        for notice in done.notices:
            print(notice)
        warnings.extend(done.warnings)
        if done.from_version != done.to_version:
            print(f"Config version: {done.from_version or 0} → {done.to_version}")
        if done.backups:
            p = load(ctx)
    for warning in toolset_warnings(ctx, p.written):
        print(f"  ⚠ {warning}")
        warnings.append(warning)
    store = ConfigStore(p.home.path)
    updated = bool(missing)
    if current < latest and _offer_keys(p, store, current):
        updated = True
    if current <= latest and _offer_settings(p, store, warnings):
        updated = True
    print()
    if updated:
        print(p.paint("✓ Configuration updated!", GREEN))
    if warnings:
        print()
        for warning in warnings:
            print(p.paint(f"  ⚠️  {warning}", YELLOW))
    print()
    return 0
