"""Enabled plugins' Python packages, prepared when no person is asked: after an update and at the first start.

A profile can hold an enabled plugin whose pins are not prepared for the running build: a profile upgraded
from `main` (whose packages lived in `main`'s environment), a pin a plugin update changed, a Hermes update that
moved to another Python. `main` built enabled plugins' packages at `hermes update` (`pm.plugin_eviction`) and at
the launch that found its environment stale (`hermes_cli/venv_sync.py` `prepare_launch`); here the same two
moments run `prepare_enabled`:

- `hermes update` (and the first update from `main`), by the new build's launcher, after the new code answers
  and before a running gateway restarts (`hermes update --prepare-plugins`, hidden);
- the start of a conversation (`hermes`, `hermes chat`, `hermes -z`) and of the gateway (each served
  profile), before any turn. A start whose inputs were already prepared reads one small record and goes on.

A plugin whose packages cannot be prepared is not disabled (`main` parked it in `plugins.disabled` so the rest of
its one shared environment could build; each plugin has its own environment here, so nothing waits on it): it
stays enabled, does not load, and `hermes plugins list` and its activation say why. It is tried again on
`main`'s launch schedule (`venv_sync.completion_retry_state`): at once after a first failure, then every 15
minutes, at most six times, and afresh whenever what it is built from changes (Hermes' environment, the
Python, its pins). `hermes plugins enable` always tries.

The record is `<profile>/environments/plugin-preparation.json`; two starts at once build once (a lock beside it).
"""

import hashlib
import json
import logging
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes_plugin import Manifest

from hermes.core.config.store import Unreadable
from hermes.core.fs import FileLock, LockTimeout, read_json, write_json
from hermes.core.home import Home, ProfileId
from hermes.core.profiles.ownership import marker
from hermes.plugins import requirements
from hermes.plugins.installation import catalog, defaults, records
from hermes.plugins.runtime.discover import plugins_root
from hermes.plugins.runtime.host import Plugins
from pm import InstallError

log = logging.getLogger("hermes.plugins")

Say = Callable[[str], None]

_RECORD = "plugin-preparation.json"
_BACKOFF_AFTER = 2            # main's COMPLETION_RETRY_BACKOFF_ATTEMPTS
_BACKOFF_SECONDS = 15 * 60    # main's COMPLETION_RETRY_BACKOFF_SECONDS
_MAX_ATTEMPTS = 6             # main's COMPLETION_RETRY_MAX_ATTEMPTS
_LOCK_SECONDS = 1800.0        # a start waits this long for another start's build of the same profile


@dataclass(frozen=True, slots=True)
class Failure:
    """The last failed attempt to prepare one plugin: what it was built from, how often, when, and why."""

    inputs: str
    attempts: int
    at: float
    reason: str

    def due(self, inputs: str, now: float, *, at_once: bool) -> bool:
        """Whether to try again now. *at_once* False (a gateway's start): a failure of the same inputs waits out
        the backoff even the first time (`main`'s #145470: a gateway the update restarts must not repeat the
        build that just failed before it serves)."""
        if inputs != self.inputs:
            return True  # built from something else now: a fresh try
        if self.attempts >= _MAX_ATTEMPTS:
            return False
        return (at_once and self.attempts < _BACKOFF_AFTER) or now - self.at >= _BACKOFF_SECONDS


@dataclass(frozen=True, slots=True)
class _Record:
    inputs: str  # what the last full pass covered (every wanted plugin's inputs together)
    failed: dict[str, Failure]

    @classmethod
    def read(cls, path: Path) -> _Record:
        try:
            raw = read_json(path)
        except (OSError, ValueError):
            return cls("", {})
        if not isinstance(raw, dict):
            return cls("", {})
        failed: dict[str, Failure] = {}
        rows = raw.get("failed")
        for plugin_id, row in (rows.items() if isinstance(rows, dict) else ()):
            if isinstance(row, dict):
                try:
                    failed[str(plugin_id)] = Failure(str(row["inputs"]), int(row["attempts"]), float(row["at"]),
                                                     str(row["reason"]))
                except (KeyError, TypeError, ValueError):
                    continue
        return cls(str(raw.get("inputs") or ""), failed)

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {"inputs": self.inputs, "failed": {
            plugin_id: {"inputs": f.inputs, "attempts": f.attempts, "at": f.at, "reason": f.reason}
            for plugin_id, f in sorted(self.failed.items())}})


def _path(home: Home) -> Path:
    return home.path / "environments" / _RECORD


def _inputs(*parts: object) -> str:
    """What a plugin's environment is built from: Hermes' environment (its packages are the constraints), the
    Python running it, and the pins."""
    text = json.dumps([sys.prefix, sys.version, *parts], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def _wanted(home: Home, environ: Mapping[str, str]) -> dict[str, Manifest]:
    """The profile's enabled plugins that pin Python packages for this machine."""
    plugins = Plugins.open(home, environ)
    return {e.id: e.manifest for e in plugins.enabled if e.manifest is not None and requirements.pins(e.manifest)}


def _plugin_inputs(manifest: Manifest) -> str:
    return _inputs(manifest.id, [p.text for p in requirements.pins(manifest)])


def _overall(home: Home, environ: Mapping[str, str], wanted: Mapping[str, Manifest], each: Mapping[str, str]) -> str:
    """What one pass covers: every wanted plugin's inputs and its side environment as selected now (one removed or
    rebuilt since is looked at again)."""
    return _inputs(sorted(each.items()),
                   sorted(requirements.import_path(manifest, home, environ) for manifest in wanted.values()))


def failure(home: Home, manifest: Manifest) -> Failure | None:
    """Why the plugin's packages could not be prepared the last time it was tried without a person (None: never
    failed, or prepared since)."""
    return _Record.read(_path(home)).failed.get(manifest.id)


def prepare_enabled(home: Home, environ: Mapping[str, str], say: Say, *, at_once: bool = True) -> None:
    """Prepare every enabled plugin's unmet pins in this profile, each at most on its schedule (*at_once*: see
    `Failure.due`). Never raises for one plugin's packages: the failure is recorded and said. A home another
    backend maintains (its ownership marker) is left to that backend, as the config upgrade leaves it."""
    if marker(home):
        return
    wanted = _wanted(home, environ)
    if not wanted:
        return
    each = {plugin_id: _plugin_inputs(manifest) for plugin_id, manifest in wanted.items()}
    path = _path(home)
    record, now = _Record.read(path), time.time()
    due = [plugin_id for plugin_id, f in record.failed.items()
           if plugin_id in each and f.due(each[plugin_id], now, at_once=at_once)]
    if record.inputs == _overall(home, environ, wanted, each) and not due:
        return  # the fast path: this build already prepared what this profile enables
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock.beside(path, timeout=_LOCK_SECONDS):
        record = _Record.read(path)  # another start may have done it while this one waited
        failed = {plugin_id: f for plugin_id, f in record.failed.items() if plugin_id in each}
        for plugin_id, manifest in wanted.items():
            missing = requirements.unmet(manifest, home, environ)
            if not missing:
                failed.pop(plugin_id, None)
                continue
            earlier = failed.get(plugin_id)
            if earlier is not None and not earlier.due(each[plugin_id], time.time(), at_once=at_once):
                continue
            say(f"Preparing {plugin_id}'s Python packages ({', '.join(missing)})…")
            try:
                requirements.prepare(manifest, home, environ)
            except InstallError as error:
                attempts = earlier.attempts + 1 if earlier is not None and earlier.inputs == each[plugin_id] else 1
                failed[plugin_id] = Failure(each[plugin_id], attempts, time.time(), " ".join(str(error).split()))
                say(f"⚠ {plugin_id} stays off until its packages are prepared: {error}. "
                    f"Run `hermes plugins enable {plugin_id}` to try again.")
                continue
            failed.pop(plugin_id, None)
            say(f"✓ {plugin_id}'s Python packages are ready.")
        _Record(_overall(home, environ, wanted, each), failed).write(path)


def prepare_at_start(home: Home, environ: Mapping[str, str], *, server: bool = False) -> None:
    """At the start of a conversation or of the gateway (never inside a turn): `prepare_enabled` for *home*. A
    profile whose config cannot be read, a disk error or a build another start holds past the wait never stop the
    start: the plugin then stays off with its reason. *server* (the gateway): lines go to the log only, and a
    failure of the same inputs is not retried before its backoff."""

    def say(text: str) -> None:
        if server:
            log.warning("%s", text)
        else:
            sys.stderr.write(text + "\n")
            sys.stderr.flush()

    try:
        prepare_enabled(home, environ, say, at_once=not server)
    except Unreadable:
        return  # the command reports an unreadable config itself
    except (OSError, LockTimeout) as error:
        log.warning("plugin packages not prepared for %s: %s", home.path, error)


def prepare_every_profile(home: Home, environ: Mapping[str, str], say: Say) -> int:
    """`hermes update --prepare-plugins` (what an update runs with the new build): every profile of the
    data root gets the catalog's default plugins it never had (`installation.defaults`, a line for each, in
    `main`'s words), then its enabled plugins' packages, one line per problem, then the catalog installs the new
    catalog moved past (`catalog_updates`, `main`'s report_catalog_updates_after_hermes_update); 0 even when a
    plugin could not be prepared (an update never fails for a plugin, `main`'s rule)."""
    store = home.store
    for profile in (ProfileId.DEFAULT, *store.profiles()):
        target = store.home(profile)
        each = {**environ, "HERMES_HOME": str(target.path)}
        try:
            for name in defaults.enable_defaults(target, each):
                say(f"✓ Installed default plugin '{name}' for profile '{profile}'")
            prepare_enabled(target, each, say)
            if behind := catalog_updates(target):
                label = "this profile" if target.path == home.path else str(profile)
                say(f"→ {len(behind)} plugin update(s) from the new catalog in {label}: {', '.join(behind)}")
                say("  apply: hermes plugins update")
        except Unreadable as error:
            say(f"⚠ Plugins of profile {profile} not prepared: its config.yaml cannot be read ({error}).")
        except (OSError, LockTimeout) as error:
            say(f"⚠ Plugins of profile {profile} not prepared: {error}.")
    return 0


def catalog_updates(home: Home) -> tuple[str, ...]:
    """The catalog installs of *home* whose installed commit is not the in-tree catalog's pin (`main`'s
    `catalog_pins_behind`): what `hermes plugins update` would move. An install the user held on a commit of their
    own (`install <name> --ref`: recorded pinned with no catalog pin) is not behind; nothing is fetched."""
    behind = []
    for name, record in records.read(plugins_root(home)).items():
        pin = record.catalog
        if pin is None or (record.pinned and not pin.pin):
            continue
        entry = catalog.find(pin.name)
        if entry is not None and entry.sha and entry.sha.lower() not in (pin.sha.lower(), pin.pin.lower()):
            behind.append(name)
    return tuple(sorted(behind))
