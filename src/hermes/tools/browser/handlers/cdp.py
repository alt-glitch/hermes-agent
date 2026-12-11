"""browser_cdp (one raw DevTools command) and browser_dialog (answer a dialog the supervisor holds).

Raw CDP shares browser_exec's network boundary and must not become its bypass: the metadata floor
holds for every URL a call could make the browser fetch, and while the private-address guard is on
(a browser that reaches networks the terminal cannot) a call that would read a page is refused unless
every page it could reach is verifiably public.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from hermes.core.redact import REDACT_WALK_DEPTH_MARKER, REDACT_WALK_MAX_DEPTH, Mode
from hermes.tools.browser import settings as _settings, session
from hermes.tools.browser.cdp import CdpError, call_once, redact_cdp_url
from hermes.tools.browser.urls import Gate, literal_targets_metadata, url_literals
from hermes.tools.browser.handlers.exec import redactor
from hermes.tools.net import UrlPolicy, WebsitePolicy
from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

DOCS = "https://chromedevtools.github.io/devtools-protocol/"
# Tab listing and navigation read no page content: usable even while a private page is open.
_PAGE_FREE = frozenset({"Browser.getVersion", "Target.getTargets", "Target.attachToTarget", "Target.detachFromTarget",
                        "Target.createTarget", "Target.activateTarget", "Target.closeTarget", "Page.navigate",
                        "Page.reload", "Page.stopLoading"})
# Params these never fetch: patterns, dialog text, cookie scopes. Input.* only types.
_NON_FETCHING = frozenset({"Network.setBlockedURLs", "Network.setRequestInterception", "Fetch.enable",
                           "Page.handleJavaScriptDialog", "Network.setCookie", "Network.setCookies",
                           "Network.deleteCookies", "Storage.setCookies"})
_ORIGINLESS = ("about:", "chrome:", "chrome-untrusted:", "chrome-search:", "devtools:", "edge:", "brave:")
_UNVERIFIED = "<unverified>"
# Result paths that are always opaque base64, and those that are when their carrier says `base64Encoded`.
_BINARY = {"Page.captureScreenshot": (("data",),), "Page.printToPDF": (("data",),),
           "Network.streamResourceContent": (("bufferedData",),),
           "HeadlessExperimental.beginFrame": (("screenshotData",),),
           "CacheStorage.requestCachedResponse": (("response", "body"),)}
_FLAGGED = {"Network.getResponseBody": (("body",),), "Fetch.getResponseBody": (("body",),), "IO.read": (("data",),),
            "Network.getRequestPostData": (("postData",),)}
Paths = tuple[tuple[str, ...], ...]


def _error(message: str, **extra: Any) -> str:
    return json.dumps({"error": message, **extra}, ensure_ascii=False)


def _blocked(message: str, method: str) -> str:
    return _error(message, method=method, cdp_docs=DOCS)


def _scrub(value: Any, mask: Callable[[str], str], always: Paths = (), flagged: Paths = (), depth: int = 0) -> Any:
    """Mask secrets in browser-sent text; protocol-declared binary stays byte-identical."""
    if depth >= REDACT_WALK_MAX_DEPTH:
        return REDACT_WALK_DEPTH_MARKER
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list | tuple):
        return [_scrub(v, mask, depth=depth + 1) for v in value]
    if not isinstance(value, dict):
        return value
    flag = value.get("base64Encoded") is True
    out: dict[Any, Any] = {}
    for key, item in value.items():
        opaque = (key,) in always or ((key,) in flagged and flag)
        sub_always = tuple(p[1:] for p in always if len(p) > 1 and p[0] == key)
        sub_flagged = tuple(p[1:] for p in flagged if len(p) > 1 and p[0] == key)
        out[mask(key) if isinstance(key, str) else key] = item if isinstance(item, str) and opaque else _scrub(
            item, mask, sub_always, sub_flagged, depth + 1)
    return out


def _fetched_urls(method: str, params: Any, key: str = "") -> list[str]:
    if method.startswith("Input.") or method in _NON_FETCHING:
        return []
    if isinstance(params, str):
        return ([params.strip()] if key == "url" and params.strip() else []) + url_literals(params, relative=True)
    if isinstance(params, dict):
        return list(dict.fromkeys(u for k, v in params.items() for u in _fetched_urls(method, v, str(k))))
    if isinstance(params, list | tuple):
        return list(dict.fromkeys(u for v in params for u in _fetched_urls(method, v, key)))
    return []


def _method_target(method: str, params: dict[str, Any], gate: Gate) -> str | None:
    if method == "Runtime.evaluate":
        return next((u for u in url_literals(str(params.get("expression") or "")) if gate.blocked(u)), None)
    if method in ("Page.navigate", "Target.createTarget"):
        url = str(params.get("url") or "").strip()
        if method == "Target.createTarget" and url.lower() == "about:blank":
            return None
        return url if url and gate.blocked(url) else None
    return None


_TEMPLATES = {
    "Page.navigate": "Blocked: CDP Page.navigate target is a private or internal address ({}).",
    "Target.createTarget": "Blocked: CDP Target.createTarget url is a private or internal address ({}).",
    "Runtime.evaluate": "Blocked: CDP Runtime.evaluate expression targets a private or internal address ({}).",
}


def _page_private(endpoint: str, target_id: str | None, gate: Gate, ctx: ToolContext) -> str | None:
    """The private URL a page-reading call could reach, `_UNVERIFIED` when the tabs cannot be read."""
    if not endpoint:
        return _UNVERIFIED
    try:
        infos = call_once(endpoint, "Target.getTargets", {}, None, 5.0, ctx.environ).get("targetInfos") or []
    except Exception as exc:
        logger.debug("browser_cdp: page-URL probe failed: %s", redact_cdp_url(exc))
        return _UNVERIFIED
    acted = next((t for t in infos if t.get("targetId") == target_id), None) if target_id else None
    url = str((acted or {}).get("url") or "")
    if url and gate.blocked(url):
        return url
    if url and acted is not None and acted.get("type") == "page":
        return None
    pages = (str(t.get("url") or "") for t in infos if t.get("type") == "page")
    return next((u for u in pages if u and not u.startswith(_ORIGINLESS) and gate.blocked(u)), None)


def _guard(ctx: ToolContext, gate: Gate, method: str, params: dict[str, Any], endpoint: str,
           target_id: str | None) -> str | None:
    active = not gate.local and not gate.policy.allow_private
    if active and method in _TEMPLATES and (literal := _method_target(method, params, gate)):
        return _blocked(_TEMPLATES[method].format(literal), method)
    urls = _fetched_urls(method, params)
    if metadata := next((u for u in urls if literal_targets_metadata(u, gate.policy)), None):
        return _blocked(f"Blocked: CDP {method} targets a cloud metadata endpoint ({metadata}).", method)
    if not active:
        return None
    if method not in _TEMPLATES and (literal := next(
            (u for u in urls if u.lower().startswith(("http://", "https://")) and gate.blocked(u)), None)):
        return _blocked(f"Blocked: CDP {method} params target a private or internal address ({literal}).", method)
    if method in _PAGE_FREE:
        return None
    found = _page_private(endpoint, target_id, gate, ctx)
    if found == _UNVERIFIED:
        return _blocked(f"Blocked: could not read the browser's targets to verify that raw CDP method {method!r} "
                        "cannot reach a private or internal page.", method)
    if found:
        return _blocked(f"Blocked: page URL targets a private or internal address ({found}). Raw CDP method "
                        f"{method!r} could expose private page content or state.", method)
    return None


def _via_frame(ctx: ToolContext, state: session.BrowserState, frame_id: str, method: str, params: dict[str, Any],
               timeout: float, mask: Callable[[str], str]) -> str:
    supervisor = state.supervisor
    if supervisor is None:
        return _error(f"No CDP supervisor is attached for task={ctx.session_id!r}. Call browser_exec or /browser "
                      "connect first so the supervisor can attach; Page.getFrameTree lists the frame ids you can pass "
                      "here.")
    frame = supervisor.frame(frame_id)
    if frame is None:
        return _error(f"frame_id {frame_id!r} not found in supervisor state. Call Page.getFrameTree to see the "
                      "current frames.")
    if not frame.session:
        return _error(f"frame_id {frame_id!r} is not an out-of-process iframe (no dedicated CDP session). For "
                      "same-origin iframes, use `browser_cdp(method='Runtime.evaluate', params={'expression': "
                      "\"document.querySelector('iframe').contentDocument.title\"})` at the top-level page instead.")
    try:
        result = supervisor.conn.call(method, params, session=frame.session, timeout=timeout)
    except Exception as exc:
        return _error(f"CDP call via supervisor failed: {type(exc).__name__}: {redact_cdp_url(exc)}", cdp_docs=DOCS)
    return json.dumps({"success": True, "method": method, "frame_id": frame_id, "session_id": frame.session,
                       "result": _scrub(result, mask, _BINARY.get(method, ()), _FLAGGED.get(method, ()))},
                      ensure_ascii=False)


def _timeout(value: Any) -> float:
    try:
        seconds = float(value) if value else 30.0
    except (TypeError, ValueError):
        seconds = 30.0
    return max(1.0, min(seconds, 300.0))


def browser_cdp(args: dict[str, Any], ctx: ToolContext) -> str:
    method, params = args.get("method"), args.get("params")
    target_id, frame_id = args.get("target_id") or None, args.get("frame_id") or None
    state = session.of(ctx.state)
    settings = _settings.read(ctx, state.live_cdp)
    gate = Gate(UrlPolicy.from_settings(ctx.config, ctx.environ), WebsitePolicy.load(ctx.config.user, ctx.home.path),
                settings.local_backend)
    scrub = redactor(ctx, state)

    def mask(text: str) -> str:
        return str(scrub.redact(text, Mode(force=True)))

    endpoint = session.resolve_cdp(settings.cdp_override, ctx) if settings.cdp_override else ""
    if frame_id:
        if blocked := _guard(ctx, gate, str(method or ""), params if isinstance(params, dict) else {}, endpoint,
                             str(frame_id)):
            return blocked
        return _via_frame(ctx, state, str(frame_id), str(method or ""), params if isinstance(params, dict) else {},
                          _timeout(args.get("timeout")), mask)
    if not method or not isinstance(method, str):
        return _error("'method' is required (e.g. 'Target.getTargets')", cdp_docs=DOCS)
    if not endpoint:
        return _error("No CDP endpoint is available. Run '/browser connect' to attach to a running Chrome, Brave, "
                      "Chromium, or Edge browser, or set 'browser.cdp_url' in config.yaml.", cdp_docs=DOCS)
    if not endpoint.startswith(("ws://", "wss://")):
        return _error(f"CDP endpoint is not a WebSocket URL: {redact_cdp_url(endpoint)!r}. Expected ws://... or "
                      "wss://... — the /browser connect resolver should have rewritten this. Check that a "
                      "Chromium-family browser is actually listening on the debug port.")
    params = params if params is not None else {}
    if not isinstance(params, dict):
        return _error(f"'params' must be an object/dict, got {type(params).__name__}")
    if blocked := _guard(ctx, gate, method, params, endpoint, target_id):
        return blocked
    timeout = _timeout(args.get("timeout"))
    try:
        result = call_once(endpoint, method, params, target_id, timeout, ctx.environ)
    except TimeoutError as exc:
        return _error(f"CDP call timed out after {timeout}s: {redact_cdp_url(exc)}", method=method)
    except CdpError as exc:
        return _error(redact_cdp_url(exc), method=method)
    except OSError as exc:
        return _error(f"WebSocket error talking to CDP at {redact_cdp_url(endpoint)}: {redact_cdp_url(exc)}. The "
                      "browser may have disconnected — try '/browser connect' again.", method=method)
    except Exception as exc:
        if type(exc).__module__.startswith("websockets"):
            return _error(f"WebSocket error talking to CDP at {redact_cdp_url(endpoint)}: {redact_cdp_url(exc)}. The "
                          "browser may have disconnected — try '/browser connect' again.", method=method)
        return _error(f"Unexpected error: {type(exc).__name__}: {redact_cdp_url(exc)}", method=method)
    payload: dict[str, Any] = {"success": True, "method": method,
                               "result": _scrub(result, mask, _BINARY.get(method, ()), _FLAGGED.get(method, ()))}
    if target_id:
        payload["target_id"] = target_id
    return json.dumps(payload, ensure_ascii=False)


def browser_dialog(args: dict[str, Any], ctx: ToolContext) -> str:
    supervisor = session.of(ctx.state).supervisor
    if supervisor is None:
        return json.dumps({"success": False, "error": "No CDP supervisor is attached to this task: no browser session "
                           "has been started yet. Call browser_exec or /browser connect first."})
    action = str(args.get("action") or "")
    answer = supervisor.respond(action, args.get("prompt_text"), args.get("dialog_id") or None)
    if answer.get("ok"):
        return json.dumps({"success": True, "action": action, "dialog": answer.get("dialog", {})})
    return json.dumps({"success": False, "error": answer.get("error", "unknown error")})
