"""Cloud browser vendors: one POST creates a browser and returns its CDP endpoint, one request releases it.

Browser Use with a direct `BROWSER_USE_API_KEY` never comes here: browser-harness starts that cloud
browser itself (`BU_AUTOSPAWN`). Browser Use through the Nous gateway needs the Nous sign-in, which this
build does not have, so its session fails with `main`'s wording and the call falls back to a local
browser the way `main` falls back on any provider failure.
"""
from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.tools.browser._settings import BROWSER_USE, BROWSERBASE, FIRECRAWL, Cloud
from hermes.tools.net import Http, HttpError

logger = logging.getLogger(__name__)
_CLOSE_OK = frozenset({200, 201, 204})
_PAID_FALLBACKS = (
    ("keepAlive", "keepAlive may require paid plan (402), retrying without it. "
                  "Sessions may timeout during long operations."),
    ("proxies", "Proxies unavailable (402), retrying without proxies. Bot detection may be less effective."))


class CloudError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CloudSession:
    provider: str
    label: str
    session_id: str
    cdp_url: str
    name: str


@dataclass(frozen=True, slots=True)
class Release:
    method: str
    url: str
    headers: Mapping[str, str]
    body: Mapping[str, Any] | None


def _env(environ: Mapping[str, str], name: str, default: str = "") -> str:
    return (environ.get(name) or "").strip() or default


def _selection_error(selected: str, failure: str) -> str:
    return (f"browser is configured to use {selected} (set via hermes tools), but {failure}. "
            "Run 'hermes tools' to change it.")


def _post(http: Http, label: str, url: str, headers: Mapping[str, str],
          body: Mapping[str, Any]) -> tuple[int, Any, str]:
    try:
        response = http.post(url, headers=headers, json_body=body, timeout=30.0, raise_for_status=False)
    except OSError as exc:
        raise CloudError(f"{label} API connection failed: {exc}") from exc
    return response.status, response, response.text()


def _created(label: str, status: int, response: Any, text: str) -> dict[str, Any]:
    if not 200 <= status < 300:
        raise CloudError(f"Failed to create {label} session: {status} {text}")
    data = response.json()
    if not isinstance(data, dict):
        raise CloudError(f"Failed to create {label} session: {status} {text}")
    return data


def _browserbase(http: Http, environ: Mapping[str, str], key: str) -> tuple[CloudSession, Release]:
    api_key, project = _env(environ, "BROWSERBASE_API_KEY"), _env(environ, "BROWSERBASE_PROJECT_ID")
    if not (api_key and project):
        raise CloudError("Browserbase requires BROWSERBASE_API_KEY and BROWSERBASE_PROJECT_ID environment variables.")
    base = _env(environ, "BROWSERBASE_BASE_URL", "https://api.browserbase.com").rstrip("/")
    body: dict[str, Any] = {"projectId": project}
    if _env(environ, "BROWSERBASE_KEEP_ALIVE", "true").lower() != "false":
        body["keepAlive"] = True
    timeout = _env(environ, "BROWSERBASE_SESSION_TIMEOUT")
    if timeout.isdigit() and int(timeout) > 0:
        body["timeout"] = int(timeout)
    if _env(environ, "BROWSERBASE_PROXIES", "true").lower() != "false":
        body["proxies"] = True
    if _env(environ, "BROWSERBASE_ADVANCED_STEALTH", "false").lower() == "true":
        body["browserSettings"] = {"advancedStealth": True}
    headers = {"Content-Type": "application/json", "X-BB-API-Key": api_key}
    status, response, text = _post(http, "Browserbase", f"{base}/v1/sessions", headers, body)
    for field, warning in _PAID_FALLBACKS:
        if status == 402 and field in body:
            logger.warning(warning)
            body.pop(field)
            status, response, text = _post(http, "Browserbase", f"{base}/v1/sessions", headers, body)
    data = _created("Browserbase", status, response, text)
    session = CloudSession(BROWSERBASE, "Browserbase", str(data["id"]), str(data["connectUrl"]), _name(key))
    release = Release("POST", f"{base}/v1/sessions/{session.session_id}",
                      {"X-BB-API-Key": api_key, "Content-Type": "application/json"},
                      {"projectId": project, "status": "REQUEST_RELEASE"})
    return session, release


def _firecrawl(http: Http, environ: Mapping[str, str], key: str) -> tuple[CloudSession, Release]:
    api_key = _env(environ, "FIRECRAWL_API_KEY")
    if not api_key:
        raise CloudError("FIRECRAWL_API_KEY environment variable is required. Get your key at https://firecrawl.dev")
    base = _env(environ, "FIRECRAWL_API_URL", "https://api.firecrawl.dev")
    raw_ttl = _env(environ, "FIRECRAWL_BROWSER_TTL", "300")
    ttl = int(raw_ttl) if raw_ttl.lstrip("-").isdigit() else 300
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    status, response, text = _post(http, "Firecrawl", f"{base}/v2/browser", headers, {"ttl": ttl})
    data = _created("Firecrawl browser", status, response, text)
    session = CloudSession(FIRECRAWL, "Firecrawl", str(data["id"]), str(data["cdpUrl"]), _name(key))
    return session, Release("DELETE", f"{base}/v2/browser/{session.session_id}", headers, None)


def _browser_use(cloud: Cloud) -> tuple[CloudSession, Release]:
    if cloud.selected == "nous":
        raise CloudError(_selection_error(
            "nous", "the Nous Tool Gateway is not available (not entitled or unreachable)"))
    if cloud.selected is not None:
        raise CloudError(_selection_error(cloud.selected, "BROWSER_USE_API_KEY is not set"))
    raise CloudError("Browser Use requires a direct BROWSER_USE_API_KEY credential.")


def _name(key: str) -> str:
    return f"hermes_{key}_{uuid.uuid4().hex[:8]}"


Creator = Callable[[Http, Mapping[str, str], str], tuple[CloudSession, Release]]
_CREATORS: dict[str, Creator] = {BROWSERBASE: _browserbase, FIRECRAWL: _firecrawl}


def create(cloud: Cloud, http: Http, environ: Mapping[str, str], key: str) -> tuple[CloudSession, Release]:
    """A new cloud browser for session *key*, and how to release it. Raises `CloudError`."""
    if cloud.name == BROWSER_USE:
        return _browser_use(cloud)
    return _CREATORS[cloud.name](http, environ, key)


def release(http: Http, how: Release, session: CloudSession) -> bool:
    """Best effort: a release that fails is logged, never raised (teardown must go on)."""
    try:
        response = http.request(how.method, how.url, headers=how.headers, json_body=how.body, timeout=10.0,
                                raise_for_status=False)
    except (OSError, HttpError) as exc:
        logger.error("Exception closing %s session %s: %s", session.label, session.session_id, exc)
        return False
    if response.status in _CLOSE_OK:
        return True
    logger.warning("Failed to close %s session %s: HTTP %s - %s", session.label, session.session_id,
                   response.status, response.text()[:200])
    return False
