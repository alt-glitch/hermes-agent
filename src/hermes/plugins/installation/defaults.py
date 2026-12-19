"""The catalog plugins every home gets: `default` entries this build ships a port of, enabled once per home.

`main` installs each `default: true` catalog entry (official or verified tier) into every home once, at its pin,
and records it under `_default_plugins_installed`, so a user who removes or disables one keeps that choice through
every later start and update (`hermes_cli/default_plugins.py`). Its defaults are `google` and
`hermes-mobile-app-connector` (and `qqbot`, `weixin`, which this version leaves out: never enabled, never named).

Here both are ports shipped with Hermes, loaded from this build when the profile's `plugins.enabled` names them
(`runtime.discover`), so "installing" one is enabling it: nothing is fetched or copied into the profile. A home
keeps its own record, `_default_plugins_enabled`, and also honours `main`'s two (`_default_plugins_installed`, and
the left-core migrator's `_left_core_installed`): a default either Hermes gave the home once and the user took
away stays away. Nothing is recorded under `main`'s key, so `main` opened on this home later installs its own
copy of the plugin (the profile names it but has no folder for it), as it would for a new home.

A config.yaml this creates is stamped with `_config_version` (`main`'s dae7cd5afd: an unstamped one reads as
older than every migration). A home a backend maintains (an ownership marker) is left to that backend.

A default the home already has a say on is recorded without being touched: one the user listed in
`plugins.enabled` or `plugins.disabled` (`main`'s core-era keys included), or one with a folder under
`<home>/plugins` (the user's, or the one `main` installed, which loads through its port).

When (`main`'s moments, all before anything reads the plugins): `hermes update` for every profile, an interactive
`hermes setup` and `hermes model` (so their menus offer a default's provider, as a home `main`'s installer set up
had it), and the start of a conversation, of the gateway and of `hermes acp` (where `main` ran it in a detached
child, or in the foreground before Desktop and Docker starts). A new profile gets its defaults at the first of
these (`main` also ran its pass at `hermes profile create`). Nothing happens where `security.allow_lazy_installs`
is false or `HERMES_DISABLE_LAZY_INSTALLS` is set (`main`'s opt-out). Each enabled default's Python packages are
then prepared by `installation.prepared`, with its retry schedule.
"""

import logging
import re
import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.core.config.migrations import CONFIG_VERSION
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.profiles.ownership import marker
from hermes.plugins import scope
from hermes.plugins.installation import catalog
from hermes.plugins.runtime import discover
from hermes.plugins.runtime.host import Lists

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home

RECORD = "_default_plugins_enabled"
MAINS_RECORDS = ("_default_plugins_installed", "_left_core_installed")
TIERS = ("official", "verified")
_DEFAULT_LINE = re.compile(r"^default:", re.MULTILINE)
_SYSTEMS = {"linux": "linux", "darwin": "macos", "win32": "windows"}

log = logging.getLogger("hermes.plugins")


def shipped_defaults() -> tuple[str, ...]:
    """The shipped ports whose catalog entry is a default here (tier, version spec and OS checked), by name. Reads
    only the ports' own catalog files, and parses only those that say `default:`."""
    names = []
    for port in sorted(discover.ports_root().glob("*/plugin.toml")):
        name = port.parent.name
        path = catalog.default_dir() / f"{name}.yaml"
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not _DEFAULT_LINE.search(text) or (entry := catalog.find(name)) is None:
            continue
        if entry.default and entry.tier in TIERS and _runs_here(entry) and scope.left_out(name) is None:
            names.append(name)
    return tuple(names)


def _runs_here(entry: catalog.CatalogEntry) -> bool:
    return not entry.platforms or _SYSTEMS.get(sys.platform, sys.platform) in entry.platforms


def allowed(user: Mapping[str, object], environ: Mapping[str, str]) -> bool:
    """`main`'s opt-out: `HERMES_DISABLE_LAZY_INSTALLS`, or `security.allow_lazy_installs` set to anything but true."""
    if environ.get("HERMES_DISABLE_LAZY_INSTALLS", "").strip().lower() in ("1", "true", "yes"):
        return False
    security = user.get("security")
    return (security if isinstance(security, dict) else {}).get("allow_lazy_installs", True) is True


def recorded(user: Mapping[str, object]) -> set[str]:
    """The defaults this home already got from this build or from `main` (either installer's record)."""
    names: set[str] = set()
    for key in (RECORD, *MAINS_RECORDS):
        listed = user.get(key)
        if isinstance(listed, list):
            names.update(scope.plugin_id(name) for name in listed if isinstance(name, str))
    return names


def enable_defaults(home: Home, environ: Mapping[str, str]) -> tuple[str, ...]:
    """Enable every default *home* never had and record each one it now has; the ids it enabled. Raises
    `Unreadable` when the profile's config cannot be read (nothing is written then)."""
    if marker(home):
        return ()   # a home a backend maintains (its ownership marker) is left to it, as the config upgrade leaves it
    store = ConfigStore(home.path)
    user = store.user()
    if not allowed(user, environ):
        return ()
    pending = [name for name in shipped_defaults() if name not in recorded(user)]
    if not pending:
        return ()
    lists = Lists.read(user)
    settled = [name for name in pending if name in lists.enabled or name in lists.disabled
               or (discover.plugins_root(home) / name).is_dir()]
    fresh = [name for name in pending if name not in settled]

    def change(doc: Document) -> None:
        if not store.config_path.is_file():
            doc.set(("_config_version",), CONFIG_VERSION)   # a file Hermes creates is stamped (main's dae7cd5afd)
        section = doc.data.get("plugins")
        listed = section.get("enabled") if isinstance(section, dict) else None
        current = list(listed) if isinstance(listed, list) else []
        now = Lists.read(doc.data)
        joining = [name for name in fresh if name not in now.enabled and name not in now.disabled]
        if joining:
            doc.set(("plugins", "enabled"), [*current, *joining])
        mine = doc.data.get(RECORD)
        done = {str(n) for n in mine} if isinstance(mine, list) else set()
        doc.set((RECORD,), sorted(done | set(pending)))

    store.update(change)
    return tuple(fresh)


def enable_defaults_at_start(home: Home, environ: Mapping[str, str]) -> None:
    """At the start of a conversation, the gateway or `hermes acp`, before the plugins are read: `enable_defaults`,
    said in the log only (`main` did it in a detached child whose words went to its log). An unreadable config or
    a disk error never stops the start."""
    try:
        enabled = enable_defaults(home, environ)
    except Unreadable:
        return  # the command reports an unreadable config itself
    except OSError as error:
        log.warning("default plugins not enabled for %s: %s", home.path, error)
        return
    for name in enabled:
        log.info("enabled default plugin %s for %s", name, home.path)
