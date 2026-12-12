"""DM pairing: a stranger gets a one-time code; the bot's owner approves it from a terminal.

The store is `main`'s files, so approvals survive the upgrade: `<home>/platforms/pairing/` (or the
legacy `<home>/pairing/` when that one holds files), with `<platform>-pending.json` (request id ->
salted hash of the code, user, time; the code itself is never written), `<platform>-approved.json`
(user id -> name, time), `_rate_limits.json` and `_declined.json`. Every change is a locked
read-modify-write (`hermes.core.fs.update_json`), so the gateway and `hermes pairing approve` in
another process never lose each other's writes.

Rules (`main`'s): a code is 8 characters from an alphabet without 0/O/1/I, valid one hour; one
request per user per 10 minutes; at most 3 pending per platform; 5 wrong codes lock the platform's
approvals for an hour (approving by request id never counts).
"""

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import read_json, update_json

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
CODE_TTL = 3600.0
REQUEST_EVERY = 600.0
LOCKOUT = 3600.0
MAX_PENDING = 3
MAX_FAILURES = 5
DECLINE_EVERY = 24 * 3600.0


@dataclass(frozen=True, slots=True)
class Pending:
    request: str
    user_id: str
    user_name: str | None
    created_at: float


@dataclass(frozen=True, slots=True)
class Approved:
    user_id: str
    user_name: str | None
    approved_at: float


class LockedOut(Exception):
    def __init__(self, until: float) -> None:
        super().__init__(f"locked out until {until}")
        self.until = until


def directory(home: Path) -> Path:
    legacy = home / "pairing"
    if legacy.is_dir() and any(legacy.iterdir()):
        return legacy
    return home / "platforms" / "pairing"


def _hash(salt: str, code: str) -> str:
    return hashlib.sha256((salt + code).encode()).hexdigest()


class PairingStore:
    def __init__(self, home: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.root = directory(home)
        self.clock = clock

    def _file(self, name: str) -> Path:
        return self.root / name

    def _read(self, name: str) -> dict[str, Any]:
        value = read_json(self._file(name))
        return value if isinstance(value, dict) else {}

    def _update(self, name: str, change: Callable[[dict[str, Any]], Any]) -> Any:
        self.root.mkdir(parents=True, exist_ok=True)
        result: list[Any] = []

        def apply(current: Any) -> dict[str, Any]:
            data = dict(current) if isinstance(current, dict) else {}
            result.append(change(data))
            return data

        update_json(self._file(name), apply, default=dict, mode=0o600)
        return result[0] if result else None

    # --- the gateway's side ----------------------------------------------------------------------

    def is_approved(self, platform: str, user_id: str) -> bool:
        return user_id in self._read(f"{platform}-approved.json")

    def request(self, platform: str, user_id: str, user_name: str | None) -> str | None:
        """A new code for *user_id*, or None when they asked within 10 minutes or the platform has
        3 codes pending (the caller says "too many requests")."""
        now = self.clock()
        limit_key = f"{platform}:{user_id}"

        def check_rate(limits: dict[str, Any]) -> bool:
            if now - float(limits.get(limit_key, 0)) < REQUEST_EVERY:
                return False
            limits[limit_key] = now
            return True

        if not self._update("_rate_limits.json", check_rate):
            return None
        code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        salt = secrets.token_hex(8)

        def add(pending: dict[str, Any]) -> bool:
            for key in [k for k, v in pending.items() if now - float(v.get("created_at", 0)) > CODE_TTL]:
                del pending[key]
            if len(pending) >= MAX_PENDING:
                return False
            pending[secrets.token_hex(8)] = {"hash": _hash(salt, code), "salt": salt, "user_id": user_id,
                                             "user_name": user_name, "created_at": now}
            return True

        return code if self._update(f"{platform}-pending.json", add) else None

    def declined_recently(self, platform: str, user_id: str) -> bool:
        """Whether the polite decline went out in the last day; marks it sent now if not."""
        now = self.clock()
        key = f"{platform}:{user_id}"

        def mark(declined: dict[str, Any]) -> bool:
            if now - float(declined.get(key, 0)) < DECLINE_EVERY:
                return True
            declined[key] = now
            return False

        return bool(self._update("_declined.json", mark))

    # --- the owner's side (`hermes pairing`) ------------------------------------------------------

    def pending(self, platform: str) -> list[Pending]:
        now = self.clock()
        return [Pending(key, str(v.get("user_id")), v.get("user_name"), float(v.get("created_at", 0)))
                for key, v in self._read(f"{platform}-pending.json").items()
                if now - float(v.get("created_at", 0)) <= CODE_TTL]

    def approved(self, platform: str) -> list[Approved]:
        return [Approved(user, v.get("user_name"), float(v.get("approved_at", 0)))
                for user, v in self._read(f"{platform}-approved.json").items() if isinstance(v, dict)]

    def platforms(self) -> list[str]:
        if not self.root.is_dir():
            return []
        names = {p.name.rsplit("-", 1)[0] for p in self.root.glob("*-pending.json")}
        names |= {p.name.rsplit("-", 1)[0] for p in self.root.glob("*-approved.json")}
        return sorted(names)

    def approve(self, platform: str, code_or_request: str) -> Approved | None:
        """Approve by request id or by code; None when neither matches a live request. Raises
        `LockedOut` after too many wrong codes."""
        now = self.clock()
        limits = self._read("_rate_limits.json")
        until = float(limits.get(f"_lockout:{platform}", 0))
        if until > now:
            raise LockedOut(until)
        given = code_or_request.strip()
        code = "".join(given.split()).upper()

        def take(pending: dict[str, Any]) -> dict[str, Any] | None:
            for key, value in list(pending.items()):
                if now - float(value.get("created_at", 0)) > CODE_TTL:
                    continue
                by_id = key == given
                by_code = hmac.compare_digest(_hash(str(value.get("salt", "")), code), str(value.get("hash", "")))
                if by_id or by_code:
                    return pending.pop(key)
            return None

        found = self._update(f"{platform}-pending.json", take)
        if found is None:
            if given not in {p.request for p in self.pending(platform)}:
                self._update("_rate_limits.json", lambda data: _failure(data, platform, now))
            return None
        approved = Approved(str(found["user_id"]), found.get("user_name"), now)
        self._update(f"{platform}-approved.json", lambda data: data.__setitem__(
            approved.user_id, {"user_name": approved.user_name, "approved_at": now}))
        return approved

    def revoke(self, platform: str, user_id: str) -> bool:
        return bool(self._update(f"{platform}-approved.json", lambda data: data.pop(user_id, None) is not None))

    def clear_pending(self) -> int:
        cleared = 0
        for platform in self.platforms():
            cleared += self._update(f"{platform}-pending.json", _clear) or 0
        return cleared


def _clear(data: dict[str, Any]) -> int:
    count = len(data)
    data.clear()
    return count


def _failure(data: dict[str, Any], platform: str, now: float) -> None:
    key = f"_failures:{platform}"
    data[key] = int(data.get(key, 0)) + 1
    if data[key] >= MAX_FAILURES:
        data[f"_lockout:{platform}"] = now + LOCKOUT
        data[key] = 0



def qr_matrix(link: str) -> tuple[str, ...]:
    import qrcode

    code = qrcode.QRCode(border=4)
    code.add_data(link)
    return tuple("".join("1" if cell else "0" for cell in line) for line in code.get_matrix())
