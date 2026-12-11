"""The doctor's Profiles section: the root's named profiles (model, gateway, config, `.env`, alias),
alias wrappers left behind by a deleted profile, and bot credentials two profiles both hold.

It reads what `hermes profile list` reads (the profile store, each config.yaml, the wrapper
scripts in `~/.local/bin`, each `.env`'s credential keys) and prints main's rows; nothing is written.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from hermes.cli.commands._doctor_facts import Facts
from hermes.cli.commands._doctor_report import Report
from hermes.cli.context import NotBuilt

WRAPPER = re.compile(r"hermes -p (\S+)")
MIGRATE = "hermes gateway migrate --multiplex"
HEAD = 8192  # characters: a wrapper names its profile near the top, and ~/.local/bin also holds big binaries


def profiles(r: Report, f: Facts) -> None:
    from hermes.cli.commands import _profile_names as names
    from hermes.cli.commands.profile import _gateways, _yaml

    store = f.home.store
    try:
        named = [p.name for p in store.profiles()]
    except OSError:
        return  # main's enumeration is best-effort: a denied profiles/ prints no section
    if not named:
        return
    r.section("Profiles")
    r.ok(f"{len(named)} profile(s) found")
    aliases = names.alias_map(f.environ)
    running = _gateways(store.root, named, _yaml(store.root / "config.yaml"), f.environ)
    for name in named:
        path = store.profiles_dir / name
        alias = aliases.get(name)
        config = path / "config.yaml"
        model = _model(_yaml(config))[:30]
        parts = [text for on, text in (
            (running.get(name), "gateway running"), (model, model),
            (not config.exists(), "⚠ missing config"), (not (path / ".env").exists(), "no .env"),
            (alias is None or names.our_wrapper(f.environ, alias) is None, "no alias")) if on]
        r.ok(f"  {name}: {', '.join(parts) if parts else 'configured'}")
    _orphans(r, f)
    for line in _duplicates(f, ["default", *named]):
        r.warn("Duplicate platform credential across profiles", f"({line})")
        r.manual.append(line)


def _model(tree: Mapping[str, Any] | None) -> str:
    value = (tree or {}).get("model")
    if isinstance(value, dict):
        value = value.get("default") or value.get("model")
    return value if isinstance(value, str) else ""


def _orphans(r: Report, f: Facts) -> None:
    """A `hermes -p NAME` wrapper whose profile is gone."""
    from hermes.cli.commands import _profile_names as names
    from hermes.core import home as homes

    folder = names.wrapper_dir(f.environ)
    try:
        entries = sorted(folder.iterdir()) if folder.is_dir() else []
    except OSError:
        return
    for wrapper in entries:
        try:
            if not wrapper.is_file():
                continue
            with wrapper.open(encoding="utf-8-sig") as handle:
                found = WRAPPER.search(handle.read(HEAD))
        except (OSError, UnicodeDecodeError):
            continue  # a binary or unreadable file is not a wrapper
        if found is None or _exists(f, found.group(1)):
            continue
        alias = wrapper.stem if names.wrapper_path(f.environ, wrapper.stem) == wrapper else wrapper.name
        fix = (f"hermes profile alias {alias} --remove" if homes.PROFILE_ID_RE.fullmatch(alias)
               else f"delete {wrapper}")
        r.warn(f"Orphan alias: {alias} → profile '{found.group(1)}' no longer exists", f"(remove with: {fix})")


def _exists(f: Facts, raw: str) -> bool:
    from hermes.core import home as homes

    try:
        profile = homes.ProfileId.parse(raw.lower())
    except ValueError:
        return False
    return profile.is_default or f.home.store.state(profile) is homes.ProfileState.LIVE


def _duplicates(f: Facts, names: list[str]) -> list[str]:
    """One line per bot credential a later profile holds that an earlier one already claimed (the
    default first, as the gateway claims them at startup): profile and key names, never a value."""
    from hermes.cli.commands import profile as listing

    store = f.home.store
    marked = listing._run_elsewhere(store.root)
    holders: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}
    lines = []
    for name in names:
        home = store.root if name == "default" else store.profiles_dir / name
        try:
            env = listing._env_credentials(home, marked)
        except NotBuilt:
            continue  # a `${VAR}` value is expanded by a reader this build does not have
        tree = listing._yaml(home / "config.yaml")
        claims: dict[str, list[tuple[str, str]]] = {}
        for key, value in env.items():
            claims.setdefault(listing._CREDENTIALS[key], []).append((key, value))
        for platform, token in (listing._platform_tokens(tree) or {}).items():
            claims.setdefault(platform, []).append(("token", token))
        for platform, pairs in claims.items():
            if _turned_off(tree, platform):
                continue  # `platforms.<id>.enabled: false` keeps its adapter from starting, so it claims nothing
            claim = (platform, tuple(sorted(pairs)))
            owner = holders.setdefault(claim, name)
            if owner != name:
                lines.append(_line(owner, name, platform, listing._CREDENTIALS))
    return lines


def _turned_off(tree: Mapping[str, Any] | None, platform: str) -> bool:
    from hermes.core.scalars import parse_bool

    gateway = (tree or {}).get("gateway")
    for section in ((tree or {}).get("platforms"), gateway.get("platforms") if isinstance(gateway, dict) else None):
        block = section.get(platform) if isinstance(section, dict) else None
        if isinstance(block, dict) and "enabled" in block and not parse_bool(block["enabled"], True):
            return True
    return False


def _line(owner: str, name: str, platform: str, credentials: Mapping[str, str]) -> str:
    key = "/".join(sorted(k for k, p in credentials.items() if p == platform)) or f"the {platform} token"
    return (f"Profiles '{owner}' and '{name}' both hold the same {platform} credential ({key}): one platform token "
            "can serve only one gateway, so the bot answers from whichever profile claims it first and the other's "
            f"adapter is parked. Give '{name}' its own bot token, or remove {key} from the profile that should not own "
            f"it (or keep it in {owner} and route {name}'s chats with profile_routes — gateway.profile_routes in "
            f"{owner}'s config.yaml), then run {MIGRATE}.")
