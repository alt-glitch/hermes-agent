"""The new code's part of `hermes update`: every profile's `config.yaml` brought to this build's schema.

`main` migrates the invoking profile and then every sibling inside the update, after the new code is in
place and before its safety nets and the gateway restart (`_check_and_apply_config_migration`,
update_cmd_config.py; #20438 #54926 #79048 #91360), so a migration that drops jobs or model settings is
caught by the nets, and no gateway restarts on a config its new code has not migrated. The updater runs
this as the new launcher's hidden `hermes update --migrate-configs`: the old process would run the old
ladder.

The pass is the explicit one (`hermes config migrate`'s, as `main`'s `migrate_config` is both), unattended:
`main`'s "configure new options now?" never has anything to ask, since it has no required variable and
reads the configuration with the defaults merged in, so only a format change is reachable.

The screen is `main`'s, line for line. A profile `hermes` cannot read or that a backend maintains is left
alone; only the invoking profile's failed write is owed (exit 1, the follow-up line `main` prints), and an
owed migration never fails the update.
"""

import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from hermes.core.config import schema, upgrade
from hermes.core.config.store import Unreadable, read_tree
from hermes.core.home import Home
from hermes.core.profiles.ownership import marker
from hermes.services.config_upgrade import context
from hermes.services.update.backups import siblings

log = logging.getLogger("hermes.update")
_INFO = "\N{INFORMATION SOURCE}"  # main's note mark

Say = Callable[[str], None]


def every_profile(home: Home, environ: Mapping[str, str], say: Say) -> int:
    """Migrate `home`'s config, then each sibling profile's; 0, or 1 when the invoking profile's migration is
    owed."""
    say("")
    say("→ Checking configuration for new options...")
    try:
        stamp = _due(home.path)
    except Unreadable:
        say("  ⚠️  Could not check config version.")
        say("     Run 'hermes config migrate' to check manually.")
        return 0
    owed: list[str] = []
    if stamp is None:
        say("  ✓ Configuration is up to date")
    else:
        latest = schema.CONFIG_VERSION
        say("")
        say(f"  {_INFO} Updating config format (v{stamp} → v{latest})…" if stamp < latest
            else f"  {_INFO} Applying config steps this v{stamp} file never received…")
        try:
            done = _migrate(home, environ)
        except (OSError, Unreadable, ValueError) as error:
            say(f"  ⚠️  Config format update failed: {error}")
            say("     Run 'hermes config migrate' to retry.")
            owed.append(f"format v{stamp} → v{latest} was not written: {error}")
        else:
            say("  ✓ Config format updated (no new settings to configure)")
            for line in _notes(done):
                say(f"  {line}")
    for name, path in siblings(home.root, home.path):
        _sibling(name, path, environ, say)
    if owed:
        reason = f"config migration {'; '.join(owed)}; run `hermes config migrate` to retry the remaining steps"
        say(f"  ⚠ Update follow-up 'config_migration' did not finish: {' '.join(reason.split())[:500]} "
            "(the next launch or `hermes update` retries it)")
        return 1
    return 0


def _sibling(name: str, path: Path, environ: Mapping[str, str], say: Say) -> None:
    """One sibling, unattended and quiet; only a profile that moved is named (`main`
    `_migrate_sibling_profile_configs`: one that cannot be read waits for its own next start)."""
    if not (path / "config.yaml").is_file():
        return  # never configured: nothing to migrate
    try:
        stamp = _due(path)
        if stamp is None:
            return
        done = _migrate(Home.at(path), environ)
    except (OSError, Unreadable, ValueError) as error:
        log.debug("Config migration for profile %s failed: %s", name, error)
        return
    after = done.to_version if done is not None else stamp
    if after <= stamp and stamp != schema.CONFIG_VERSION:
        return  # refused (below the support floor): nothing moved
    say(f"  ✓ Profile '{name}': config format updated (v{stamp} → v{after})")
    for line in _notes(done):
        say(f"      {line}")


def _due(home: Path) -> int | None:
    """The stamp to report when a pass has work (`main`'s `migration_due` on `check_config_version`): an
    unstamped file reads 0; a missing file, a newer build's stamp and a current file with nothing left to
    run are None. `Unreadable` when the file cannot be parsed."""
    if marker(home):
        return None  # the backend maintaining this home migrates it
    try:
        raw: Mapping[str, Any] = read_tree(home / "config.yaml")
    except FileNotFoundError:
        return None
    stamp = upgrade.stamp_of(raw)
    latest = schema.CONFIG_VERSION
    if stamp is None or stamp < latest:
        return stamp or 0
    if stamp > latest or not upgrade.due(raw):
        return None
    return stamp


def _migrate(home: Home, environ: Mapping[str, str]) -> upgrade.Upgraded | None:
    return upgrade.upgrade(home.path, lambda raw, text: context(home, environ, raw, text), environ=environ,
                           explicit=True)


def _notes(done: upgrade.Upgraded | None) -> list[str]:
    """What the quiet pass changed or warned about (`main` re-prints its config_added and warnings)."""
    if done is None:
        return []
    return [f"{_INFO} {item}" for item in done.added] + [f"⚠️  {warning}" for warning in done.warnings]


__all__ = ["every_profile"]
