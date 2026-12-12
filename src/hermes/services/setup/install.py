"""Evidence of a previous install for the once-per-user welcome trial.

The receipt belongs to the OS account, independently of the profile, release
channel and install directory. Inspection must never bootstrap another home.
"""

import sqlite3
import stat
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

from hermes.core import fs
from hermes.core.config.env_settings import env_settings
from hermes.core.config.store import ConfigStore
from hermes.core.home import ProfileStore, account_home
from hermes.services.setup import locations
from hermes.store import StoreBusy
from hermes.store.sessions import inspect_history


def markers(env: Mapping[str, str]) -> tuple[Path, ...]:
    """Main's known_dirs.machine_marker_files. The first path is the current write location."""
    user = account_home(env)
    if sys.platform == "darwin":
        return (user / "Library/Application Support/Nous Research/.machine",)
    if sys.platform == "win32":
        local = Path(env.get("LOCALAPPDATA") or user / "AppData/Local")
        legacy = (local / "Packages").glob("NousResearch*_*/LocalCache/Local/Nous Research/.machine")
        return (local / "Nous Research/.machine", *legacy)
    default = user / ".local/state/nous-research/.machine"
    state = env.get("XDG_STATE_HOME")
    if state and Path(state).is_absolute():
        return (Path(state) / "nous-research/.machine", default)
    return (default,)


def _roots(root: Path, shared: Path, env: Mapping[str, str]) -> Iterator[Path]:
    user = account_home(env)
    yield root
    if sys.platform == "win32":
        local = Path(env.get("LOCALAPPDATA") or user / "AppData/Local")
        yield from local.glob("hermes*")
        yield from (local / "Packages").glob("NousResearch*_*/LocalCache/Local/hermes*")
        yield user / ".hermes"
    else:
        yield from user.glob(".hermes*")
    if env.get("HERMES_SHARED_AUTH_DIR", "").strip():
        yield shared.parent
    yield from locations.previous_homes(env)


def _file(path: Path) -> bool:
    """Uncertain evidence blocks a trial. Never open a pipe or an oversized or linked file."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_size > 1 << 20:
        raise ValueError("Cannot inspect installation file")
    return True


def _login(path: Path) -> bool:
    if not _file(path):
        return False
    data = fs.read_json(path)
    if not isinstance(data, dict):
        return True
    if any(data.get(key) for key in ("active_provider", "auth_method", "anon_token", "refresh_token")):
        return True
    providers = data.get("providers", {})
    if not isinstance(providers, dict) or any(providers.values()):
        return True
    pools = data.get("credential_pool", {})
    return not isinstance(pools, dict) or any(
        not isinstance(rows, list) or any(not isinstance(row, dict) or
                                         str(row.get("source", "")).partition(":")[0] == "manual"
                                         for row in rows)
        for rows in pools.values())


def _used(root: Path, env: Mapping[str, str]) -> bool:
    locations.check_path(root, env)
    if root.is_symlink():
        return True
    if not root.is_dir():
        return False
    if any((root / name).is_symlink() for name in ("profiles", "shared", "state.db")):
        return True
    if ProfileStore(root).profiles():
        return True
    config = ConfigStore(root)
    if _file(root / "config.yaml"):
        raw = config.user()
        onboarding, model = raw.get("onboarding"), raw.get("model")
        if isinstance(onboarding, dict) and onboarding.get("run") is False:
            return True
        if isinstance(model, dict) and str(model.get("provider") or "").strip() not in ("", "auto"):
            return True
    if _file(root / ".env"):
        values = config.env().raw
        if any(row.category in {"provider", "tool", "messaging", "skill"} and row.name != "HERMES_ANON_API_SECRET"
               and values.get(row.name) for row in env_settings()):
            return True
    if any(_login(root / name) for name in ("auth.json", "shared/nous_auth.json", "nous_auth.json")):
        return True
    if (root / "state.db").is_file():
        try:
            with inspect_history(root, preserve_sidecars=True) as reader:
                return reader is not None and reader.message_total() > 0
        except StoreBusy:
            return False
        except sqlite3.Error:
            return True
    return False


def _claimed(path: Path) -> bool:
    if not _file(path):
        return False
    state = fs.read_json(path)
    if isinstance(state, dict) and path.name == "auth.json":
        providers = state.get("providers")
        state = providers.get("nous") if isinstance(providers, dict) else None
    return (isinstance(state, dict) and state.get("auth_method") == "anonymous"
            and state.get("welcome_claim") is True)


def used(root: Path, shared: Path, env: Mapping[str, str]) -> bool:
    primary, *older = markers(env)
    for path in (root, shared.parent, primary, *older):
        locations.check_path(path, env)
        if path.is_symlink():
            return True
    existing = [path for path in (primary, *older) if _file(path)]
    if not existing:
        return any(_used(path, env) for path in _roots(root, shared, env))
    if any(fs.read_json(marker) != {"trial": "reserved"} for marker in existing):
        return True
    # Desktop reserves a trial before onboarding. If the guest was written and
    # the process died before consuming the reservation, settle it now. Losing
    # that guest later must never make this OS account eligible a second time.
    if not (_claimed(root / "auth.json") or _claimed(shared)):
        return False
    primary.parent.mkdir(parents=True, exist_ok=True)
    with fs.FileLock.beside(primary, timeout=30):
        fs.write_secret(primary, "{}")
    return True
