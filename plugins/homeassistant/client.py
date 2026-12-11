"""What the tools and the platform share: where Home Assistant is, and one REST call to it.

Standard library only (`urllib.request`), so importing it costs nothing and needs no package. Both callers
hand in what they read from Hermes (`plugin.settings`, `plugin.secret`, the platform's setup): nothing here
reads the process environment, so one process serving two profiles never mixes their instances.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

DEFAULT_URL = "http://homeassistant.local:8123"

# Direct connections: Home Assistant is usually on the local network, and a proxy taken from the process
# environment would be another profile's (or nobody's) choice.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def url_scheme_problem(url: str) -> str | None:
    """Why *url* can't be the Home Assistant base URL, or None when it can.

    Without a scheme every request URL becomes ``host/api/...``, which fails with only that string as the
    reason, so the misconfiguration would surface as an endless series of opaque errors.
    """
    if url.startswith(("http://", "https://")):
        return None
    return (
        f"Home Assistant URL {url!r} has no http:// or https:// scheme. Set HASS_URL (or "
        "platforms.homeassistant.extra.url) to the full URL, e.g. https://ha.example.com or "
        "http://homeassistant.local:8123")


def websocket_url(url: str) -> str:
    return url.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + "/api/websocket"


@dataclass(frozen=True, slots=True)
class Instance:
    """One Home Assistant: its base URL (no trailing slash) and a Long-Lived Access Token."""

    url: str
    token: str

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}


class HttpError(Exception):
    """Home Assistant answered with an HTTP error. `message` is its body (HA's 400/404 texts say what to do,
    e.g. "Service call requires responses but caller did not ask for responses")."""

    def __init__(self, status: int, message: str, url: str) -> None:
        self.status, self.message, self.url = status, message, url
        # The same words the previous plugin's HTTP client put in the tool error the model reads.
        super().__init__(f"{status}, message={message!r}, url={url!r}")


def request(instance: Instance, method: str, path: str, timeout: float, payload: Any = None) -> Any:
    """One REST call (GET, or POST with a JSON body). Returns the decoded JSON body; raises `HttpError` for an
    HTTP error and `OSError` (`urllib.error.URLError`, `TimeoutError`) when Home Assistant cannot be reached."""
    url = f"{instance.url}{path}"
    data = json.dumps(payload).encode() if method == "POST" else None
    req = urllib.request.Request(url, data=data, method=method, headers=instance.headers())
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as error:
        try:
            text = error.read().decode("utf-8", "replace")[:500]
        except OSError:
            text = ""
        raise HttpError(error.code, text or str(error.reason or ""), url) from None
    return json.loads(body) if body.strip() else None
