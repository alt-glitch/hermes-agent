"""Support diagnostics: what `hermes debug share` and the desktop's diagnostic upload send, and where (`main`'s
`hermes_cli/debug.py`, `debug_summary.py`, `diagnostics_upload.py`).

- The public paste carries only the allowlisted summary (`public_summary`): versions, install kind, platform and
  toolset names (a name that is not this build's is only counted), the key shape of config.yaml (the schema's keys
  named, the rest counted, never a value), and counts of warnings and errors by level, logger, exception class and
  HTTP status taken from the logs' recent tails. No log line or message text takes this path (`main` #46006).
- `bundle` is the full report (the dump, each log's tail, each full log up to 512 KB) for `--local` (printed) and
  `--nous` (gzipped into `main`'s envelope and put to Nous storage). Secrets are redacted by the one redaction
  engine in force mode, e-mail addresses too, unless the user turns it off.
- Uploads go to paste.rs, else dpaste.com, over the standard library's HTTP client with the proxies the profile's
  environment names; a paste.rs paste is queued in `pastes/pending.json` and deleted six hours later by `sweep`
  (every `hermes debug`, and the gateway's hourly maintenance). A dpaste.com paste cannot be deleted.
"""

import builtins
import contextlib
import datetime
import functools
import gzip
import importlib.util
import json
import platform
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.census import install_method
from hermes.core import fs, units
from hermes.core.config import schema
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.home import Home
from hermes.core.log_tail import FILES, open_log, path_of
from hermes.core.redact import SECRET_HEADER_NAME_LIST, SENSITIVE_QUERY_PARAMS, Mode, Redactor, canonical_url_param_name
from hermes.gateway.config import platform_settings
from hermes.gateway.platforms import SPECS
from hermes.tools.toolsets import Table

PASTE_RS = "https://paste.rs/"
DPASTE = "https://dpaste.com/api/"
NOUS_BASE = "https://portal.nousresearch.com"
USER_AGENT = "hermes-agent/debug-share"
MAX_LOG_BYTES = units.byte_count(512_000)         # per log file (paste.rs caps a paste near 1 MB)
AUTO_DELETE_SECONDS = units.seconds(21600)     # six hours
GIVE_UP_SECONDS = units.seconds(86400)         # a paste that will not delete leaves the queue a day late
_SHORT, _LONG = units.seconds(30), units.seconds(120)   # a request; the bundle's PUT
REPORT_LOGS = ("agent", "errors", "gateway", "gui", "desktop", "update", "handoff")   # in report order
FULL_LOGS = ("agent", "gateway", "gui", "desktop", "update", "handoff")
NOUS_FORMAT = "hermes-debug-share/1"   # the Nous viewer keys off it
REDACTION_BANNER = ("[hermes debug share: log content redacted at upload time. "
                    "run with --no-redact to disable]\n")
PUBLIC_BANNER = ("[hermes debug share: PUBLIC SUMMARY. Allowlisted fields only (versions, config key "
                 "shape, error counts); no log lines or message text. Full redacted logs go only to "
                 "private storage: hermes debug share --nous]\n")
# What each upload form shows before anything leaves the machine, word for word as `main` prints it (the CLI,
# the terminal UI's `/debug` and the chat `/debug` all print these).
PRIVACY_NOTICE = """\
⚠️  This uploads a debug SUMMARY to a PUBLIC paste service (anyone with the
    link can read it). The summary is built from an allowlist and contains:
  • Hermes, Python and OS versions, and the install kind
  • Names of connected platforms and configured built-in toolsets
  • Which config.yaml keys are set (key names only, never values)
  • Counts of warnings/errors by logger, exception class and HTTP status

It contains NO log lines, message text, user names/IDs, paths or config
values. Full (secret-redacted) logs are never sent to the public paste: use
`hermes debug share --nous` to send them to private Nous storage instead.

Pastes auto-delete after 6 hours. If paste.rs is unreachable the upload
falls back to dpaste.com, which keeps it for the --expire window
(default: 1 day) and CANNOT be deleted with `hermes debug delete`.

Use --local to view everything on this machine without uploading.
"""
NOUS_NOTICE = """\
⚠️  --nous: This uploads your debug bundle to Nous-INTERNAL storage (AWS S3),
    NOT a public paste service. The following is included:
  • System info (OS, Python/Hermes version, provider, which API keys are
    configured — NOT the actual keys)
  • Full agent.log, gateway.log, and desktop.log (up to 512 KB each — likely
    contains conversation content, tool outputs, and file paths), plus
    update.log and desktop-update-handoff.log when present (update/hand-off
    output — the root cause of update failures)

  • The bundle is viewable only by Nous staff (and allowlisted Discord mods)
    via a Google-login-gated viewer.
  • It is NOT a public paste — there is no public URL to the contents.
  • It auto-deletes after 14 days.
"""
FULL_LOGS_HINT = ("If support needs the full logs, run `hermes debug share --nous` "
                  "(private Nous storage, not a public paste).")
# The chat form of the notice (`/debug` on a messaging platform: main's `_GATEWAY_PRIVACY_NOTICE`).
GATEWAY_NOTICE = (
    "⚠️ **Privacy notice:** This uploads an allowlisted debug summary (versions, platform and "
    "toolset names, config key names, error counts) to a public paste service. It contains no "
    "log lines or message text; full logs go only to private storage via "
    "`hermes debug share --nous` from the CLI.\n"
    "Pastes auto-delete after 6 hours (dpaste.com fallback pastes: kept for "
    "1 day, cannot be deleted).")
_CLIENT_SIDE = {"desktop": ("written by Hermes Desktop on the machine running the app, not by this backend. If the "
                            "desktop connects to a remote/docker/SSH backend, collect it on that client machine")}
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@"
                    r"(?![A-Za-z0-9.-]+\.(?:service|slice|scope|socket|mount|timer)(?![A-Za-z0-9._%+-]))"
                    r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9._%+-])")
_REDACTOR = Redactor()


def redact(value: object) -> str:
    """Support text leaving the machine, failing closed (`main`'s support scrub): force-mode redaction by the
    engine, then the support-only rules (credential-named URL parameters raw and percent-encoded, every value of
    an authentication header or a secret command-line flag, a bearer or basic value in free text), then e-mail
    addresses."""
    text = "" if value is None else str(value)
    if not text:
        return text
    text = str(_REDACTOR.redact(text, Mode(force=True, urls=True, egress=True)))
    for _ in range(4):   # a URL nested in another's parameter: until nothing changes (bounded)
        scrubbed = _ENCODED_PARAM.sub(_encoded_param, _RAW_PARAM.sub(_raw_param, text))
        if scrubbed == text:
            break
        text = scrubbed
    for rule, keep in _SUPPORT_RULES:
        text = rule.sub(lambda found, keep=keep: f"{found.group(keep)}{_quoted(found)}", text)
    return _EMAIL.sub("[REDACTED_EMAIL]", text)


def _compact(name: str) -> str:
    return "".join(ch for ch in canonical_url_param_name(name) if ch.isalnum())


_SUPPORT_PARAMS = frozenset(_compact(n) for n in SENSITIVE_QUERY_PARAMS) | {
    "authtoken", "privatekey", "secretkey", "sessiontoken", "ticket", "wsticket", "xamzsecuritytoken",
    "securitytoken"}
_RAW_PARAM = re.compile(r"(?P<sep>[?#&;])(?P<key>[A-Za-z0-9_.~+%\-]+)=(?P<value>[^?#&;\s\"'<>]*)")
_SEP = r"%(?:25)?(?:3f|23|26|3b)"   # an encoded ? # & ; (double-encoded too, inside a redirect value)
_ENCODED_PARAM = re.compile(rf"(?P<sep>{_SEP})(?P<key>(?:(?!%(?:25)?3d|{_SEP})[^\s\"'<>]){{1,160}}?)"
                            rf"(?P<eq>%(?:25)?3d|=)(?P<value>.*?)(?={_SEP}|[\s\"'<>]|$)", re.IGNORECASE)


def _raw_param(found: re.Match[str]) -> str:
    if _compact(found.group("key")) not in _SUPPORT_PARAMS:
        return found.group(0)
    return f"{found.group('sep')}{found.group('key')}=***"


def _encoded_param(found: re.Match[str]) -> str:
    if _compact(found.group("key")) not in _SUPPORT_PARAMS:
        return found.group(0)
    eq = found.group("eq")
    star = f"{eq[:-2]}2A" if eq != "=" else "*"   # %2A, or %252A when double-encoded
    return f"{found.group('sep')}{found.group('key')}{eq}{star * 3}"


def _quoted(found: re.Match[str]) -> str:
    quote = found.groupdict().get("quote") or ""
    return f"{quote}[REDACTED]{quote}"


_HEADERS = "|".join(re.escape(n) for n in ("authorization", "proxy-authorization", "cookie", "set-cookie",
                                           "x-hermes-session-token", *SECRET_HEADER_NAME_LIST))
_FLAGS = (r"--(?:api[-_]?key|access[-_]?token|refresh[-_]?token|id[-_]?token|auth[-_]?token|client[-_]?secret|"
          r"private[-_]?key|secret[-_]?key|password|passwd|credential|token|secret)")
# (rule, the group kept before the masked value): each masks the whole value, never a head/tail of it.
_SUPPORT_RULES = (
    (re.compile(rf"(?P<lead>['\"]?(?:{_HEADERS})['\"]?\s*[:=]\s*)(?P<quote>['\"])(?!\[REDACTED\])(?:.*?)(?P=quote)",
                re.IGNORECASE), "lead"),
    (re.compile(rf"(?P<lead>\b(?:{_HEADERS})\b\s*[:=]\s*)(?:(?:Bearer|Basic|Digest)\s+)?(?!\[REDACTED\])"
                r"[^\s,}\]'\"]+", re.IGNORECASE), "lead"),
    (re.compile(rf"(?P<lead>(?P<fq>['\"]){_FLAGS}(?P=fq)\s*,\s*)(?P<quote>['\"])(?:.*?)(?P=quote)", re.IGNORECASE),
     "lead"),
    (re.compile(rf"(?P<lead>{_FLAGS}(?:\s*=\s*|\s+))(?P<quote>['\"]?)(?!\[REDACTED\])[^\s,}}\]'\"]+(?P=quote)",
                re.IGNORECASE), "lead"),
    (re.compile(rf"(?P<lead>(?P<hq>['\"])--header(?P=hq)\s*,\s*(?P<nq>['\"])(?:{_HEADERS})(?P=nq)\s*,\s*)"
                r"(?P<quote>['\"])(?:.*?)(?P=quote)", re.IGNORECASE), "lead"),
    (re.compile(rf"(?P<lead>--header\s+(?:{_HEADERS})\s+)(?!\[REDACTED\])[^\s,}}\]]+", re.IGNORECASE), "lead"),
    (re.compile(r"(?P<lead>\b(?:Bearer|Basic)\s+)(?!(?:realm|scope|error|error_description|error_uri)=)"
                r"(?!\[REDACTED\])(?=[^\s]{8})[A-Za-z0-9._~+/=:\-]+", re.IGNORECASE), "lead"),
)


# -- HTTP --------------------------------------------------------------------------------------------------------


def opener(environ: Mapping[str, str]) -> urllib.request.OpenerDirector:
    """The standard library's client with the proxies *environ* names (a profile's `.env` included)."""
    proxies = {k.lower().removesuffix("_proxy"): v for k, v in environ.items()
               if k.lower() in ("http_proxy", "https_proxy") and v}
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies))


def _send(client: urllib.request.OpenerDirector, url: str, data: bytes | None, method: str,
          headers: Mapping[str, str], timeout: units.Seconds) -> tuple[int, bytes]:
    request = urllib.request.Request(url, data=data, method=method, headers={**headers, "User-Agent": USER_AGENT})
    with client.open(request, timeout=timeout) as response:
        return response.status, response.read()


# -- pastes ------------------------------------------------------------------------------------------------------


def paste_id(url: str) -> str | None:
    url = url.strip().rstrip("/")
    for prefix in ("https://paste.rs/", "http://paste.rs/"):
        if url.startswith(prefix):
            return url[len(prefix):]
    return None


def is_dpaste(url: str) -> bool:
    return url.strip().startswith(("https://dpaste.com/", "http://dpaste.com/"))


def delete_paste(client: urllib.request.OpenerDirector, url: str) -> bool:
    """DELETE a paste.rs paste (the one service with an unauthenticated delete); `ValueError` for any other URL."""
    found = paste_id(url)
    if not found:
        if is_dpaste(url):
            raise ValueError("Cannot delete: dpaste.com pastes cannot be deleted (anonymous uploads have no owner "
                             "token); they expire on their own.  Got: " + url)
        raise ValueError(f"Cannot delete: only paste.rs URLs are supported.  Got: {url}")
    status, _ = _send(client, f"{PASTE_RS}{found}", None, "DELETE", {}, _SHORT)
    return 200 <= status < 300


def _post(client: urllib.request.OpenerDirector, service: str, endpoint: str, body: bytes, kind: str) -> str:
    _, answer = _send(client, endpoint, body, "POST", {"Content-Type": kind}, _SHORT)
    url = answer.decode("utf-8").strip()
    if not url.startswith("http"):
        raise ValueError(f"Unexpected response from {service}: {redact(url)[:200]}")
    return url


def upload(client: urllib.request.OpenerDirector, content: str, expiry_days: int = 1) -> str:
    """Paste *content* to paste.rs, else dpaste.com (kept *expiry_days*); `RuntimeError` naming both failures."""
    boundary = "----HermesDebugBoundary9f3c"
    fields = (("content", content), ("syntax", "text"), ("expiry_days", str(expiry_days)))
    form = ("".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n' for n, v in fields)
            + f"--{boundary}--\r\n").encode("utf-8")
    attempts: tuple[tuple[str, Callable[[], str]], ...] = (
        ("paste.rs", lambda: _post(client, "paste.rs", PASTE_RS, content.encode("utf-8"), "text/plain; charset=utf-8")),
        ("dpaste.com", lambda: _post(client, "dpaste.com", DPASTE, form, f"multipart/form-data; boundary={boundary}")))
    errors = []
    for service, attempt in attempts:
        try:
            return attempt()
        except (OSError, ValueError) as error:   # urllib's errors are OSErrors
            errors.append(f"{service}: {error}")
    raise RuntimeError("Failed to upload to any paste service:\n  " + "\n  ".join(errors))


class Pending:
    """`pastes/pending.json`: the paste.rs pastes to delete, `{url, expire_at}` each, under its lock."""

    def __init__(self, home: Home) -> None:
        self.path = home.path / "pastes" / "pending.json"

    def read(self) -> list[dict[str, object]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []
        return [e for e in data if isinstance(e, dict) and {"url", "expire_at"} <= e.keys()] \
            if isinstance(data, list) else []

    def write(self, entries: list[dict[str, object]]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fs.write_secret(self.path, json.dumps(entries, indent=2, ensure_ascii=False))
        except OSError:
            pass   # the worst case is a paste the user deletes with `hermes debug delete`

    def schedule(self, urls: Sequence[str], delay: units.Seconds = AUTO_DELETE_SECONDS) -> None:
        """Queue the paste.rs *urls* for deletion *delay* seconds from now (a URL keeps its later time)."""
        wanted = [u for u in urls if paste_id(u)]
        if not wanted:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with fs.FileLock.beside(self.path, timeout=10.0):
                by_url = {str(e["url"]): _number(e["expire_at"]) for e in self.read()}
                expire_at = time.time() + delay
                for url in wanted:
                    by_url[url] = max(expire_at, by_url.get(url, 0.0))
                self.write([{"url": u, "expire_at": t} for u, t in by_url.items()])
        except (OSError, TimeoutError, ValueError):
            pass   # the pastes are up: a queue problem must not lose the share's result

    def sweep(self, client: urllib.request.OpenerDirector, now: units.EpochSeconds | None = None) -> tuple[int, int]:
        """Delete the queued pastes whose time has come: (reaped, still queued). A delete that fails stays queued
        until a day past its time. The deletes run outside the lock and only what this sweep reaped is dropped,
        so a share that queued meanwhile keeps its rows (`main` 9a7feb56b3)."""
        entries = self.read()
        if not entries:
            return 0, 0
        current = units.epoch_seconds(time.time()) if now is None else now
        reaped: set[str] = set()
        for entry in entries:
            try:
                expire_at = _number(entry.get("expire_at", 0))
            except (TypeError, ValueError):
                continue
            if expire_at > current:
                continue
            try:
                gone = delete_paste(client, str(entry.get("url", "")))
            except (OSError, ValueError):
                gone = False
            if gone or expire_at + GIVE_UP_SECONDS <= current:
                reaped.add(str(entry.get("url", "")))
        with fs.FileLock.beside(self.path, timeout=10.0):
            latest = self.read()
            remaining = [e for e in latest if _keeps(e, reaped, current)]
            if len(remaining) != len(latest):
                self.write(remaining)
        return len(reaped), len(remaining)


def _number(value: object) -> float:
    """A queue row's `expire_at` as `main` reads it (`float()`); `ValueError`/`TypeError` otherwise."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        raise TypeError(value)
    return float(value)


def _keeps(entry: Mapping[str, object], reaped: set[str], current: units.EpochSeconds) -> bool:
    try:
        expire_at = _number(entry.get("expire_at", 0))
    except (TypeError, ValueError):
        return False
    return not (entry.get("url", "") in reaped and expire_at <= current)


def sweep(home: Home, environ: Mapping[str, str]) -> None:
    """The opportunistic sweep: offline, or with the queue locked, nothing happens."""
    with contextlib.suppress(OSError, TimeoutError):
        Pending(home).sweep(opener(environ))


def edge_block(error: BaseException) -> str:
    """A 403/429 a CDN firewall sent instead of the server, named as such (`main` #128295); "" otherwise."""
    if not isinstance(error, urllib.error.HTTPError) or error.code not in (403, 429):
        return ""
    headers = error.headers or {}
    cdn = "Vercel" if headers.get("x-vercel-mitigated") else "Cloudflare" if headers.get("cf-mitigated") else ""
    if not cdn:
        return ""
    host = urllib.parse.urlsplit(error.filename or "").hostname or ""
    return (f"{host or 'the server'}'s CDN firewall ({cdn}) refused this network. Your install is fine; "
            "retry from another network")


# -- the logs ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Snapshot:
    """One log read once: its recent tail and its full text (None when absent or empty)."""

    path: Path | None
    tail: str
    full: str | None


def tail_budget(name: str, lines: int) -> int:
    return lines if name == "agent" else min(lines, 100)


def _found(home: Home, name: str) -> Path | None:
    primary = path_of(name, home)
    for candidate in (primary, primary.with_name(f"{primary.name}.1")):
        if candidate.exists() and candidate.stat().st_size > 0:
            return candidate
    return None


def _missing(home: Home, name: str) -> str:
    reason = _CLIENT_SIDE.get(name)
    if reason is None:
        return "(file not found)"
    return f"(not on this host: {reason} — expected at {path_of(name, home)})"


def _tail_bytes(path: Path, size: units.ByteCount, cap: units.ByteCount, lines: int) -> tuple[bytes, int, bool]:
    """A bounded tail, its offset, and whether it starts on a line boundary."""
    with open_log(path) as handle:   # the selected file itself, never through a link (log_tail.open_log)
        if size <= cap:
            return handle.read(), 0, True
        chunk, pos, chunks, total, newlines = 8192, size, [], 0, 0
        while pos > 0 and total < cap * 2 and (total < cap or newlines <= lines + 1):
            step = min(chunk, pos)
            pos -= step
            handle.seek(pos)
            piece = handle.read(step)
            chunks.insert(0, piece)
            total += len(piece)
            newlines += piece.count(b"\n")
            chunk = min(chunk * 2, 65536)
        boundary = True
        if pos > 0:
            handle.seek(pos - 1)
            boundary = handle.read(1) == b"\n"
        return b"".join(chunks), pos, boundary


def _last_bytes(text: str, cap: units.ByteCount) -> tuple[str, bool]:
    """At most the last *cap*, never a partial first line."""
    raw = text.encode("utf-8")
    if len(raw) <= cap:
        return text, False
    cut = len(raw) - cap
    kept = raw[cut:]
    if raw[cut - 1:cut] != b"\n":
        kept = kept.split(b"\n", 1)[1] if b"\n" in kept else b""
    return kept.decode("utf-8", errors="replace"), True


def snapshot(home: Home, name: str, lines: int, *, scrub: bool = True,
             cap: units.ByteCount = MAX_LOG_BYTES) -> Snapshot:
    """Read *name*'s log once (the file, else its `.1` rotation) and derive the tail and the full view from that
    one read, redacted before any cut so a secret's key is never cut off its value."""
    path = _found(home, name)
    if path is None:
        return Snapshot(None, "(file empty)" if path_of(name, home).exists() else _missing(home, name), None)
    try:
        size = units.byte_count(path.stat().st_size)
        if size == 0:
            return Snapshot(path, "(file empty)", None)
        raw, offset, boundary = _tail_bytes(path, size, cap, lines)
        text = raw.decode("utf-8", errors="replace")
        if scrub:
            text = redact(text)
        if offset and not boundary:
            text = text.split("\n", 1)[1] if "\n" in text else ""
        recent = "".join(text.splitlines(keepends=True)[-lines:]).rstrip("\n")
        full, capped = _last_bytes(text, cap)
        if capped or size > cap:
            full = f"[... truncated — showing last ~{cap // 1024}KB ...]\n{full}"
        return Snapshot(path, recent, full)
    except OSError as error:
        return Snapshot(path, f"(error reading: {redact(error)})", None)


def report(home: Home, dump: str, snapshots: Mapping[str, Snapshot], lines: int) -> str:
    """The dump, then each log's recent tail."""
    parts = [dump, "\n"]
    for name in REPORT_LOGS:
        snap = snapshots.get(name)
        if snap is not None:
            parts.append(f"\n--- {FILES[name]} (last {tail_budget(name, lines)} lines) ---\n{snap.tail}\n")
    return "".join(parts)


def bundle(home: Home, dump: str, lines: int, *, scrub: bool = True) -> dict[str, str]:
    """The report and each full log, by label; the dump heads every full log so each file stands alone."""
    snapshots = {name: snapshot(home, name, tail_budget(name, lines), scrub=scrub) for name in REPORT_LOGS}
    banner = REDACTION_BANNER if scrub else ""
    files = {"report": banner + report(home, dump, snapshots, lines)}
    for name in FULL_LOGS:
        if full := snapshots[name].full:
            files[FILES[name]] = banner + dump + f"\n\n--- full {FILES[name]} ---\n" + full
    return files


def nous_envelope(files: Mapping[str, str], *, scrubbed: bool) -> bytes:
    """`main`'s gzipped envelope for Nous storage (the viewer parses this shape)."""
    return gzip.compress(json.dumps({"format": NOUS_FORMAT, "redacted": bool(scrubbed),
                                     "created": datetime.datetime.now(datetime.UTC).isoformat(),
                                     "files": dict(files)}).encode("utf-8"))


def share_to_nous(client: urllib.request.OpenerDirector, data: bytes, environ: Mapping[str, str]) -> dict[str, object]:
    """Ask Nous for a presigned PUT URL signed for exactly these bytes, then PUT them (no confirm step)."""
    base = environ.get("HERMES_DIAGNOSTICS_BASE_URL") or NOUS_BASE
    status, body = _send(client, f"{base}/api/diagnostics/upload-url",
                         json.dumps({"contentType": "application/gzip", "sizeBytes": len(data)}).encode("utf-8"),
                         "POST", {"Content-Type": "application/json", "Accept": "application/json"}, _SHORT)
    if not 200 <= status < 300:
        raise RuntimeError(f"diagnostics upload-url request failed: HTTP {status}")
    text = body.decode("utf-8")
    try:
        info = json.loads(text)
    except ValueError as error:
        raise RuntimeError(f"diagnostics upload-url returned non-JSON response: {redact(text)[:200]}") from error
    if not isinstance(info, dict) or not info.get("uploadUrl"):
        raise RuntimeError(f"diagnostics upload-url response missing 'uploadUrl': {redact(text)[:200]}")
    status, _ = _send(client, str(info["uploadUrl"]), data, "PUT", {"Content-Type": "application/gzip"}, _LONG)
    if not 200 <= status < 300:
        raise RuntimeError(f"diagnostics bundle PUT failed: HTTP {status}")
    return info


# -- the public summary ------------------------------------------------------------------------------------------

_LOG_LINE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T][\d:,.]+\s+(?P<level>WARNING|ERROR|CRITICAL)"
                       r"(?: \[[^\]]*\])?\s+(?P<logger>[A-Za-z_][\w.]{0,80}):")
_EXCEPTION = re.compile(r"\b((?:[a-z_][a-z0-9_]*\.){0,4}[A-Z][A-Za-z0-9]{0,60}(?:Error|Exception|Timeout))\b")
_STATUS = re.compile(r"\b(?:HTTP|status(?:_code)?|error code)[\s:=]+([1-5]\d\d)\b", re.IGNORECASE)
_TRACEBACK_TAIL = re.compile(r"^(?:[a-z_][a-z0-9_]*\.){0,4}[A-Z]\w*(?:Error|Exception|Timeout)\b")
_TOP = 20
_SHAPE_DEPTH = 2
# Logger names are module paths, but some carry runtime names (an MCP server, a plugin): only loggers rooted in a
# known package are named, and below the root only segments that exist as modules on disk.
_ROOTS = frozenset({"hermes", "hermes_plugin", "pm", "asyncio", "httpx", "httpcore", "openai", "anthropic",
                    "urllib3", "websockets", "aiohttp", "uvicorn", "mcp"})


@dataclass(frozen=True, slots=True)
class Host:
    """The facts about this install the summary names."""

    version: str
    install_kind: str
    platforms: tuple[str, ...]   # the connected platforms this build ships an adapter for
    custom_platforms: int        # connected ones it does not (counted, never named)


def host_facts(home: Home, environ: Mapping[str, str], version: str, tree: Mapping[str, object],
               user: Mapping[str, object]) -> Host:
    """*version* and the install kind, and the platforms the gateway would start for this profile by its own
    reading of the settings (`platform_settings`): those this build ships are named."""
    names = sorted(spec.name for spec in SPECS if platform_settings(
        tree, user, environ, spec.name, spec.env, spec.env_prefix, requires=spec.requires) is not None)
    return Host(version, install_method(home, environ), tuple(names), 0)


def profile_summary(home: Home, version: str, environ: Mapping[str, str], lines: int = 200) -> str:
    """The public summary of *home*: its config.yaml as written, the environment its `.env` gives a turn."""
    store = ConfigStore(home.path)
    secrets = {**environ, **store.env().resolve(environ)}
    try:
        config = store.load(lookup=secrets.get)
        raw = dict(store.user())
    except (OSError, Unreadable):
        raw, config = {}, None
    host = host_facts(home, secrets, version, config.data if config else {}, raw)
    return public_summary(home, host, raw, frozenset(Table.load().toolsets), lines)


def share(home: Home, version: str, environ: Mapping[str, str], *, lines: int = 200, expiry_days: int = 1,
          client: urllib.request.OpenerDirector | None = None) -> str:
    """Upload *home*'s public summary and queue its deletion: its URL. `RuntimeError` when no service took it."""
    client = client or opener(environ)
    with contextlib.suppress(OSError, TimeoutError):
        Pending(home).sweep(client)
    url = upload(client, profile_summary(home, version, environ, lines), expiry_days)
    Pending(home).schedule([url])
    return url


def public_summary(home: Home, host: Host, written: Mapping[str, object], toolsets: frozenset[str],
                   lines: int = 200) -> str:
    """The text for the PUBLIC paste: allowlisted fields only, never a log line or a value."""
    platforms = ", ".join([*host.platforms, *([f"+{host.custom_platforms} custom"] if host.custom_platforms
                                              else [])]) or "none"
    return PUBLIC_BANNER + "\n".join([
        "--- hermes debug summary ---",
        f"hermes:        {host.version}",
        f"python:        {sys.version.split()[0]}",
        f"os:            {platform.system()} {platform.release()} {platform.machine()}",
        f"install_kind:  {host.install_kind}",
        f"platforms:     {platforms}",
        f"toolsets:      {_toolsets(written, toolsets)}",
        "", "config.yaml keys (no values):",
        *(config_shape(written, schema.defaults()) or ["  (empty or missing)"]),
        *_log_section(home, lines),
        "--- end summary ---",
    ]) + "\n"


def _toolsets(written: Mapping[str, object], known: frozenset[str]) -> str:
    configured = written.get("toolsets")
    if not isinstance(configured, list):
        return "(default)"
    named = sorted({n for n in configured if isinstance(n, str) and n in known})
    custom = len(configured) - sum(1 for n in configured if isinstance(n, str) and n in known)
    return ", ".join(named + ([f"+{custom} custom"] if custom else [])) or "none"


def config_shape(raw: Mapping[str, object], defaults: Mapping[str, object], depth: int = 0) -> list[str]:
    """The key names config.yaml holds, never values: the schema's keys are named, the rest only counted."""
    lines: list[str] = []
    indent = "  " * (depth + 1)
    unknown = sum(1 for k in raw if not isinstance(k, str))
    for key in sorted(k for k in raw if isinstance(k, str)):
        if key not in defaults:
            unknown += 1
            continue
        value, default = raw[key], defaults[key]
        if isinstance(value, Mapping) and isinstance(default, Mapping) and default and depth < _SHAPE_DEPTH:
            lines += [f"{indent}{key}:", *config_shape(value, default, depth + 1)]
        elif isinstance(value, Mapping):
            lines.append(f"{indent}{key}: {{{len(value)} entries}}")
        elif isinstance(value, list):
            lines.append(f"{indent}{key}: [{len(value)} items]")
        else:
            lines.append(f"{indent}{key}")
    if unknown:
        lines.append(f"{indent}(+{unknown} other keys)")
    return lines


@functools.lru_cache(maxsize=512)
def _resolve_module(name: str) -> tuple[str, Path | None] | None:
    """(the longest real module prefix of *name*, its source file when the whole name resolved), found on disk
    only: a name taken from a log is never imported."""
    segments = name.split(".")
    if segments[0] not in _ROOTS:
        return None
    try:
        spec = importlib.util.find_spec(segments[0])
    except (ImportError, ValueError):
        spec = None
    dirs = [Path(d) for d in (getattr(spec, "submodule_search_locations", None) or [])]
    origin = getattr(spec, "origin", None)
    source = Path(origin) if origin and origin.endswith(".py") else None
    # A symlink below the package can point at any file on the host: its source must not vouch.
    roots = tuple(d.resolve() for d in dirs) or ((source.resolve().parent,) if source else ())
    kept = [segments[0]]
    for segment in segments[1:]:
        hit = next((d / segment for d in dirs if (d / segment).is_dir() or (d / f"{segment}.py").is_file()),
                   None) if segment else None
        if not hit:
            return ".".join(kept) + ".*", None
        kept.append(segment)
        dirs = [hit] if hit.is_dir() else []
        source = hit / "__init__.py" if hit.is_dir() else hit.with_name(f"{segment}.py")
    return ".".join(kept), source if source and _inside(source, roots) else None


def _inside(path: Path, roots: tuple[Path, ...]) -> bool:
    real = path.resolve()
    return any(real.is_relative_to(root) for root in roots)


def _source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


@functools.lru_cache(maxsize=512)
def _names_in(source: Path) -> frozenset[str]:
    """Identifiers in a module's source (a class it defines or re-exports appears there), with one level of
    sibling `from .x import *` re-exports."""
    text = _source(source)
    names = set(re.findall(r"[A-Za-z_]\w*", text))
    package = (source.resolve().parent,)
    for star in re.findall(r"^from \.(\w+) import \*", text, re.MULTILINE):
        sibling = source.with_name(f"{star}.py")
        if _inside(sibling, package):
            names.update(re.findall(r"[A-Za-z_]\w*", _source(sibling)))
    return frozenset(names)


def _logger_label(name: str) -> str:
    resolved = _resolve_module(name)
    return resolved[0] if resolved else "(other)"


def _exception_label(token: str) -> str:
    """A dotted class keeps its prefix only when the prefix is a verified module whose source names the class;
    otherwise only a builtin exception's name is shown (a bare class name can come from message text)."""
    prefix, _, cls = token.rpartition(".")
    resolved = _resolve_module(prefix) if prefix else None
    if resolved and resolved[1] is not None and cls in _names_in(resolved[1]):
        return token
    builtin = getattr(builtins, cls, None)
    return cls if isinstance(builtin, type) and issubclass(builtin, BaseException) else "(other)"


def _counts(text: str) -> tuple[Counter[tuple[str, str]], Counter[str], Counter[str], int]:
    """WARNING+ lines and traceback tails only: INFO lines (where adapters log message text) give nothing."""
    by_logger: Counter[tuple[str, str]] = Counter()
    exceptions: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    lines = text.splitlines()
    for line in lines:
        found = _LOG_LINE.match(line)
        if found:
            by_logger[(found.group("level"), _logger_label(found.group("logger")))] += 1
        elif not _TRACEBACK_TAIL.match(line):
            continue
        exceptions.update({_exception_label(t) for t in _EXCEPTION.findall(line)})
        statuses.update(set(_STATUS.findall(line)))
    return by_logger, exceptions, statuses, len(lines)


def _log_section(home: Home, lines: int) -> list[str]:
    out = ["", "logs (counts from the recent tail; no line text):"]
    by_logger: Counter[tuple[str, str]] = Counter()
    exceptions: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    for name in REPORT_LOGS:
        snap = snapshot(home, name, lines)
        if snap.full is None:
            out.append(f"  {FILES[name]:<28} absent or empty")
            continue
        loggers, excs, codes, scanned = _counts(snap.tail)
        levels: Counter[str] = Counter()
        for (level, _logger), n in loggers.items():
            levels[level] += n
        summary = ", ".join(f"{lvl} {levels[lvl]}" for lvl in ("WARNING", "ERROR", "CRITICAL")
                            if levels[lvl]) or "no warnings/errors"
        out.append(f"  {FILES[name]:<28} {scanned} lines scanned; {summary}")
        by_logger.update(loggers)
        exceptions.update(excs)
        statuses.update(codes)
    out += ["", "warnings/errors by logger:"]
    out += [f"  {level:<8} {logger:<48} x{n}" for (level, logger), n in by_logger.most_common(_TOP)] or ["  none"]
    out += ["", "exception classes (lines mentioning):"]
    out += [f"  {name:<56} x{n}" for name, n in exceptions.most_common(_TOP)] or ["  none"]
    out += ["", "http status codes (lines mentioning):"]
    out += [f"  {code}  x{n}" for code, n in sorted(statuses.items())] or ["  none"]
    return out
