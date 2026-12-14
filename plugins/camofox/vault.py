"""browser_vault on Camofox pages: the `browser_page` backend.

Camofox has no CDP endpoint, so the vault cannot reach its tab the way it reaches a local Chromium. Hermes asks this
backend instead, for the conversation whose tab browser_navigate opened. Scripts travel as a JSON body over the
Camofox REST API into Playwright's `page.evaluate`, never in argv. A script that carries a credential goes only to a
loopback or HTTPS Camofox, with redirects refused and no proxy; Hermes wraps it so a page error stays in the page,
and words every failure on that path itself.
"""

from urllib.parse import urlsplit

from hermes_plugin import JsonValue, Plugin
from hermes_plugin.browser import PageBackend, PageSessionId

from .client import NO_SESSION_ERROR, state, tab_path

_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
# An empty string per scheme and for "all": requests drops None-valued proxies after merging the environment, so
# ALL_PROXY would still carry the fill script past the loopback/HTTPS check; "" survives the merge as "no proxy".
_NO_PROXIES = {"http": "", "https": "", "all": ""}


def secret_transport_ok(url: str, plugin: Plugin) -> bool:
    """A credential may go to this Camofox URL: HTTPS, or plain HTTP on loopback (any host with
    `browser.camofox.allow_insecure_transport: true`); never with userinfo, a query or a fragment."""
    parts = urlsplit(url)
    if parts.username or parts.password or parts.query or parts.fragment:
        return False
    insecure = plugin.settings["allow_insecure_transport"] is True
    return parts.scheme == "https" or (parts.scheme == "http" and (parts.hostname in _LOOPBACK_HOSTS or insecure))


class CamofoxPages(PageBackend):
    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin

    def has_page(self, session_id: PageSessionId) -> bool:
        camofox = state(self.plugin)
        session = camofox.tracked(session_id)
        return bool(camofox.url() and session and session.get("tab_id"))

    def evaluate(self, session_id: PageSessionId, expression: str, *, secret: bool) -> JsonValue:
        camofox = state(self.plugin)
        session = camofox.tracked(session_id)
        if not session or not session.get("tab_id"):
            raise RuntimeError(NO_SESSION_ERROR)
        if secret and not secret_transport_ok(camofox.url(), self.plugin):
            raise RuntimeError("vault fills need CAMOFOX_URL on loopback or HTTPS")
        resp = camofox.request("post", tab_path(session, "evaluate"), allow_redirects=False, proxies=_NO_PROXIES,
                               json={"expression": expression, "userId": session["user_id"]}).json()
        if not isinstance(resp, dict) or "result" not in resp or resp.get("error"):
            raise RuntimeError(str(resp.get("error") if isinstance(resp, dict) else "") or "evaluate failed")
        return resp["result"]


def pages(plugin: Plugin) -> CamofoxPages:
    return CamofoxPages(plugin)
