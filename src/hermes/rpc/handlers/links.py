"""Profile-owned previews for transcript references. Only fixed provider APIs are queried."""

import hashlib
import json
import math
import shutil
import subprocess
import time
from collections import OrderedDict
from concurrent.futures import Future
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

import httpx

from hermes.core import tls
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, link_content
from hermes.rpc.links import LinkPreview, LinkRef
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services

_LINEAR = """query IssuePreview($id: String!) {
  organization { urlKey }
  issue(id: $id) {
    identifier title description updatedAt priorityLabel state { name color type }
    assignee { name displayName } team { name } project { name } labels(first: 3) { nodes { name color } }
  }
}"""
_MAX_BYTES = 2 * 1024 * 1024
_GITHUB_ENV = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
               "GH_CONFIG_DIR", "GH_HOST", "GH_DEBUG"}
_LINEAR_ENV = {"LINEAR_API_KEY", "TOOL_GATEWAY_USER_TOKEN", "TOOL_GATEWAY_DOMAIN",
               "TOOL_GATEWAY_SCHEME", "CONNECTOR_GATEWAY_URL"}


def register(handlers: Handlers[Services]) -> None:
    # A server and its handler table belong to exactly one profile and home.
    handlers.add(m.LINKS_PREVIEW)(_Previews().preview)


def _number(value: str | None) -> float | None:
    try:
        number = float(value or "")
        return number if math.isfinite(number) else None
    except ValueError:
        return None


def _pause(headers: httpx.Headers, prefix: str) -> float:
    delay = _number(headers.get("Retry-After"))
    if delay is None and (date := headers.get("Retry-After")):
        try:
            delay = parsedate_to_datetime(date).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            delay = None
    if delay is None and (reset := _number(headers.get(prefix + "reset"))):
        # Linear reports milliseconds, GitHub seconds.
        delay = (reset / 1000 if reset > 1e12 else reset) - time.time()
    return max(60, min(delay or 60, 3600))


@dataclass
class _Budget:
    burst: int
    seconds_per_token: int
    touched: float = 0
    remaining: float = 0
    paused: float = 0

    def take(self) -> None:
        now = time.monotonic()
        credit = (now - self.touched) / self.seconds_per_token if self.touched else self.burst
        self.remaining = min(self.burst, self.remaining + credit)
        self.touched = now
        if now < self.paused or self.remaining < 1:
            raise Fail("busy", "Link previews are temporarily rate limited.")
        self.remaining -= 1

    def observe(self, response: httpx.Response, provider: str) -> None:
        headers = response.headers
        prefix = "x-ratelimit-" if provider == "github" else "x-ratelimit-requests-"
        left = _number(headers.get(prefix + "remaining"))
        cap = _number(headers.get(prefix + "limit"))
        limited = (response.status_code == 429 or
                   (response.status_code == 403 and ("retry-after" in headers or left == 0)))
        if limited or (left is not None and cap and left < cap * 0.10):
            self.paused = max(self.paused, time.monotonic() + _pause(headers, prefix))
        if limited:
            raise Fail("busy", "Link previews are temporarily rate limited.")


def _gh(home: Path, env: dict[str, str], *args: str) -> bytes:
    program = shutil.which("gh", path=env.get("PATH", ""))
    if not program or not Path(program).is_absolute():
        return b""
    try:
        result = subprocess.run([program, *args, "--hostname", "github.com"], timeout=10, cwd=home,
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return b""
    return result.stdout if result.returncode == 0 and len(result.stdout) <= _MAX_BYTES else b""


def _cache_scope(home: Home, ref: LinkRef, token: str, env: dict[str, str]) -> bytes:
    if ref.provider == "github":
        return hashlib.sha256((token or env.get("GH_CONFIG_DIR", "")).encode()).digest()
    # Drop cached connector data on logout, scope change or disabling connectors.
    identity = [token, env.get("TOOL_GATEWAY_USER_TOKEN", "")]
    for name in ("auth.json", "config.yaml", ".env"):
        try:
            identity.append(str((home.path / name).stat().st_mtime_ns))
        except FileNotFoundError:
            identity.append("")
    return hashlib.sha256(json.dumps(identity).encode()).digest()


class _Previews:
    def __init__(self) -> None:
        self._lock = Lock()
        self._gh_lock = Lock()
        self._token: tuple[str, float, str] | None = None
        self._budgets = {"github": _Budget(30, 6), "public": _Budget(10, 120), "linear": _Budget(30, 6),
                         "connector": _Budget(30, 6)}
        self._saved: OrderedDict[tuple[LinkRef, bytes], tuple[float, LinkPreview | Fail]] = OrderedDict()
        self._pending: dict[tuple[LinkRef, bytes], Future[LinkPreview | Fail]] = {}

    def _credentials(self, home: Home, ref: LinkRef) -> tuple[str, dict[str, str]]:
        base = config_files.environ()
        # Named profiles get credentials from their own .env, never the
        # launch profile. gh itself must not inherit a GitHub secret or host.
        env = {key: value for key, value in base.items()
               if key.upper() not in _GITHUB_ENV and key.upper() not in _LINEAR_ENV}
        scoped = config_files.store(home).env().resolve(env)
        values = {**base, **scoped} if home.profile.is_default else scoped
        if ref.provider == "linear":
            env.update({k: v for k, v in values.items() if k.upper() in _LINEAR_ENV})
            return values.get("LINEAR_API_KEY", "").strip(), env
        token = values.get("GH_TOKEN", "").strip() or values.get("GITHUB_TOKEN", "").strip()
        if token:
            return token, env
        directory = values.get("GH_CONFIG_DIR", "").strip()
        if directory:
            env["GH_CONFIG_DIR"] = directory
        env["GH_PROMPT_DISABLED"] = "1"
        with self._gh_lock:
            if self._token and self._token[0] == directory and self._token[1] > time.monotonic():
                return self._token[2], env
            token = _gh(home.path, env, "auth", "token").decode("utf-8").partition("\n")[0].strip()
            self._token = (directory, time.monotonic() + 300, token)
            return token, env

    def _request(self, ref: LinkRef, token: str, env: dict[str, str]) -> LinkPreview:
        budget = self._budgets[ref.provider if token else "public"]
        with self._lock:
            budget.take()
        headers = {"User-Agent": "hermes-agent-link-preview"}
        body = None
        if ref.provider == "github":
            url = f"https://api.github.com/repos/{ref.scope}/pulls/{ref.identifier}"
            if token:
                headers["Authorization"] = "Bearer " + token
        else:
            url = "https://api.linear.app/graphql"
            headers["Authorization"] = token
            body = {"query": _LINEAR, "variables": {"id": ref.identifier}}
        with (httpx.Client(timeout=8, follow_redirects=False, verify=tls.context(env)) as client,
              client.stream("GET" if body is None else "POST", url, headers=headers, json=body) as response):
            with self._lock:
                budget.observe(response, ref.provider)
            if response.status_code in (401, 403, 404):
                raise Fail("not_found", "Link unavailable.", status=response.status_code)
            if not response.is_success:
                raise Fail("busy", "The preview provider is unavailable.")
            raw = bytearray()
            for chunk in response.iter_bytes(64 * 1024):
                raw.extend(chunk)
                if len(raw) > _MAX_BYTES:
                    raise Fail("busy", "The preview provider returned too much data.")
            data = json.loads(raw)
            if token and token in json.dumps(data, ensure_ascii=False):
                raise Fail("busy", "The preview provider echoed a credential.")
            if ref.provider == "github":
                return link_content.github(data)
            try:
                return link_content.linear(ref, data)
            except Fail as error:
                if error.data.get("limited"):
                    with self._lock:
                        budget.paused = time.monotonic() + _pause(response.headers, "x-ratelimit-requests-")
                raise

    def _hosted(self, home: Home, ref: LinkRef, env: dict[str, str]) -> LinkPreview | None:
        # Load the tool stack only once the RPC dispatcher has initialized it.
        from hermes.rpc.handlers import linear_connector

        budget = self._budgets["connector"]
        with self._lock:
            budget.take()
        try:
            return linear_connector.fetch(home, env, ref, _LINEAR)
        except Fail as error:
            if error.data.get("limited"):
                delay = max(60, min(3600, float(str(error.data.get("retry_after", 60)))))
                with self._lock:
                    budget.paused = time.monotonic() + delay
            raise

    def _fetch(self, home: Home, ref: LinkRef, token: str, env: dict[str, str]) -> LinkPreview:
        if ref.provider == "linear" and not token:
            if hosted := self._hosted(home, ref, env):
                return hosted
            raise Fail("unsupported", "Linear is not connected.")
        try:
            return self._request(ref, token, env)
        except Fail as error:
            if error.kind != "not_found":
                raise
            if ref.provider == "linear":
                rejected = error.data.get("credentials") or error.data.get("status") in (401, 403)
                if rejected and (hosted := self._hosted(home, ref, env)):
                    return hosted
                raise
            if token:
                if error.data.get("status") == 404:
                    raise
                with self._gh_lock:
                    self._token = None
                return self._request(ref, "", env)
            # Some keyrings can authorize gh api but cannot print a token.
            raw = _gh(home.path, env, "api", f"repos/{ref.scope}/pulls/{ref.identifier}")
            if not raw:
                raise
            return link_content.github(json.loads(raw))

    def preview(self, call: Call[Services], params: LinkRef) -> LinkPreview:
        try:
            ref = params.canonical()
        except ValueError as exc:
            raise Fail("invalid_params", str(exc)) from exc
        home = call.services.home
        try:
            token, env = self._credentials(home, ref)
            key = (ref, _cache_scope(home, ref, token, env))
            with self._lock:
                expires, stale = self._saved.get(key, (0, None))
                if expires > time.monotonic() and stale is not None:
                    if isinstance(stale, Fail):
                        raise Fail(stale.kind, stale.message)
                    return stale
                leader = key not in self._pending
                future = self._pending.setdefault(key, Future())
            if not leader:
                answer = future.result(timeout=35)
                if isinstance(answer, Fail):
                    raise Fail(answer.kind, answer.message)
                return answer
            result: LinkPreview | Fail = Fail("busy", "The preview provider is unavailable.")
            ttl = 0
            try:
                result = self._fetch(home, ref, token, env)
                ttl = 1800 if result.state in ("closed", "merged", "completed", "canceled") else 300
                return result
            except Fail as error:
                if error.kind == "busy" and isinstance(stale, LinkPreview):
                    result = stale
                    return stale
                result = Fail(error.kind, error.message)
                ttl = 600 if error.kind == "not_found" else 60 if error.kind == "unsupported" else 0
                raise
            finally:
                with self._lock:
                    if ttl:
                        self._saved[key] = (time.monotonic() + ttl, result)
                        self._saved.move_to_end(key)
                        if len(self._saved) > 256:
                            self._saved.popitem(last=False)
                    self._pending.pop(key).set_result(result)
        except (OSError, ValueError, RecursionError, httpx.HTTPError) as exc:
            raise Fail("busy", "The preview provider is unavailable.") from exc
