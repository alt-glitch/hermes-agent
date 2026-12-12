"""Move the apps of a free-tier login on an explicit CLI or Desktop upgrade.

Record the guest before replacing it. Only a saved account with the same
identity and Portal origin may complete the transfer, even on a later run.
Reserve an attempt under the records lock, then release it before the POST.
"""

import hashlib
import json
import math
import os
import re
import stat
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass

from hermes.core import fs
from hermes.core.home import home_key
from hermes.core.json import JsonObject, as_int, as_object, as_str, to_json
from hermes.core.units import EpochSeconds, seconds
from hermes.model.credentials.login import free_tier, nous
from hermes.model.credentials.login.flow import reply_json, retry_after
from hermes.model.credentials.oauth import Places, Post, TokenRequest, jwt_claims
from hermes.model.credentials.store import AuthSnapshot, AuthStore

_ACTIVE = ("pending", "retrying")
_DELAYS = (60, 600, 3600, 21600)
_FINAL = ("invalid_request", "client_not_allowed", "account_locked")
_RETIRED = ("unknown_token", "already_retired")
_CHANGED = "The Nous login changed during sign-in. Run `hermes auth upgrade` again."
_INVALID = "Cannot read the saved free-tier app transfer. Check guest_handoff.json before upgrading."
type Login = Mapping[str, object]


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def _account(state: Login) -> str:
    claims = jwt_claims(str(state.get("access_token") or ""))
    subject = claims.get("sub")
    if isinstance(subject, str) and subject:
        return _digest(json.dumps([claims.get("iss"), subject, claims.get("org_id")]))
    return _digest(str(state.get("refresh_token") or state.get("access_token") or ""))


def _token(state: Login | None) -> str:
    if not state or not free_tier.is_guest(state):
        return ""
    value = state.get("anon_token")
    if not isinstance(value, str) or not value.startswith("anon_"):
        raise ValueError("Cannot read the free-tier login.")
    return value


def guest(snapshot: AuthSnapshot, places: Places) -> Login | None:
    """The profile being upgraded must own the login. Never move a different shared login."""
    if snapshot.corrupt:
        raise ValueError("Repair auth.json before upgrading.")
    local = snapshot.provider_state("nous")
    if snapshot.borrows("nous") and free_tier.is_guest(local):
        raise ValueError("Run `hermes auth upgrade` in the profile that owns this free-tier login.")
    shared = nous.read_shared(places)
    if free_tier.is_guest(shared) and _token(local) != _token(shared):
        raise ValueError("The shared free-tier login belongs to another profile. Upgrade that profile first.")
    if free_tier.is_guest(local) and shared and not free_tier.is_guest(shared):
        raise ValueError("A different Nous account is already shared. Check your sign-in before upgrading.")
    return local if _token(local) else None


@contextmanager
def _records(places: Places) -> Generator[dict[str, JsonObject]]:
    path = nous.shared_path(places).with_name("guest_handoff.json")
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError(_INVALID)
    path.parent.mkdir(parents=True, exist_ok=True)
    with fs.FileLock(path.with_suffix(".lock")):
        if os.path.lexists(path):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1 << 20:
                raise ValueError(_INVALID)
        state = fs.read_json(path)
        if state is fs.MISSING:
            state = {"_schema": 1, "records": {}}
        if not isinstance(state, dict) or state.get("_schema") != 1:
            raise ValueError(_INVALID)
        raw = as_object(state.get("records"))
        if raw is None:
            raise ValueError(_INVALID)
        records: dict[str, JsonObject] = {}
        for key, raw_record in raw.items():
            if (record := as_object(raw_record)) is None:
                raise ValueError(_INVALID)
            records[key] = record
        before = json.dumps(records)
        yield records
        if json.dumps(records) != before:
            state["records"] = records
            fs.write_json(path, state, mode=0o600, sort_keys=True)


def save[T](store: AuthStore, places: Places, prior: AuthSnapshot, account: Login, now: EpochSeconds,
         persist: Callable[[], T]) -> T:
    """Commit the pending transfer before the login change. No grant is overwritten on a failed record write."""
    with store.lock():
        current = store.read()
        if prior.provider_state("nous") != current.provider_state("nous"):
            raise ValueError(_CHANGED)
        if previous := guest(current, places):
            token = _token(previous)
            portal = free_tier.portal(previous, places.environ)
            if portal != account.get("portal_base_url"):
                raise ValueError("The Nous Portal origin changed.")
            key = _digest(token)
            home = home_key(str(places.home))
            with _records(places) as records:
                old = records.get(key)
                if old is None:
                    records[key] = {"state": "pending", "anon_token": token, "attempts": 0, "profiles": [home],
                                    "created_at": nous.iso(now), "updated_at": nous.iso(now),
                                    "account": _account(account), "portal": portal}
                elif not _matches(old, home, account):
                    raise ValueError("Another sign-in already started moving these free-tier apps.")
                elif old.get("state") in _ACTIVE:
                    _pending(old, key)
                elif old.get("state") not in ("claimed", "gone"):
                    raise ValueError(_INVALID)
        return persist()


def _matches(record: Login, home: str, account: Login) -> bool:
    return (record.get("profiles") == [home] and record.get("account") == _account(account)
            and record.get("portal") == account.get("portal_base_url"))


def _pending(row: JsonObject, key: str) -> tuple[str, int, int | float]:
    token = row.get("anon_token")
    if not isinstance(token, str) or not token.startswith("anon_") or _digest(token) != key:
        raise ValueError(_INVALID)
    count = as_int(row.get("attempts"))
    due = row.get("next_attempt_at", 0)
    if (count is None or count < 0 or not isinstance(due, int | float) or isinstance(due, bool)
            or (isinstance(due, float) and not math.isfinite(due))):
        raise ValueError(_INVALID)
    return token, count, due


@dataclass(frozen=True, slots=True)
class Outcome:
    state: str
    error: str = ""
    probably_moved: bool = False
    email: str = ""
    kind: str = ""
    moved: tuple[str, ...] = ()
    dropped: tuple[str, ...] = ()
    cohort: bool = False


RETRY = "To retry moving your free-tier apps, run `hermes auth upgrade` again in a few minutes."
_FAILURE = {
    "client_not_allowed": " This sign-in can't receive them. Sign in again with `hermes auth add nous`.",
    "account_locked": " This Nous account is locked.",
}


def lines(view: Outcome, app_title: Callable[[str], str]) -> list[str]:
    state = view.state
    if state in ("pending", "retrying"):
        return [RETRY]
    if state == "failed":
        return ["Your free-tier apps could not be moved." + _FAILURE.get(view.error, "")]
    if state == "gone":
        return ["Your free-tier apps were probably moved already." if view.probably_moved
                else "Nothing left to move from the free tier."]
    if state != "claimed":
        return []
    where = view.email or "your account"
    moved = [app_title(slug) for slug in view.moved]
    dropped = [app_title(slug) for slug in view.dropped]
    kind = view.kind
    if kind in ("moved", "swapped") and moved:
        output = [f"Your apps moved to {where}: {', '.join(moved)}."]
    elif kind == "conflict":
        output = [f"{where} already had its own apps, so the free-tier apps stayed behind."]
    elif kind in ("none", "moved", "swapped"):
        output = ["There were no free-tier apps to move."]
    else:
        output = ["Any free-tier apps are in this account now."]
    if dropped:
        output.append(f"Reconnect in {where}: {', '.join(dropped)}.")
    return output


def _slugs(raw: object, excluded: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(s for s in raw[:100] if isinstance(s, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", s)
                 and not any(secret in s for secret in excluded if secret))


def _result(status: int, payload: JsonObject, attempt: int, excluded: tuple[str, ...]) -> Outcome:
    if status == 200 and payload.get("status") == "claimed":
        apps = as_object(payload.get("connectors")) or {}
        kind = as_str(apps.get("kind"))
        email = as_str(payload.get("account_email")) or ""
        if len(email) > 254 or not re.fullmatch(r"[\w.+-]+@[\w.-]+", email) or any(s in email for s in excluded if s):
            email = ""
        return Outcome("claimed", email=email,
                       kind=kind if kind in ("none", "moved", "swapped", "conflict") else "unknown",
                       moved=_slugs(apps.get("moved_toolkits"), excluded),
                       dropped=_slugs(apps.get("dropped_toolkits"), excluded),
                       cohort=payload.get("cohort_carried") is True)
    code = as_str(payload.get("error")) or ""
    if code in _RETIRED:
        return Outcome("gone", code, probably_moved=code == "already_retired" or attempt > 1)
    if code in _FINAL or attempt > len(_DELAYS):
        return Outcome("failed", code if code in _FINAL else "")
    return Outcome("retrying")


def _apply(record: JsonObject, result: Outcome, delay: float | None, now: EpochSeconds, count: int) -> None:
    record.update(updated_at=nous.iso(now), next_attempt_at=None, state=result.state, error=result.error or None)
    if result.state == "claimed":
        record["result"] = to_json({"account_email": result.email or None, "connectors_kind": result.kind,
                                    "moved_toolkits": result.moved, "dropped_toolkits": result.dropped,
                                    "cohort_carried": result.cohort})
    elif result.state == "gone":
        record["probably_moved"] = result.probably_moved
    elif result.state == "retrying":
        wait = delay if delay and math.isfinite(delay) else _DELAYS[count]
        record["next_attempt_at"] = now + wait
    if result.state in ("claimed", "gone"):
        record.pop("anon_token", None)


def transfer(store: AuthStore, places: Places, post: Post, clock: Callable[[], EpochSeconds]) -> list[Outcome]:
    """Retry due transfers on this explicit upgrade only. Return display data without credentials."""
    path = nous.shared_path(places).with_name("guest_handoff.json")
    if not path.exists():
        return []
    snapshot = store.read()
    account = snapshot.provider_state("nous")
    if not account or snapshot.borrows("nous") or free_tier.is_guest(account):
        return []
    home = home_key(str(places.home))
    with _records(places) as records:
        due = [key for key, row in records.items() if row.get("state") in _ACTIVE and _matches(row, home, account)]
    return [_attempt(store, places, post, home, key, clock) for key in due]


def transfer_guest(store: AuthStore, places: Places, previous: Login, post: Post,
                   clock: Callable[[], EpochSeconds]) -> Outcome:
    """Desktop only moves the guest just upgraded. Leave any unrelated pending transfers alone."""
    return _attempt(store, places, post, home_key(str(places.home)), _digest(_token(previous)), clock,
                    surface="desktop")


def _attempt(store: AuthStore, places: Places, post: Post, home: str, key: str,
             clock: Callable[[], EpochSeconds], *, surface: str = "cli") -> Outcome:
    with store.lock(), _records(places) as records:
        now = clock()
        snapshot = store.read()
        account = snapshot.provider_state("nous")
        if not account or snapshot.borrows("nous") or free_tier.is_guest(account):
            return Outcome("idle")
        row = records.get(key)
        if not row or row.get("state") not in _ACTIVE or not _matches(row, home, account):
            return Outcome("idle")
        origin = free_tier.portal(account, places.environ)
        bearer = account.get("access_token")
        if not isinstance(bearer, str) or not bearer or origin != account.get("portal_base_url"):
            raise ValueError("The Nous Portal or account changed.")
        token, count, due = _pending(row, key)
        if due > now:
            return Outcome("retrying")
        row.update(attempts=count + 1, last_attempt_at=nous.iso(now), next_attempt_at=now + 30)
    headers = (*free_tier._headers(free_tier.Client.installed(surface), places.environ),
               ("authorization", f"Bearer {bearer}"))
    request = TokenRequest(f"{origin}/api/anonymous/claim", headers, json.dumps({"token": token}).encode(), seconds(10))
    try:
        reply = post(request)
        status, payload, delay = reply.status, reply_json(reply), retry_after(reply)
    except (OSError, ValueError, RecursionError):
        status, payload, delay = 0, {}, None
    with _records(places) as records:
        row = records.get(key)
        if (not row or row.get("state") not in _ACTIVE or as_int(row.get("attempts")) != count + 1
                or not _matches(row, home, account) or row.get("anon_token") != token):
            return Outcome("idle")
        excluded = (token, bearer, str(account.get("refresh_token") or ""),
                    places.environ.get(free_tier.SECRET_ENV, ""))
        result = _result(status, as_object(payload) or {}, count + 1, excluded)
        _apply(row, result, delay, clock(), count)
        return result
