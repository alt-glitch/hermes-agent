"""Bitwarden Secrets Manager through `bws`: the secret names and values one project holds, read fresh.

`bws` gets its access token and an allowlisted environment, never the provider credentials of the process that
runs it; `--` ends its options, so a project id can never read as a flag. The start-up source (`hermes.secrets`)
caches what this returns; the egress proxy's `credential_source: bitwarden` reads it fresh every start.
"""

import json
import logging
import re
import shutil
import subprocess
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, NewType

from pm import InstallError, Layout, ensure_tool, find_tool

logger = logging.getLogger(__name__)
_RETRIES = 2                 # a rate-limited pull is tried again this many times (`main`'s _BWS_RATE_LIMIT_RETRIES)
_RETRY_AFTER = re.compile(r"try again in (\d+)\s*s", re.IGNORECASE)
_RETRY_MAX_S = 5.0


class ErrorKind(StrEnum):
    """Why a source could not answer (`main`'s agent/secret_sources/base.py ErrorKind): picks the one-line hint."""

    NOT_CONFIGURED = "not_configured"    # enabled but missing token/project/map
    BINARY_MISSING = "binary_missing"    # helper CLI not found / not installed
    AUTH_FAILED = "auth_failed"          # bad credentials
    AUTH_EXPIRED = "auth_expired"        # credentials were valid, aren't now
    REF_INVALID = "ref_invalid"          # a secret reference failed validation
    NETWORK = "network"                  # transport-level failure
    EMPTY_VALUE = "empty_value"          # backend returned nothing for a ref
    TIMEOUT = "timeout"                  # fetch exceeded its wall-clock budget
    RATE_LIMITED = "rate_limited"        # server throttled the request (429)
    INTERNAL = "internal"                # anything else (bug, unexpected shape)


class SecretsError(RuntimeError):
    """A secret backend cannot answer; the message says what to do, *kind* why."""

    def __init__(self, message: str, kind: ErrorKind) -> None:
        super().__init__(message)
        self.kind = kind


# How `main` reads a failed `bws` run (agent/secret_sources/bitwarden.py): an HTTP status in its error chain first
# (a revoked or expired machine-account token is OAuth's `[400 Bad Request] {"error":"invalid_client"}`), then its
# text; the first rule that matches wins.
_HTTP_STATUS: Final = re.compile(r"(?:^|[:;]\s*)\[(\d{3})(?=[ \]])", re.MULTILINE)
_STATUS_RULES: Final = ((ErrorKind.AUTH_FAILED, lambda code: code in (400, 401, 403)),
                        (ErrorKind.RATE_LIMITED, lambda code: code == 429),
                        (ErrorKind.NETWORK, lambda code: 500 <= code <= 599))
_TEXT_RULES: Final = ((ErrorKind.BINARY_MISSING, ("binary not available", "failed to invoke")),
                      (ErrorKind.AUTH_FAILED, ("unauthorized", "invalid token", "access token", "invalid_client",
                                               "invalid_grant")),
                      (ErrorKind.RATE_LIMITED, ("too many requests", "slow down", "rate limit")),
                      (ErrorKind.TIMEOUT, ("timed out",)),
                      (ErrorKind.NETWORK, ("network", "connection", "resolve", "download", "dns")))


def _summary(raw: str) -> str:
    """A `bws` (color-eyre) error dump reduced to its numbered cause lines joined with `; `, `Location:` and the
    backtrace hint dropped; the raw text when it has no such lines (`main`'s `_summarize_bws_stderr`)."""
    text = raw.replace("\x1b", "").strip()
    causes: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("Location:", "Backtrace omitted", "Run with ")):
            break
        if stripped not in ("", "Error:") and (cause := re.sub(r"^\d+:\s*", "", stripped)):
            causes.append(cause)
    return "; ".join(causes) if causes else text


def _failed_run(output: str) -> ErrorKind:
    codes = {int(code) for code in _HTTP_STATUS.findall(output)}
    for kind, matches in _STATUS_RULES:
        if any(matches(code) for code in codes):
            return kind
    lowered = output.lower()
    return next((kind for kind, words in _TEXT_RULES if any(word in lowered for word in words)), ErrorKind.INTERNAL)


_UUID: Final = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_NAME: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENV_ALLOW: Final = ("PATH", "HOME", "TMPDIR", "TZ", "LANG", "LC_ALL", "LC_CTYPE", "SSL_CERT_DIR", "SSL_CERT_FILE",
                     "SYSTEMROOT", "USERPROFILE", "BWS_SERVER_URL")


ProjectId = NewType("ProjectId", str)


def project(raw: str) -> ProjectId:
    """A Bitwarden project id from config (it goes into `bws`'s argv, so anything but a UUID is refused here)."""
    candidate = raw.strip()
    if not candidate:
        raise SecretsError("Bitwarden project_id is empty", ErrorKind.NOT_CONFIGURED)
    if not _UUID.match(candidate):
        raise SecretsError(f"secrets.bitwarden.project_id {candidate!r} is not a project UUID "
                          "(xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx).  Run `hermes secrets bitwarden setup` to pick a "
                          "project.", ErrorKind.NOT_CONFIGURED)
    return ProjectId(candidate)


def find(home: Path, environ: Mapping[str, str]) -> Path | None:
    """The `bws` on PATH, else the one Hermes installed; None when neither is there (nothing is installed)."""
    if found := shutil.which("bws", path=environ.get("PATH")):
        return Path(found)
    tool = find_tool(Layout.resolve({**environ, "HERMES_HOME": str(home)}), "bws")
    return tool.executable if tool is not None else None


def install(home: Path, environ: Mapping[str, str], *, verify: bool = False) -> Path:
    """Hermes' pinned `bws`, installed when it is missing; *verify* checks (and repairs) one already there."""
    try:
        return ensure_tool(Layout.resolve({**environ, "HERMES_HOME": str(home)}), "bws", verify=verify).executable
    except InstallError as error:
        raise SecretsError(str(error), ErrorKind.BINARY_MISSING) from error


@dataclass(frozen=True, slots=True)
class Projects:
    """`bws project list`: the projects the token sees, or *problem* (what to print) and *output* (bws's own words)."""

    found: tuple[Mapping[str, object], ...] | None
    problem: str = ""
    output: str = ""
    dropped: str = ""   # the endpoint left out, and why (printed before the outcome)


def projects(binary: Path, token: str, environ: Mapping[str, str], server_url: str = "") -> Projects:
    """The projects *token* can read: how setup, status and token verify a token (`main`'s `_list_projects`)."""
    env, dropped = _child_environ(environ, token, server_url)
    try:
        done = subprocess.run([str(binary), "project", "list", "--output", "json"], env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return Projects(None, f"Couldn't list projects: {error}", dropped=dropped)
    if done.returncode != 0:
        output = (done.stderr or done.stdout).strip()[:300]
        return Projects(None, f"bws project list failed: {output}", output, dropped)
    try:
        payload = json.loads(done.stdout or "[]")
    except json.JSONDecodeError as error:
        return Projects(None, f"bws returned non-JSON: {error}", dropped=dropped)
    if not isinstance(payload, list):
        return Projects((), dropped=dropped)
    return Projects(tuple(p for p in payload if isinstance(p, dict) and p.get("id")), dropped=dropped)


_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


def endpoint(raw: str) -> str:
    """*raw* stripped when it is a place the access token may be sent, "" for bws's default (US Cloud).

    The token goes to whatever endpoint this names, so a bad value is a way to send it elsewhere, not a typo: https
    with a real host and no credentials in it; plain http only for this machine (`main`'s `validate_server_url`)."""
    candidate = raw.strip()
    if not candidate:
        return ""
    try:
        parts = urllib.parse.urlsplit(candidate)
        host = parts.hostname
    except ValueError as error:  # a malformed IPv6 literal, a bad port
        raise SecretsError(f"secrets.bitwarden.server_url {candidate!r} is not a valid URL: {error}",
                           ErrorKind.NOT_CONFIGURED) from error
    if parts.scheme not in ("https", "http"):
        raise SecretsError(f"secrets.bitwarden.server_url {candidate!r} must be an https:// URL",
                           ErrorKind.NOT_CONFIGURED)
    if not host:
        raise SecretsError(f"secrets.bitwarden.server_url {candidate!r} has no host", ErrorKind.NOT_CONFIGURED)
    if parts.username or parts.password:
        raise SecretsError("secrets.bitwarden.server_url must not embed credentials (user:pass@host)",
                           ErrorKind.NOT_CONFIGURED)
    if parts.scheme == "http" and host.lower() not in _LOOPBACK:
        raise SecretsError(f"secrets.bitwarden.server_url {candidate!r} uses plaintext http:// — the access token "
                           "would cross the network unencrypted.  Use https:// (http:// is accepted only for "
                           "localhost).", ErrorKind.NOT_CONFIGURED)
    return candidate


def _child_environ(environ: Mapping[str, str], token: str, configured: str) -> tuple[dict[str, str], str]:
    """The environment a `bws` child gets, and the warning when an endpoint was dropped: *configured* wins when set;
    otherwise an inherited `BWS_SERVER_URL` passes the same check, and a bad one falls back to bws's default
    (Bitwarden's own endpoint, so the fallback cannot send the token elsewhere) (`main`'s `apply_server_url_to_env`)."""
    env = {name: environ[name] for name in _ENV_ALLOW if name in environ} | {"BWS_ACCESS_TOKEN": token}
    given, origin = (configured, "the configured Bitwarden server_url") if configured else (
        env.get("BWS_SERVER_URL", "").strip(), "BWS_SERVER_URL from the environment")
    env.pop("BWS_SERVER_URL", None)
    if not given:
        return env, ""
    try:
        env["BWS_SERVER_URL"] = endpoint(given)
    except SecretsError as error:
        return env, f"Ignoring {origin}: {error}.  Falling back to the bws default (US Cloud)."
    return env, ""


def _binary(home: Path, environ: Mapping[str, str]) -> Path:
    if found := find(home, environ):
        return found
    try:
        return install(home, environ)
    except SecretsError as error:
        raise SecretsError("bws binary not available — auto-install failed and `bws` is not on PATH.  Install "
                          "manually from https://github.com/bitwarden/sdk-sm/releases or re-run "
                          f"`hermes secrets bitwarden setup`. ({error})", ErrorKind.BINARY_MISSING) from error


class _RateLimited(Exception):
    def __init__(self, message: str, summary: str) -> None:
        super().__init__(message)
        self.summary = summary


def _list(argv: list[str], env: Mapping[str, str]) -> str:
    """One `bws secret list`: its output, or `SecretsError` (`_RateLimited` when the server asked to wait)."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(env),
                              stdin=subprocess.DEVNULL, timeout=60, check=False)
    except subprocess.TimeoutExpired as error:
        raise SecretsError("bws timed out after 60s fetching secrets", ErrorKind.TIMEOUT) from error
    except OSError as error:
        raise SecretsError(f"could not run bws: {error}", ErrorKind.BINARY_MISSING) from error
    if done.returncode != 0:
        summary = _summary(done.stderr or done.stdout or "")
        message = f"bws exited {done.returncode}: {summary[:200]}"
        if (kind := _failed_run(summary)) is ErrorKind.RATE_LIMITED:
            raise _RateLimited(message, summary)
        raise SecretsError(message, kind)
    return (done.stdout or "").strip()


def fetch(home: Path, environ: Mapping[str, str], *, access_token: str, project: ProjectId,
          server_url: str = "") -> dict[str, str]:
    """name -> value for every secret of *project* whose name is a valid variable name."""
    return pull(home, environ, access_token=access_token, project=project, server_url=server_url).secrets


@dataclass(frozen=True, slots=True)
class Pulled:
    secrets: dict[str, str]
    warnings: tuple[str, ...] = ()   # a dropped endpoint, an empty answer, a secret whose name no variable can take
    dropped: str = ""                # the endpoint left out, and why (also among *warnings*)


def pull(home: Path, environ: Mapping[str, str], *, access_token: str, project: ProjectId,
         server_url: str = "") -> Pulled:
    """*project*'s secrets read fresh, and what `main` warns about while reading them (`_run_bws_list`)."""
    if not access_token:
        raise SecretsError("Bitwarden access token is empty", ErrorKind.NOT_CONFIGURED)
    env, dropped = _child_environ(environ, access_token, endpoint(server_url))  # a bad configured one fails loudly
    argv = [str(_binary(home, environ)), "secret", "list", "--output", "json", "--", project]
    for attempt in range(_RETRIES + 1):
        try:
            raw = _list(argv, env)
            break
        except _RateLimited as limited:   # the server's own wait, capped; the last one is the caller's to handle
            if attempt == _RETRIES:
                raise SecretsError(str(limited), ErrorKind.RATE_LIMITED) from None
            hint = _RETRY_AFTER.search(limited.summary)
            delay = min(float(hint.group(1)) + 0.5, _RETRY_MAX_S) if hint else 1.0
            logger.warning("bws rate-limited (attempt %d/%d), retrying in %.1fs", attempt + 1, _RETRIES + 1, delay)
            time.sleep(delay)
    else:
        raise AssertionError("the loop either breaks or raises")
    first = (dropped,) if dropped else ()
    if not raw:
        return Pulled({}, (*first, "bws returned no output (empty project?)"), dropped)
    try:
        payload = json.loads(raw)
    except ValueError as error:
        raise SecretsError(f"bws returned non-JSON output: {error}", ErrorKind.INTERNAL) from error
    if not isinstance(payload, list):
        raise SecretsError(f"bws returned unexpected shape: {type(payload).__name__}", ErrorKind.INTERNAL)
    secrets: dict[str, str] = {}
    warnings: list[str] = list(first)
    for item in payload:
        key, value = (item.get("key"), item.get("value")) if isinstance(item, dict) else (None, None)
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if _NAME.match(key):
            secrets[key] = value
        else:
            warnings.append(f"Skipping secret {key!r}: not a valid env-var name")
    return Pulled(secrets, tuple(warnings), dropped)
