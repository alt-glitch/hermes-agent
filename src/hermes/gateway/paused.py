"""Recover a gateway pause left by the previous updater.

The record belongs to one checkout. The updater's mutex protects both the
record and its retired IDs. Never execute a saved argv, take a live updater's
record, or forget a gateway that has not started. A retry can safely revisit
an already running gateway.
"""

import hashlib
import json
import math
import os
import stat
from collections.abc import Callable, Mapping
from pathlib import Path

import psutil

from hermes.core.fs import FileLock, write_json
from hermes.core.home import Home, ProfileId, ProfileState
from hermes.core.profiles.ownership import marker

_STEM = ".hermes-update-paused-gateways"
_CHECKOUT = Path(__file__).resolve().parents[3]


def _regular(path: Path) -> os.stat_result:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular file at {path}.")
    return info


def _read(path: Path) -> dict[str, object]:
    info = _regular(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("The update record changed while it was being opened.")
        body = json.load(stream)
    if not isinstance(body, dict) or type(body.get("schema")) is not int or body["schema"] != 1:
        raise ValueError(f"Unrecognized update record at {path}.")
    return body


def _ids(raw: object) -> set[str]:
    if not isinstance(raw, list) or not all(isinstance(key, str) and key for key in raw):
        raise ValueError("Invalid gateway pause IDs.")
    return set(raw)


def _live(owner: object) -> bool:
    """Unknown creation time means the process might still be the recorded one."""
    if not isinstance(owner, dict) or type(pid := owner.get("pid")) is not int or not 0 <= pid < 2**31:
        raise ValueError("Invalid gateway pause owner.")
    if not pid:
        return False
    try:
        process = psutil.Process(pid)
        if process.status() in (psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD):
            return False
        born = owner.get("ct")
        if born is None:
            # A new container can immediately reuse its predecessor's PID.
            # We would have recorded a creation stamp if ours was readable.
            return pid != os.getpid() or not process.create_time()
        if isinstance(born, str):
            born = float(born.removeprefix("ct:"))
        if type(born) not in (float, int) or not math.isfinite(born) or born <= 0:
            raise ValueError("Invalid gateway pause creation time.")
        # Main uses a two-second tolerance between clocks. Our own PID is
        # frequently reused inside containers, so use its narrower bound.
        delta = process.create_time() - born
        if pid != os.getpid():
            return abs(delta) <= 2
        return abs(delta) <= 0.005 or (float(born).is_integer() and 0 <= delta < 1)
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def _home(root: Home, path: object) -> Home:
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise ValueError("The paused gateway has no absolute home.")
    home = Home.at(path)
    if home.path != root.path:
        profile = home.profile
        if (profile.is_default or home.root != root.path or home.path.is_symlink()
                or root.store.state(profile) is not ProfileState.LIVE
                or home.path.resolve() != root.path.resolve() / "profiles" / profile.name):
            raise ValueError("The paused gateway does not belong to an existing profile in this home.")
    if owner := marker(home):
        raise ValueError(owner.message())
    return home


def _targets(root: Home, token: Mapping[str, object]) -> dict[Home, bool]:
    """Map each profile to the way it was launched. A service owns its launch."""
    result: dict[Home, bool] = {}
    profiles = token.get("profiles", {})
    if not isinstance(profiles, dict):
        raise ValueError("Invalid paused profiles.")
    identities = token.get("identities", {})
    if not isinstance(identities, dict):
        raise ValueError("Invalid paused gateway identities.")

    def check_stopped(pid: object) -> None:
        if pid is not None and _live({"pid": pid, "ct": identities.get(str(pid))}):
            raise ValueError("A paused gateway is still draining. Retry once it has stopped.")

    for name, pid in profiles.items():
        check_stopped(pid)
        path = root.store.home(ProfileId.parse(name)).path
        result[_home(root, str(path))] = False
    for key in ("unmapped", "posix_units"):
        entries = token.get(key, [])
        if not isinstance(entries, list):
            raise ValueError("Invalid paused gateway list.")
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("stop_unsettled"):
                raise ValueError("Cannot confirm the paused gateway stopped.")
            check_stopped(entry.get("pid"))
            result[_home(root, entry.get("home"))] = key == "posix_units"
    if token.get("cold_start_if_installed"):
        result[_home(root, str(root.path))] = True
    if token.get("services") or token.get("cold_start_profiles"):
        raise ValueError("Restart the recorded Windows services through their original service manager.")
    return result


def recover(root: Home, start: Callable[[Home, bool], bool]) -> bool | None:
    """Return None without a pause, else whether every launch was confirmed."""
    key = hashlib.sha256(os.path.normcase(str(_CHECKOUT)).encode()).hexdigest()[:12]
    path = root.path / f"{_STEM}.{key}.json"
    if not os.path.lexists(path):
        return None
    lock = root.path / f"{_STEM}.lock"
    if os.path.lexists(lock):
        _regular(lock)
    with FileLock(lock, timeout=0):
        if not os.path.lexists(path):
            return None
        body = _read(path)
        if body.get("install_root") != str(_CHECKOUT) or _live(body.get("owner")):
            raise ValueError("The gateway pause belongs to another checkout or a running updater.")
        if any(path.parent.glob(f"{path.name}.*.claim")):
            raise ValueError("Another updater has claimed a gateway pause.")
        token = body.get("token")
        if not isinstance(token, dict) or not isinstance(pause := token.get("pause_id"), str) or not pause:
            raise ValueError("Invalid gateway pause record.")
        retired = path.with_suffix(".retired")
        try:
            known = _ids(_read(retired).get("ids"))
        except FileNotFoundError:
            known = set()
        if pause in known:
            path.unlink()
            return None
        if token.get("resume_needed") is not True:
            return None
        ids = {pause} | _ids(token.get("absorbed", []))
        targets = _targets(root, token)
        if not targets:
            raise ValueError("The pause record identifies no gateway to resume.")
        success = True
        for home, managed in targets.items():
            if not start(_home(root, str(home.path)), managed):
                success = False
        if success:
            if _read(path) != body:
                raise ValueError("The gateway pause changed during recovery.")
            write_json(retired, {"schema": 1, "ids": sorted(known | ids)}, mode=0o600)
            path.unlink()
        return success
