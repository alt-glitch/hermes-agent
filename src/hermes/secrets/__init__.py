"""External secret sources (`secrets.*`): API keys pulled from Bitwarden Secrets Manager (`bws`) and 1Password
(`op read`) into a profile's environment, after its `.env` and before anything reads a credential.

As `main`'s agent/secret_sources (registry.apply_all, bitwarden.py, onepassword.py): a disabled source never runs
a binary; a source never prompts and never stops a start (its failure is one warning, the session goes on with
what `.env` and the shell had). Precedence per variable, most specific intent first: a name in
`secrets.preserve_existing` keeps the value it already has; an existing `.env`/shell value wins unless the source's
`override_existing` (default true); mapped sources (1Password's `env:` map) before bulk ones (a Bitwarden project),
each shape in `secrets.sources` order; the first source to supply a name keeps it and a later one is reported as a
conflict. A source's own bootstrap token and Hermes' launch-only keys are never overwritten. Under a named profile a
credential-shaped `FOO_<PROFILE>` also fills `FOO`. Complete pulls are cached in memory and in the home
(`bws_cache.json`, `op_cache.json`: values only, auth material fingerprinted) for `cache_ttl_seconds`.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from hermes.core.config.env import EnvFile
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import (
    SecretsBitwardenSection,
    SecretsCommandSection,
    SecretsOnepasswordSection,
    SecretsSection,
)
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.secrets import bitwarden as bws
from hermes.secrets import sealed
from hermes.secrets.bitwarden import ErrorKind

logger = logging.getLogger(__name__)
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LAUNCH_ONLY = frozenset({"HERMES_MANAGED_DIR", "HERMES_HOME", "GATEWAY_STATUS_REPORT_URL", "HERMES_INSTALL_STATE_DIR",
                          "HERMES_POOL_CLAIM_SECRET"})
_ALIAS_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_KEY", "_PASSWORD")
_OP_TIMEOUT_S = 30
_ANSI = re.compile(r"\x1b(?:\[[0-9;?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?)")
_OP_ENV_ALLOW = ("PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SystemRoot", "TMPDIR", "TMP", "TEMP",
                 "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "OP_CONFIG_DIR", "OP_ACCOUNT", "OP_CONNECT_HOST",
                 "OP_CONNECT_TOKEN", "OP_LOAD_DESKTOP_APP_SETTINGS", "LANG", "LC_ALL", "SSL_CERT_FILE",
                 "SSL_CERT_DIR", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy")
Shape = Literal["mapped", "bulk"]


@dataclass(frozen=True, slots=True)
class Fetched:
    """One source's pull: what it would contribute, what it warned about, or why it failed."""

    secrets: Mapping[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    error: str | None = None
    kind: ErrorKind | None = None   # why, when *error* is set


@dataclass
class Outcome:
    """One source in a report: its pull and what happened to each name."""

    name: str
    label: str
    fetched: Fetched
    applied: list[str] = field(default_factory=list)
    kept_existing: list[str] = field(default_factory=list)   # `.env`/shell won
    claimed: list[str] = field(default_factory=list)         # an earlier source won
    protected: list[str] = field(default_factory=list)       # a bootstrap token or a launch-only key
    hint: str = ""                                            # the next step for a failed pull ("" for none)


@dataclass
class Report:
    sources: list[Outcome] = field(default_factory=list)
    provenance: dict[str, str] = field(default_factory=dict)  # name -> the source that set it
    conflicts: list[str] = field(default_factory=list)
    earlier: Mapping[str, str] = field(default_factory=dict)   # what an earlier overlay of this home supplied
    unknown: tuple[str, ...] = ()   # names in `secrets.sources` that are no source here (a plugin's, a typo)

    def in_effect(self, environ: Mapping[str, str]) -> dict[str, str]:
        """Every name whose value in *environ* is one a source supplied: what it applied here, and what an earlier
        pass applied (a gateway or ACP profile's environment comes overlaid, so with `override_existing: false` the
        second pass applies nothing, and a pull that fails now applies nothing, yet the values are the vault's)."""
        supplied = {name: value for o in self.sources if o.fetched.error is None
                    for name, value in o.fetched.secrets.items() if environ.get(name) == value}
        earlier = {name: value for name, value in self.earlier.items() if environ.get(name) == value}
        return earlier | supplied | {name: environ[name] for name in self.provenance if name in environ}

    def startup_lines(self) -> list[str]:
        """What `main` prints on stderr when a process first applies the sources (hermes_cli/env_loader.py), the
        unknown names first (`main` logs that warning while it orders the sources; twice, once is enough)."""
        lines = [unknown_line(self.unknown)] if self.unknown else []
        for o in self.sources:
            if o.applied:
                lines.append(f"  {o.label}: applied {len(o.applied)} secret{'s' if len(o.applied) != 1 else ''}")
            if o.fetched.error:
                lines.append(f"  {o.label}: {o.fetched.error}")
                if o.hint:
                    lines.append(f"  {o.label}: \u2192 {o.hint}")
            lines += [f"  {o.label}: {w}" for w in o.fetched.warnings]
        return lines + [f"  Secret sources: {c}" for c in self.conflicts]

    def warnings(self) -> list[str]:
        """One plain line per problem, for the log and the status commands."""
        lines = [unknown_line(self.unknown)] if self.unknown else []
        lines += [f"{o.label}: {o.fetched.error}" for o in self.sources if o.fetched.error]
        lines += [f"{o.label}: {w}" for o in self.sources for w in o.fetched.warnings]
        return lines + self.conflicts


def _fingerprint(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


class _Cache:
    """Complete pulls by key: in this process, and in one file per source in the home (values only, 0600). A TTL of
    zero disables both. The process's one instance owns the memory table."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._memory: dict[tuple[str, str, str], tuple[float, dict[str, str]]] = {}

    def get(self, home: Path, basename: str, key: str, ttl: Seconds,
            disk: Callable[[], tuple[dict[str, str], EpochSeconds] | None] | None = None) -> dict[str, str] | None:
        """A pull at most *ttl* old: this process's, else the home's file (*disk* reads another one: the sealed)."""
        if ttl <= 0:
            return None
        now = time.time()
        with self._lock:
            hit = self._memory.get((str(home), basename, key))
        if hit is not None and now - hit[0] < ttl:
            return dict(hit[1])
        if disk is not None:
            if (found := disk()) is None:
                return None
            self.remember(home, basename, key, *found)
            return dict(found[0])
        found = self._read(home, basename, key)
        if found is None or not 0 <= now - found[1] < ttl:
            return None
        self.remember(home, basename, key, *found)
        return dict(found[0])

    def remember(self, home: Path, basename: str, key: str, secrets: Mapping[str, str],
                 fetched_at: EpochSeconds) -> None:
        with self._lock:
            self._memory[(str(home), basename, key)] = (fetched_at, dict(secrets))

    def stale(self, home: Path, basename: str, key: str) -> tuple[dict[str, str], EpochSeconds] | None:
        """The home's last good pull for *key*, however old (the stand-in while the vault cannot be reached)."""
        return self._read(home, basename, key)

    def _read(self, home: Path, basename: str, key: str) -> tuple[dict[str, str], EpochSeconds] | None:
        try:
            entry = json.loads((home / basename).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict) or entry.get("key") != key or not isinstance(entry.get("secrets"), dict):
            return None
        fetched = entry.get("fetched_at")
        if not isinstance(fetched, (int, float)) or isinstance(fetched, bool):
            return None
        return ({k: v for k, v in entry["secrets"].items() if isinstance(k, str) and isinstance(v, str)},
                epoch_seconds(fetched))

    def put(self, home: Path, basename: str, key: str, ttl: Seconds, secrets: Mapping[str, str], *,
            disk: bool = True) -> None:
        """Keep a pull for *ttl*: in this process, and (*disk*) in the home's file."""
        if ttl <= 0:
            return
        now = time.time()
        self.remember(home, basename, key, secrets, epoch_seconds(now))
        if not disk:
            return
        path = home / basename
        partial = path.with_name(f".{basename}.{os.getpid()}.tmp")
        try:
            fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump({"key": key, "secrets": dict(secrets), "fetched_at": now}, out)
            os.replace(partial, path)
        except OSError:
            partial.unlink(missing_ok=True)

    def clear(self, home: Path, basename: str) -> None:
        """Forget *basename*'s pulls for *home*, here and on disk: after a token rotation the next start reads fresh
        instead of serving what the old token fetched (`main`'s `clear_caches`)."""
        with self._lock:
            for key in [k for k in self._memory if k[0] == str(home) and k[1] == basename]:
                del self._memory[key]
        (home / basename).unlink(missing_ok=True)


CACHE = _Cache()


class _Applied:
    """What the sources last supplied to each home's environment in this process, replaced by every overlay that
    pulled something (main's `publish_secret_source_values`, one set per home). A later pass that fetches nothing (the
    vault went away) still knows which of the environment's values are the vault's, so they stay masked."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_home: dict[str, dict[str, str]] = {}

    def remember(self, home: Path, values: Mapping[str, str]) -> None:
        with self._lock:
            self._by_home[str(home)] = dict(values)

    def of(self, home: Path) -> dict[str, str]:
        with self._lock:
            return dict(self._by_home.get(str(home), {}))


APPLIED = _Applied()


type Section = SecretsBitwardenSection | SecretsOnepasswordSection | SecretsCommandSection


@dataclass(frozen=True, slots=True)
class Source:
    """A secret backend as the orchestrator sees it."""

    name: str
    label: str
    shape: Shape
    section: Callable[[SecretsSection], Section]
    token_env: Callable[[Section], str]   # its bootstrap token's variable: never overwritten by a source
    fetch: Callable[[Section, Path, Mapping[str, str]], Fetched]
    hints: Mapping[ErrorKind, str] = field(default_factory=dict)   # its own next steps, over `_HINTS`

    def remediation(self, section: Section, kind: ErrorKind | None) -> str:
        """One line saying what to do about a failed pull (`main`'s SecretSource.remediation)."""
        if kind is None:
            return ""
        template = self.hints.get(kind) or _HINTS.get(kind, "")
        return template.format(name=self.name, token_env=self.token_env(section))


_HINTS: dict[ErrorKind, str] = {
    ErrorKind.NOT_CONFIGURED: "Run `hermes secrets {name} setup` to finish configuration.",
    ErrorKind.BINARY_MISSING: "Run `hermes secrets {name} setup` to install the helper CLI.",
    ErrorKind.AUTH_FAILED: "Credentials rejected \u2014 run `hermes secrets {name} setup` to re-authenticate.",
    ErrorKind.AUTH_EXPIRED: "Credentials expired \u2014 run `hermes secrets {name} setup` to re-authenticate.",
    ErrorKind.NETWORK: "Network problem reaching the secrets backend \u2014 check connectivity and retry.",
    ErrorKind.TIMEOUT: "Backend was slow \u2014 raise secrets.{name}.timeout_seconds if this recurs.",
    ErrorKind.RATE_LIMITED: "Backend rate-limited the fetch \u2014 stagger restarts of profiles sharing one account.",
}
"""`main`'s generic next step per failure (agent/secret_sources/base.py `_GENERIC_REMEDIATION`)."""
_BITWARDEN_AUTH = ("Run `hermes secrets bitwarden token` to paste a fresh access token (create one in the Bitwarden "
                   "web app: Secrets Manager \u2192 Machine accounts \u2192 Access tokens).  Wrong region?  Re-run "
                   "`hermes secrets bitwarden setup` and pick EU/self-hosted.")
_ONEPASSWORD_AUTH = ("Run `hermes secrets onepassword token` to paste a fresh service-account token ({token_env}), or "
                     "`op signin` for an interactive session.")
_ONEPASSWORD_MISSING = ("Install the 1Password CLI (https://developer.1password.com/docs/cli/get-started/) or set "
                        "secrets.onepassword.binary_path.")


def _bitwarden_token(section: Section) -> str:
    name = section.access_token_env if isinstance(section, SecretsBitwardenSection) else ""
    return name.strip() or "BWS_ACCESS_TOKEN"


def _bitwarden(section: Section, home: Path, environ: Mapping[str, str]) -> Fetched:
    assert isinstance(section, SecretsBitwardenSection)
    token_env = _bitwarden_token(section)
    token = environ.get(token_env, "").strip()
    if not token:
        return Fetched(error=f"secrets.bitwarden.enabled is true but {token_env} is not set.  "
                             "Run `hermes secrets bitwarden setup`.", kind=ErrorKind.NOT_CONFIGURED)
    if not section.project_id:
        return Fetched(error="secrets.bitwarden.project_id is empty.  Run `hermes secrets bitwarden setup`.",
                       kind=ErrorKind.NOT_CONFIGURED)
    try:  # checked before the cache: a refused value never serves an entry, and the key holds the checked form
        project = bws.project(section.project_id)
        server = bws.endpoint(section.server_url)
    except bws.SecretsError as error:
        return Fetched(error=str(error), kind=error.kind)
    ttl = seconds(section.cache_ttl_seconds)
    key = "|".join((_fingerprint(token), project, server))
    locked = section.encrypted_cache.enabled   # then the sealed file is the only one on disk
    if (cached := CACHE.get(home, sealed.PLAIN, key, ttl,
                            (lambda: sealed.read(home, key, token, ttl)) if locked else None)) is not None:
        return Fetched(cached)
    if not section.auto_install and not shutil.which("bws", path=environ.get("PATH")):
        return Fetched(error="bws binary not available and auto-install is disabled.  "
                             "Run `hermes secrets bitwarden setup` to install.", kind=ErrorKind.BINARY_MISSING)
    try:
        pulled = bws.pull(home, environ, access_token=token, project=project, server_url=server)
    except bws.SecretsError as error:
        if error.kind in (ErrorKind.NETWORK, ErrorKind.TIMEOUT, ErrorKind.RATE_LIMITED):
            # Only a transport failure falls back: old values must never hide a revoked token (main #102041 family).
            if locked:
                stale, label = sealed.read(home, key, token, seconds(section.encrypted_cache.max_stale_seconds)), \
                    "stale ENCRYPTED disk cache"
            else:
                stale, label = (CACHE.stale(home, sealed.PLAIN, key) if ttl > 0 else None), "stale disk cache"
            if stale is not None:
                CACHE.remember(home, sealed.PLAIN, key, *stale)
                age = int(max(0.0, time.time() - stale[1]))
                return Fetched(stale[0], (f"bws live fetch failed ({error}); falling back to {label} ({age}s old)",))
        message = str(error)
        if error.kind is ErrorKind.AUTH_FAILED:  # say what the raw OAuth reject means first, as `main` does
            message = (f"Bitwarden rejected the machine-account access token ({token_env}) — it was likely revoked, "
                       f"expired, or belongs to another region.  ({message})")
        return Fetched(error=message, kind=error.kind)
    CACHE.put(home, sealed.PLAIN, key, ttl, pulled.secrets, disk=not locked)
    if locked:   # stored whatever the TTL: it is also the outage stand-in (`max_stale_seconds`)
        sealed.write(home, key, token, pulled.secrets, epoch_seconds(time.time()))
    if pulled.dropped:  # logged as `main`'s fetch does (a terminal shows it), besides the source's own warning
        logger.warning("%s", pulled.dropped)
    return Fetched(pulled.secrets, pulled.warnings)


def _op_references(raw: Mapping[str, object]) -> tuple[dict[str, str], list[str]]:
    valid: dict[str, str] = {}
    warnings: list[str] = []
    for name, ref in raw.items():
        if not _NAME.match(name):
            warnings.append(f"Skipping {name!r}: not a valid env-var name")
        elif not isinstance(ref, str):
            warnings.append(f"Skipping {name!r}: reference is not a string")
        elif not ref.strip().startswith("op://"):
            warnings.append(f"Skipping {name!r}: {ref!r} is not an op:// secret reference")
        else:
            valid[name] = ref.strip()
    return valid, warnings


def _op_read(op: str, reference: str, account: str, env: Mapping[str, str]) -> str:
    argv = [op, "read", *(["--account", account] if account else []), "--", reference]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(env),
                              stdin=subprocess.DEVNULL, timeout=_OP_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"op read timed out after {_OP_TIMEOUT_S}s for {reference!r}") from error
    except OSError as error:
        raise RuntimeError(f"op read failed for {reference!r}: {error}") from error
    if done.returncode != 0:
        err = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", done.stderr or "").replace("\x1b", "").strip()[:200]
        raise RuntimeError(f"op read failed for {reference!r}: {err}" if err
                           else f"op read exited {done.returncode} for {reference!r}")
    value = (done.stdout or "").rstrip("\r\n")
    if not value.strip():
        raise RuntimeError(f"op read returned an empty value for {reference!r}")
    return value


def _onepassword_token(section: Section) -> str:
    name = section.service_account_token_env if isinstance(section, SecretsOnepasswordSection) else ""
    return name.strip() or "OP_SERVICE_ACCOUNT_TOKEN"


def _onepassword(section: Section, home: Path, environ: Mapping[str, str]) -> Fetched:
    assert isinstance(section, SecretsOnepasswordSection)
    valid, warnings = _op_references(section.env)
    if not valid:
        return Fetched(warnings=tuple(warnings), error=None if warnings else (
            "secrets.onepassword.enabled is true but the env: map is empty.  Add ENV_VAR: op://vault/item/field "
            "entries."), kind=None if warnings else ErrorKind.NOT_CONFIGURED)
    op = op_binary(section.binary_path, environ)
    if op is None:
        return Fetched(warnings=tuple(warnings), error=missing_op(section.binary_path), kind=ErrorKind.BINARY_MISSING)
    token = environ.get(_onepassword_token(section), "").strip()
    sessions = {k: v for k, v in environ.items() if k.startswith("OP_SESSION_")}
    auth = "\n".join([f"token={token}", f"account={environ.get('OP_ACCOUNT', '')}",
                      f"connect_host={environ.get('OP_CONNECT_HOST', '')}",
                      f"connect_token={environ.get('OP_CONNECT_TOKEN', '')}",
                      *(f"{k}={sessions[k]}" for k in sorted(sessions))])
    refs = "\n".join(f"{name}={valid[name]}" for name in sorted(valid))
    key = "|".join((_fingerprint(auth), section.account, _fingerprint(refs)))
    ttl = seconds(section.cache_ttl_seconds)
    if (cached := CACHE.get(home, "op_cache.json", key, ttl)) is not None:
        return Fetched(cached, tuple(warnings))
    secrets, failed = resolve_op(op, valid, section, environ)
    if not failed and secrets:
        CACHE.put(home, "op_cache.json", key, ttl, secrets)
    return Fetched(secrets, tuple(warnings + failed))


def op_binary(pinned: str, environ: Mapping[str, str]) -> str | None:
    """The `op` to run: *pinned* (`binary_path`) when it is executable, else the one on PATH (`main`'s `find_op`)."""
    if pinned:
        return pinned if os.access(pinned, os.X_OK) else None
    return shutil.which("op", path=environ.get("PATH"))


def missing_op(pinned: str) -> str:
    return (f"secrets.onepassword.binary_path ({pinned!r}) is not an executable op binary." if pinned else
            "secrets.onepassword.enabled is true but the op CLI was not found on PATH.  Install it "
            "(https://developer.1password.com/docs/cli/get-started/) or set secrets.onepassword.binary_path.")


def _op_environ(environ: Mapping[str, str], token: str) -> dict[str, str]:
    sessions = {k: v for k, v in environ.items() if k.startswith("OP_SESSION_")}
    env = {k: environ[k] for k in _OP_ENV_ALLOW if k in environ} | sessions | {"NO_COLOR": "1"}
    if token:
        env["OP_SERVICE_ACCOUNT_TOKEN"] = token
    return env


def resolve_op(op: str, references: Mapping[str, str], section: SecretsOnepasswordSection,
               environ: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """Each reference read fresh with `op read` (no cache): the values, and one warning per reference that failed."""
    env = _op_environ(environ, environ.get(_onepassword_token(section), "").strip())
    secrets: dict[str, str] = {}
    failed: list[str] = []
    for name in sorted(references):
        try:
            secrets[name] = _op_read(op, references[name], section.account, env)
        except RuntimeError as error:
            failed.append(str(error))
    return secrets, failed


def op_references(section: SecretsOnepasswordSection) -> tuple[dict[str, str], list[str]]:
    """The valid `env:` mappings and one warning per one skipped (`main`'s `_validate_references`)."""
    return _op_references(section.env)


@dataclass(frozen=True, slots=True)
class Whoami:
    """One `op whoami`: *identity* when op authenticated; else *ran* says whether op answered at all, *detail*
    its own error text or why it could not start (`main`'s `_WhoamiProbe`)."""

    identity: str = ""
    ran: bool = True
    detail: str = ""


def whoami(op: str, account: str, environ: Mapping[str, str], *, token: str = "") -> Whoami:
    """Run `op whoami`; *token* probes a candidate service-account token (and drops the Connect settings op would
    otherwise prefer) without touching the stored one."""
    env = _op_environ(environ, token or environ.get("OP_SERVICE_ACCOUNT_TOKEN", ""))
    if token:
        env.pop("OP_CONNECT_HOST", None)
        env.pop("OP_CONNECT_TOKEN", None)
    try:
        done = subprocess.run([op, "whoami", *(["--account", account] if account else [])], env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
                              check=False)
    except subprocess.TimeoutExpired:
        return Whoami(ran=False, detail="timed out after 10s")
    except OSError as error:
        return Whoami(ran=False, detail=str(error))
    if done.returncode != 0:
        err = _ANSI.sub("", done.stderr or "").replace("\x1b", "").strip().replace("\n", " ")[:200]
        return Whoami(detail=err or f"op whoami exited {done.returncode}")
    return Whoami(identity=(done.stdout or "").strip().replace("\n", " ")[:120] or "authenticated")


def helper_version(binary: str | Path, environ: Mapping[str, str]) -> str:
    """The first line of `<binary> --version`, or "version unknown" (`main`'s `cli_version`)."""
    env = {k: environ[k] for k in ("PATH", "HOME", "USERPROFILE", "SYSTEMROOT", "TMPDIR", "LANG") if k in environ}
    try:
        done = subprocess.run([str(binary), "--version"], env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "version unknown"
    lines = (done.stdout or done.stderr).strip().splitlines()
    return lines[0] if done.returncode == 0 and lines else "version unknown"


def launch_only(name: str) -> bool:
    """A name only the launch environment sets (`main`'s `is_launch_only_env_key`): no source supplies it."""
    return name.upper() in _LAUNCH_ONLY


def skip_reason(name: str, *, token_env: str, override: bool, preserve: frozenset[str],
                environ: Mapping[str, str]) -> str:
    """Why a source never applies *name* here, decided before any fetch; "" when it would (`main`'s
    onepassword `skip_reason`, the rule `sync` previews and applies)."""
    if name == token_env:
        return "token var"
    if launch_only(name):
        return "launch-only"
    if environ.get(name) and not (override and name not in preserve):
        return "already set"
    return ""


def preserved(section: SecretsSection) -> frozenset[str]:
    """`secrets.preserve_existing`: names whose value from `.env` or the shell no source replaces."""
    return frozenset(n.strip() for n in section.preserve_existing if isinstance(n, str) and n.strip())


_COMMAND_OUTPUT_MAX = 1024 * 1024   # a misbehaving helper cannot fill memory
_COMMAND_HINTS = {
    ErrorKind.NOT_CONFIGURED: "Set secrets.command.command in config.yaml to a fast, non-interactive helper that "
                              "prints KEY=VALUE lines.",
    ErrorKind.INTERNAL: "Run the helper manually in a shell to see its real error — Hermes discards helper stderr so "
                        "diagnostics can't leak secret material.",
}


def _helper(command: str, timeout: Seconds, environ: Mapping[str, str]) -> str | None:
    """The helper's stdout, or None after logging only structured fields (exit code, signal, errno): never the
    command, its stderr (discarded) or a value (`main`'s agent/secret_sources/command.py `_run_helper`)."""
    env = {**environ, "HERMES_SECRET_KEY": ""}   # the key travels as data; at start-up it is empty
    try:
        proc = subprocess.Popen(["/bin/sh", "-c", command], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)  # the timeout kills its whole group
    except OSError as error:
        logger.warning("[secrets:command] helper failed to spawn; resolving no value: errno=%s", error.errno)
        return None
    try:
        out, _discarded = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired, OSError, ValueError):
            proc.communicate(timeout=1.0)
        logger.warning("[secrets:command] helper timed out after %ss; resolving no value", f"{timeout:g}")
        return None
    if proc.returncode != 0:
        code, name = str(proc.returncode), "none"
        if proc.returncode < 0:
            code = "?"
            try:
                name = signal.Signals(-proc.returncode).name
            except ValueError:
                name = str(-proc.returncode)
        logger.warning("[secrets:command] helper failed; resolving no value: code=%s signal=%s", code, name)
        return None
    if len(out) > _COMMAND_OUTPUT_MAX:
        logger.warning("[secrets:command] helper output exceeded the %s-byte cap; resolving no value",
                       _COMMAND_OUTPUT_MAX)
        return None
    return out.decode("utf-8", errors="replace")


def _command(section: Section, home: Path, environ: Mapping[str, str]) -> Fetched:
    """`secrets.command`: one run of the user's own helper, its KEY=VALUE lines read as `.env` lines are (values
    as written, `${..}` left literal, lines that are no assignment skipped)."""
    assert isinstance(section, SecretsCommandSection)
    command = section.command.strip()
    if not command:
        return Fetched(error="secrets.command.enabled is true but secrets.command.command is empty.  Set the helper "
                             "command in config.yaml.", kind=ErrorKind.NOT_CONFIGURED)
    if os.name == "nt":
        return Fetched(error="the 'command' secret source is POSIX-only (needs /bin/sh); skipping on Windows",
                       kind=ErrorKind.NOT_CONFIGURED)
    stdout = _helper(command, seconds(section.helper_timeout_seconds), environ)
    if stdout is None:
        return Fetched(error="helper command failed (see structured fields above); no secrets applied",
                       kind=ErrorKind.INTERNAL)
    secrets = {name: value for name, value in EnvFile(stdout).raw.items() if _NAME.match(name)}
    return Fetched(secrets) if secrets else Fetched(warnings=("helper output was not a KEY=VALUE map; nothing to "
                                                              "apply",))


# Registration order is the default apply order within a shape.
SOURCES = (Source("bitwarden", "Bitwarden Secrets Manager", "bulk", lambda s: s.bitwarden, _bitwarden_token,
                  _bitwarden, {ErrorKind.AUTH_FAILED: _BITWARDEN_AUTH, ErrorKind.AUTH_EXPIRED: _BITWARDEN_AUTH}),
           Source("onepassword", "1Password", "mapped", lambda s: s.onepassword, _onepassword_token, _onepassword,
                  {ErrorKind.AUTH_FAILED: _ONEPASSWORD_AUTH, ErrorKind.AUTH_EXPIRED: _ONEPASSWORD_AUTH,
                   ErrorKind.BINARY_MISSING: _ONEPASSWORD_MISSING}),
           Source("command", "Command helper", "bulk", lambda s: s.command, lambda _s: "", _command, _COMMAND_HINTS))


def unknown(section: SecretsSection) -> tuple[str, ...]:
    """The names `secrets.sources` lists that are no source of this build. A previous-API plugin's source (`main`'s
    `register_secret_source`) is one: such plugins never load here (`hermes plugins doctor` says so)."""
    known = {s.name for s in SOURCES}
    return tuple(n for n in section.sources if isinstance(n, str) and n not in known)


def unknown_line(names: tuple[str, ...]) -> str:
    """`main`'s warning for them (agent/secret_sources/registry.py `_ordered_enabled_sources`)."""
    return (f"secrets.sources names unknown source(s): {', '.join(names)} "
            f"(known: {', '.join(s.name for s in SOURCES)})")


def enabled(section: SecretsSection) -> list[Source]:
    """The enabled sources, `secrets.sources` order first, then registration order."""
    first = [n for n in section.sources if isinstance(n, str)]
    by_name = {s.name: s for s in SOURCES}
    order = dict.fromkeys([n for n in first if n in by_name] + list(by_name))
    return [by_name[n] for n in order if by_name[n].section(section).enabled]


def _profile(home: Path) -> str:
    return home.name if home.parent.name == "profiles" else ""


def overlay(home: Path, section: SecretsSection, environ: Mapping[str, str]) -> tuple[dict[str, str], Report]:
    """*environ* (the launch environment with `.env` over it) with the enabled sources applied, and what happened."""
    env = dict(environ)
    sources = enabled(section)
    if not sources:
        return env, Report()
    report = Report(unknown=unknown(section))
    preserve = preserved(section)
    profile = _profile(home) if section.profile_alias else ""
    ordered = [s for s in sources if s.shape == "mapped"] + [s for s in sources if s.shape == "bulk"]
    pulls = [(s, s.section(section), s.fetch(s.section(section), home, env)) for s in ordered]
    protected = {s.token_env(own): s.name for s, own, _ in pulls}
    direct = {name for _, _, f in pulls if f.error is None for name in f.secrets}
    claimed: dict[str, str] = {}

    def put(outcome: Outcome, source: Source, override: bool, name: str, value: str) -> bool:
        if not _NAME.match(name):
            return False
        if name in protected or launch_only(name):
            outcome.protected.append(name)
            return False
        if name in claimed:
            outcome.claimed.append(name)
            report.conflicts.append(f"{name}: kept value from {claimed[name]}; {source.name} also supplies it (first "
                                    "source wins — remove one binding or reorder secrets.sources)")
            return False
        if env.get(name) and not (override and name not in preserve):
            outcome.kept_existing.append(name)
            return False
        env[name] = value
        claimed[name] = source.name
        outcome.applied.append(name)
        report.provenance[name] = source.name
        return True

    for source, own, fetched in pulls:
        outcome = Outcome(source.name, source.label, fetched, hint=source.remediation(own, fetched.kind))
        report.sources.append(outcome)
        if fetched.error is not None:
            continue
        suffix = "_" + profile.replace("-", "_").upper()
        for name, value in fetched.secrets.items():
            if not put(outcome, source, own.override_existing, name, value) or not profile or not name.endswith(suffix):
                continue
            alias = name[: -len(suffix)]
            if (alias and _NAME.match(alias) and alias.endswith(_ALIAS_SUFFIXES) and alias not in direct
                    and alias not in claimed):
                put(outcome, source, own.override_existing, alias, value)
    report.earlier = APPLIED.of(home)
    if any(o.fetched.error is None and o.fetched.secrets for o in report.sources):
        APPLIED.remember(home, report.in_effect(env))
    return env, report


def any_enabled(section: SecretsSection) -> bool:
    """At least one source switched on (the cheap check before any work)."""
    return section.bitwarden.enabled or section.onepassword.enabled or section.command.enabled


class _Pulled:
    """The pull a CLI command's process made for each home, by what it was made from (`main` marks a home once its
    start-up pull ran, `_APPLIED_HOMES`): the start-up report and the command's own environment share one call to
    the vault, whatever the cache settings. Long-lived callers (the gateway's profiles, ACP) use `for_home`, which
    pulls again each time as before (behind the sources' own cache)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._made: dict[tuple[str, str, tuple[tuple[str, str], ...]], tuple[dict[str, str], Report]] = {}

    def pull(self, home: Path, section: SecretsSection, environ: Mapping[str, str]) -> tuple[dict[str, str], Report]:
        key = (str(home), repr(section), tuple(sorted(environ.items())))
        with self._lock:
            if (made := self._made.get(key)) is not None:
                return dict(made[0]), made[1]
        applied, report = overlay(home, section, environ)
        with self._lock:
            self._made.setdefault(key, (applied, report))
        return dict(applied), report


PULLED = _Pulled()


def _switched_on(home: Path, environ: Mapping[str, str]) -> SecretsSection | None:
    try:
        section = ConfigStore(home).load(lookup=environ.get).view(SecretsSection)  # a read: no good copy
    except (OSError, Unreadable):   # a broken config.yaml is reported by whoever loads it for real
        return None
    return section if any_enabled(section) else None


def for_home(home: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """*environ* (with the home's `.env` over it) with the home's enabled sources applied: for the places that
    build a profile's environment without its loaded config (the gateway's profiles, ACP). A config that does not
    parse, or no source enabled, leaves it as it is; problems go to the log."""
    if (section := _switched_on(home, environ)) is None:
        return dict(environ)
    applied, report = overlay(home, section, environ)
    for line in report.warnings():
        logger.info("secret source: %s", line)
    return applied


def for_command(home: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """`for_home` for a CLI command: the pull its start-up report made is reused, never made twice."""
    if (section := _switched_on(home, environ)) is None:
        return dict(environ)
    applied, report = PULLED.pull(home, section, environ)
    for line in report.warnings():
        logger.info("secret source: %s", line)
    return applied


def startup_report(home: Path, environ: Mapping[str, str]) -> list[str]:
    """The lines `main` prints on stderr before a command runs when a source is switched on: what each applied, each
    failure with its next step, warnings and conflicts. *environ* is the launch environment with the home's `.env`
    over it; the pull is kept for the command's own `for_home`."""
    if (section := _switched_on(home, environ)) is None:
        return []
    return PULLED.pull(home, section, environ)[1].startup_lines()


__all__ = ["CACHE", "PULLED", "SOURCES", "ErrorKind", "Fetched", "Outcome", "Report", "Source", "Whoami",
           "any_enabled", "enabled", "for_command", "for_home", "helper_version", "launch_only", "missing_op",
           "op_binary", "op_references", "overlay", "preserved", "resolve_op", "skip_reason", "startup_report",
           "whoami"]
# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["bitwarden", "redaction", "sealed"]
