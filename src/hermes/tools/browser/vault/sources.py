"""Password managers as login sources beside the local vault (main agent/vault_backends: base.py,
bitwarden.py, onepassword.py, unlock.py).

1Password (`op`) and Bitwarden Password Manager (`bw`) are picked up when their CLI is installed, unless
the profile turned one off (`vault.<name>.enabled: false`). Each is locked until the person unlocks it
for this process with the master password: the CLI turns it into a session token (`op signin --raw`,
`bw unlock --raw`), held by `Sessions` in memory only, dropped after 30 idle minutes (by a timer, not
at the next call) or on Lock, and handed only to that manager's own CLI calls. The master password
reaches the CLI on stdin (op) or in the child's environment (bw, which refuses a piped one), never
argv, never this process's environment, never a log.

This module lists logins (metadata only). Filling one into a page is the browser tool's.
"""

import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.text import strip_ansi
from hermes.core.units import Seconds, seconds
from hermes.tools.browser.vault.keys import VaultError
from hermes.tools.browser.vault.store import normalize_origin

if TYPE_CHECKING:
    from hermes.core.config.views import VaultSection

IDLE_SECONDS = 30 * 60
_TIMEOUT = 30.0
# What a manager CLI needs from the parent environment (main's allowlists): never a broad token pattern.
_BW_ENV = ("PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SystemRoot", "TMPDIR", "TMP", "TEMP",
           "XDG_CONFIG_HOME", "BITWARDENCLI_APPDATA_DIR")
_OP_ENV = ("PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SystemRoot", "TMPDIR", "TMP", "TEMP",
           "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "OP_CONFIG_DIR", "OP_ACCOUNT", "OP_LOAD_DESKTOP_APP_SETTINGS")


class SourceError(RuntimeError):
    """A manager could not do what was asked; the message is safe to show (no secret in it)."""


class Locked(SourceError):
    """The manager needs unlocking for this session first."""


class Manager(StrEnum):
    ONEPASSWORD = "onepassword"
    BITWARDEN = "bitwarden"

    @property
    def display_name(self) -> str:
        return "1Password" if self is Manager.ONEPASSWORD else "Bitwarden"

    @property
    def prefix(self) -> str:
        """Handles are namespaced by source, so a handle names the manager that resolves it."""
        return "op:" if self is Manager.ONEPASSWORD else "bw:"


def installed(manager: Manager, settings: VaultSection, environ: Mapping[str, str]) -> bool:
    """The CLI is reachable: a pinned `binary_path` is used as is (never a PATH fallback). Discovery
    never runs a manager."""
    section = settings.onepassword if manager is Manager.ONEPASSWORD else settings.bitwarden
    if path := section.binary_path:
        return os.access(path, os.X_OK) if manager is Manager.ONEPASSWORD else Path(path).is_file()
    binary = "op" if manager is Manager.ONEPASSWORD else "bw"
    return shutil.which(binary, path=environ.get("PATH", "")) is not None


def turned_off(manager: Manager, settings: VaultSection) -> bool:
    """Detected managers are on by default; only an explicit `enabled: false` opts out."""
    section = settings.onepassword if manager is Manager.ONEPASSWORD else settings.bitwarden
    return section.enabled is False


def detected(settings: VaultSection, environ: Mapping[str, str]) -> Iterator[tuple[Manager, bool, bool]]:
    """Each manager with whether its CLI is installed and whether the profile turned it off."""
    for manager in Manager:
        yield manager, installed(manager, settings, environ), turned_off(manager, settings)


@dataclass(slots=True)
class _Token:
    value: str = field(repr=False)
    last_used: float


class Sessions:
    """This process's unlocked managers. A lock bumps the manager's generation, and an unlock that began
    before it never commits afterwards: a slow `bw unlock` must not undo a Lock the person saw succeed."""

    __slots__ = ("_clock", "_generations", "_guard", "_idle", "_start_timer", "_timer", "_tokens")

    def __init__(self, *, idle: float = IDLE_SECONDS, clock: Callable[[], float] = time.monotonic,
                 start_timer: Callable[[Seconds, Callable[[], None]], threading.Timer] | None = None) -> None:
        self._guard = threading.Lock()
        self._tokens: dict[Manager, _Token] = {}
        self._generations: dict[Manager, int] = {}
        self._idle = idle
        self._clock = clock
        self._start_timer = start_timer or _daemon_timer
        self._timer: threading.Timer | None = None

    def __repr__(self) -> str:
        return f"Sessions(unlocked={sorted(self._tokens)})"

    def begin(self, manager: Manager) -> int:
        with self._guard:
            return self._generations.get(manager, 0)

    def commit(self, manager: Manager, token: str, generation: int) -> bool:
        with self._guard:
            if generation != self._generations.get(manager, 0):
                return False
            self._tokens[manager] = _Token(token, self._clock())
            self._arm()
            return True

    def token(self, manager: Manager) -> str | None:
        """For a real manager call: refreshes the idle timer."""
        return self._live(manager, touch=True)

    def unlocked(self, manager: Manager) -> bool:
        """A status read: never extends the idle time."""
        return self._live(manager, touch=False) is not None

    def lock(self, manager: Manager | None = None) -> None:
        with self._guard:
            for each in Manager if manager is None else (manager,):
                self._tokens.pop(each, None)
                self._generations[each] = self._generations.get(each, 0) + 1
            self._settle()

    def expire(self) -> None:
        """Drop every token idle past its time (the timer calls this)."""
        with self._guard:
            self._timer = None
            now = self._clock()
            for manager in [m for m, t in self._tokens.items() if self._expired(t, now)]:
                del self._tokens[manager]
            self._arm()

    def _live(self, manager: Manager, *, touch: bool) -> str | None:
        with self._guard:
            token = self._tokens.get(manager)
            if token is None:
                return None
            now = self._clock()
            if self._expired(token, now):
                del self._tokens[manager]
                self._settle()
                return None
            if touch:
                token.last_used = now
            return token.value

    def _expired(self, token: _Token, now: float) -> bool:
        # One deadline for the check and the timer: `now - last_used >= idle` and a timer armed for
        # `last_used + idle - now` can disagree in floats, keeping a token while arming a zero delay.
        return token.last_used + self._idle <= now

    def _arm(self) -> None:
        # One timer for the earliest expiry; a touch only moves expiry later, so it may fire early, find
        # nothing expired and arm again.
        if self._timer is None and self._tokens:
            due = min(t.last_used for t in self._tokens.values()) + self._idle - self._clock()
            self._timer = self._start_timer(seconds(max(due, 0.0)), self.expire)

    def _settle(self) -> None:
        if not self._tokens and self._timer is not None:
            self._timer.cancel()
            self._timer = None


def _daemon_timer(delay: Seconds, run: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(delay + 0.01, run)
    timer.daemon = True
    timer.start()
    return timer


@dataclass(frozen=True, slots=True)
class Login:
    """A manager's login, metadata only."""

    id: str
    label: str
    origin: str
    identifier: str | None
    created_at: str


def _run(argv: Sequence[str], env: Mapping[str, str], *, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(list(argv), env=dict(env), input=stdin, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=_TIMEOUT, check=False,
                              stdin=subprocess.DEVNULL if stdin is None else None)
    except subprocess.TimeoutExpired:
        raise SourceError(f"{Path(argv[0]).name} timed out after {_TIMEOUT:.0f}s") from None
    except OSError as error:
        raise SourceError(f"failed to run {Path(argv[0]).name}: {error.strerror or error}") from None


def _origins(urls: Sequence[str]) -> list[str]:
    out: list[str] = []
    for url in urls:
        try:
            origin = normalize_origin(url)
        except VaultError:
            continue
        if origin and origin not in out:
            out.append(origin)
    return out


class Bitwarden:
    """`bw`: unlock with `--passwordenv` (the CLI rejects a piped password), list type-1 (login) items."""

    manager = Manager.BITWARDEN

    def __init__(self, settings: VaultSection, environ: Mapping[str, str], sessions: Sessions) -> None:
        self._binary = settings.bitwarden.binary_path or shutil.which("bw", path=environ.get("PATH", "")) or ""
        self._environ = environ
        self._sessions = sessions

    def _env(self, token: str | None) -> dict[str, str]:
        env = {k: self._environ[k] for k in _BW_ENV if k in self._environ}
        env["NO_COLOR"] = "1"
        if token:
            env["BW_SESSION"] = token
        return env

    def _bw(self) -> str:
        if not self._binary:
            raise SourceError("Bitwarden CLI (bw) not found — install it or set vault.bitwarden.binary_path")
        return self._binary

    def unlocked(self) -> bool:
        return self._sessions.unlocked(self.manager)

    def unlock(self, password: str) -> None:
        generation = self._sessions.begin(self.manager)
        env = {**self._env(None), "HERMES_BW_MASTER": password}
        done = _run([self._bw(), "unlock", "--raw", "--nointeraction", "--passwordenv", "HERMES_BW_MASTER"], env)
        token = done.stdout.strip()
        if done.returncode != 0 or not token:
            error = strip_ansi(done.stderr).strip().replace(password, "[REDACTED]")[:200]
            if "not logged in" in error.lower():
                error = "not logged in — run `bw login` once in a terminal first"
            raise SourceError(f"Bitwarden unlock failed: {error or 'no session key'}")
        if not self._sessions.commit(self.manager, token, generation):
            raise SourceError("Bitwarden was locked while unlocking; try again")

    def _call(self, *args: str) -> str:
        token = self._sessions.token(self.manager)
        if token is None:
            raise Locked(f"{self.manager.display_name} is locked")
        done = _run([self._bw(), *args, "--nointeraction"], self._env(token))
        if done.returncode != 0:
            error = strip_ansi(done.stderr)
            if "locked" in error.lower() or "session" in error.lower():
                self._sessions.lock(self.manager)
                raise Locked(f"{self.manager.display_name} is locked")
            raise SourceError(f"bw failed: {error.strip()[:200]}")
        return done.stdout

    def logins(self) -> list[Login]:
        if not self.unlocked():
            return []
        raw = json.loads(self._call("list", "items") or "[]")
        out: list[Login] = []
        for item in raw if isinstance(raw, list) else []:
            login = item.get("login") if isinstance(item, dict) else None
            if item.get("type") != 1 or not isinstance(login, dict):
                continue
            # Bitwarden's URI match "Never" (5) is not a fill target.
            uris = [str(uri.get("uri") or "") for uri in login.get("uris") or []
                    if isinstance(uri, dict) and uri.get("match") != 5]
            origins = _origins(uris)
            if not origins:
                continue
            username = str(login.get("username") or "").strip() or None
            out.append(Login(f"{self.manager.prefix}{item.get('id')}", str(item.get("name") or origins[0]),
                             origins[0], username, str(item.get("creationDate") or "")))
        return out


class OnePassword:
    """`op`: unlock with `op signin --raw` (password on stdin), or a service-account token from the profile's
    secrets (then it is never locked); list Login items."""

    manager = Manager.ONEPASSWORD

    def __init__(self, settings: VaultSection, environ: Mapping[str, str], secrets: Mapping[str, str],
                 sessions: Sessions) -> None:
        section = settings.onepassword
        self._binary = section.binary_path or shutil.which("op", path=environ.get("PATH", "")) or ""
        self._account = section.account or ""
        self._service = secrets.get(section.service_account_token_env or "OP_SERVICE_ACCOUNT_TOKEN", "")
        # Connect credentials outrank a service token inside op, so they are read from `secrets` (the
        # profile's .env over this process's environment, as main's get_secret in a one-profile process)
        # like the service token, never copied over by the environment allowlist.
        self._connect = {k: secrets[k] for k in ("OP_CONNECT_HOST", "OP_CONNECT_TOKEN") if secrets.get(k)}
        self._environ = environ
        self._sessions = sessions

    def _env(self, token: str | None) -> dict[str, str]:
        env = {k: self._environ[k] for k in _OP_ENV if k in self._environ}
        env.update(self._connect)
        env["NO_COLOR"] = "1"
        if self._account:
            env["OP_ACCOUNT"] = self._account
        if self._service:
            env["OP_SERVICE_ACCOUNT_TOKEN"] = self._service
        elif token:
            env[f"OP_SESSION_{self._account}" if self._account else "OP_SESSION"] = token
        return env

    def _op(self) -> str:
        if not self._binary:
            raise SourceError("1Password CLI (op) not found — install it or set vault.onepassword.binary_path")
        return self._binary

    def unlocked(self) -> bool:
        return bool(self._service) or self._sessions.unlocked(self.manager)

    def unlock(self, password: str) -> None:
        generation = self._sessions.begin(self.manager)
        argv = [self._op(), "signin", "--raw", *(["--account", self._account] if self._account else [])]
        done = _run(argv, self._env(None), stdin=password + "\n")
        token = done.stdout.strip()
        if done.returncode != 0 or not token:
            error = strip_ansi(done.stderr).strip().replace(password, "[REDACTED]")[:200]
            raise SourceError(f"1Password unlock failed: {error or 'no session token'}")
        if not self._sessions.commit(self.manager, token, generation):
            raise SourceError("1Password was locked while unlocking; try again")

    def _call(self, *args: str) -> str:
        token = None if self._service else self._sessions.token(self.manager)
        if not self._service and token is None:
            raise Locked(f"{self.manager.display_name} is locked")
        done = _run([self._op(), *args], self._env(token))
        if done.returncode != 0:
            error = strip_ansi(done.stderr)
            # A service account holds no session: its auth failure is op's own error, not a lock.
            if not self._service and any(w in error.lower() for w in ("session", "sign in", "not signed in")):
                self._sessions.lock(self.manager)
                raise Locked(f"{self.manager.display_name} is locked")
            raise SourceError(f"op failed: {error.strip()[:200]}")
        return done.stdout

    def logins(self) -> list[Login]:
        if not self.unlocked():
            return []
        raw = json.loads(self._call("item", "list", "--categories", "Login", "--format", "json") or "[]")
        out: list[Login] = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            urls = [str(u["href"]) for u in item.get("urls") or [] if isinstance(u, dict) and u.get("href")]
            origins = _origins(urls)
            if not origins:
                continue
            username = str(item.get("additional_information") or "").strip() or None
            out.append(Login(f"{self.manager.prefix}{item.get('id')}", str(item.get("title") or origins[0]),
                             origins[0], username, str(item.get("created_at") or "")))
        return out


def source(manager: Manager, settings: VaultSection, environ: Mapping[str, str], secrets: Mapping[str, str],
           sessions: Sessions) -> Bitwarden | OnePassword:
    if manager is Manager.BITWARDEN:
        return Bitwarden(settings, environ, sessions)
    return OnePassword(settings, environ, secrets, sessions)
