"""The camofox toolset: browser_navigate ... browser_import_cookies, and the end-of-turn cleanup.

Names, schemas and results are the previous plugin's (and before it, core's Camofox branches), so skills and
prompts that call `browser_navigate` keep working. Every result passes `ToolCall.redact` value by value.
"""

import contextlib
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests
from hermes_plugin import Plugin, ToolCall
from hermes_plugin.hooks import SessionEnd, TurnEnd

from . import policy
from .client import NO_SESSION_ERROR, Camofox, Session, state, tab_path, user_params
from .vault import secret_transport_ok

logger = logging.getLogger(__name__)

VISION_TASK = "camofox_vision"
_SCROLL_REPEAT = 5   # the REST scroll has a fixed step; five of them ≈ core's half viewport and a bit
_MAX_ERROR_CHARS = 2048
_EVAL_UNSUPPORTED = ("JavaScript evaluation is not supported by this Camofox server. "
                     "Use browser_snapshot or browser_vision to inspect page state.")
_TAB_GONE_ERROR = ("The browser tab is gone (the Camofox server reaped it or restarted). "
                   "Call browser_navigate to open the page again.")
_TAB_CHANGED_ERROR = ("The browser tab was replaced (the Camofox server reaped or restarted it); now on {url}. "
                      "Element refs from earlier snapshots no longer apply: call browser_snapshot, then retry.")
_SCREENSHOT_TTL_SECONDS = 86400
_SCREENSHOT_PRUNE_INTERVAL = 3600
_COOKIE_MAX_BYTES = 5 * 1024 * 1024
_COOKIE_MAX_COUNT = 500
_COOKIE_FIELDS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "sameSite")

type Body = Callable[[Session], str]


class _Call:
    """One tool call: the profile's Camofox state, the conversation it runs for, and the output boundary."""

    def __init__(self, call: ToolCall) -> None:
        self.camofox: Camofox = state(call.plugin)
        self.plugin: Plugin = call.plugin
        self.task: str | None = call.session_id or None
        self.call = call

    def dumps(self, payload: Any, **kw: Any) -> str:
        return json.dumps(policy.walk(payload, self.call.redact), ensure_ascii=False, **kw)

    def fail(self, message: str) -> str:
        text = self.call.redact(str(message))
        if len(text) > _MAX_ERROR_CHARS:
            text = text[:_MAX_ERROR_CHARS] + "… [truncated]"
        return json.dumps({"error": text, "success": False}, ensure_ascii=False)

    # ---- the conversation's tab ----

    def snapshot_data(self, session: Session) -> dict[str, Any]:
        return self.camofox.get(tab_path(session, "snapshot"), params=user_params(session))

    def snapshot(self, session: Session) -> tuple[str, int]:
        """(text, refs): cut at `browser.snapshot_threshold` with the whole tree kept. Camoufox's aria snapshot
        prints a filled input's value, so the text is masked like every other browser read."""
        data = self.snapshot_data(session)
        text, limit = self.plugin.redact(data.get("snapshot", "")), policy.threshold(self.plugin)
        if len(text) > limit:
            text = policy.cut(text, limit, self.plugin)
        return text, data.get("refsCount", 0)

    def navigate_tab(self, url: str) -> tuple[Session, dict[str, Any]]:
        """Open *url* in the conversation's tab, made when missing. A 404 (the server collected the tab) or 410
        (Camofox 1.17 and later after a browser restart) means the cached tab is dead: make a new one."""
        session = self.camofox.session(self.task)
        if session["tab_id"]:
            try:
                data = self.camofox.post(tab_path(session, "navigate"), {"userId": session["user_id"], "url": url},
                                         timeout=60)
                return session, data
            except requests.HTTPError as e:
                if e.response is None or e.response.status_code not in (404, 410):
                    raise
                logger.warning("Camofox tab %s returned %s — tab is gone. Creating a fresh tab.",
                               session["tab_id"], e.response.status_code)
                session["tab_id"] = None
        session, created = self.camofox.ensure_tab(self.task, url)
        return session, {**created, "tab_created": True}

    def tab_url(self, session: Session) -> str:
        try:
            tabs = self.camofox.get("/tabs", params=user_params(session), timeout=5).get("tabs", [])
            return next((t.get("url", "") for t in tabs if isinstance(t, dict) and t.get("tabId") == session["tab_id"]),
                        "")
        except Exception:
            return ""

    def on_tab(self, session: Session, body: Body, *, read_only: bool = False) -> str:
        """*body* on the session's tab; when the server says the tab is gone, resync. A read retries on the live
        tab; an input action does not (its element ref came from the old page)."""
        tracked = session["tab_id"]
        try:
            return body(session)
        except requests.HTTPError as e:
            if not _tab_gone(e):
                raise
            if not self.camofox.resync(session):
                return self.fail(_TAB_GONE_ERROR)
            if session["tab_id"] == tracked:   # the tab lives: the 404 was about something else
                raise
            logger.info("Camofox tab %s was gone; continuing in live tab %s", tracked, session["tab_id"])
            if not read_only:
                return self.fail(_TAB_CHANGED_ERROR.format(url=self.tab_url(session) or "another page"))
            return body(session)

    def with_tab(self, body: Body, *, read_only: bool = False) -> str:
        """*body* on the conversation's existing tab; without one, the navigate-first error."""
        try:
            session = self.camofox.session(self.task)
            if not session["tab_id"]:
                return self.fail(NO_SESSION_ERROR)
            return self.on_tab(session, body, read_only=read_only)
        except Exception as e:
            return self.fail(str(e))

    def action(self, suffix: str, body: dict[str, Any], result: Callable[[dict[str, Any]], dict[str, Any]]) -> str:
        return self.with_tab(lambda session: self.dumps(result(self.camofox.post(
            tab_path(session, suffix), {"userId": session["user_id"], **body}))))


def _tab_gone(exc: BaseException) -> bool:
    return isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code in (404, 410)


def _blank_after(requested: str, final: str) -> bool:
    """A real page was asked for and the tab reports no URL or a blank one: the navigation did not happen."""
    landed = (final or "").strip()
    if not landed:
        return True
    return urlsplit(requested).scheme in {"http", "https"} and landed in {"about:blank", "about:newtab"}


def _title(c: _Call, session: Session, data: dict[str, Any]) -> str:
    """The page title: the navigate reply's, else this tab's in `GET /tabs` (Camofox's navigate reply has none)."""
    title = data.get("title")
    if isinstance(title, str) and title:
        return title
    try:
        tabs = c.camofox.get("/tabs", params=user_params(session)).get("tabs", [])
        for tab in tabs if isinstance(tabs, list) else []:
            if isinstance(tab, dict) and tab.get("tabId") == session["tab_id"]:
                found = tab.get("title")
                return found if isinstance(found, str) else ""
    except Exception as exc:
        logger.debug("Camofox title lookup failed for tab %s: %s", session.get("tab_id"), exc)
    return ""


# ---- tools ----

def navigate(args: dict[str, Any], call: ToolCall) -> str:
    """Open the URL; the result carries the title and a compact snapshot."""
    c = _Call(call)
    verdict = call.plugin.check_url(str(args.get("url", "")))
    if verdict.refusal is not None:
        refusal = verdict.refusal
        payload: dict[str, Any] = {"success": False, "error": refusal.message}
        if refusal.rule:
            payload["blocked_by_policy"] = {"host": refusal.host, "rule": refusal.rule, "source": refusal.source}
        return c.dumps(payload)
    url = verdict.url
    try:
        browser_url, rewrite = c.camofox.rewrite_loopback(url)
        session, data = c.navigate_tab(browser_url)
        data = data if isinstance(data, dict) else {}
        final = str(data.get("url") or "")
        ok = data.get("ok", True) is not False
        if ok and _blank_after(browser_url, final):
            return c.fail(f"Navigation reported success but the tab is still blank ({final or 'no URL'}) "
                          f"after requesting {browser_url}. The page did not load — retry browser_navigate "
                          f"or check the Camofox log.")
        result: dict[str, Any] = {"success": ok, "url": final or browser_url, "title": _title(c, session, data)}
        if data.get("tab_created"):
            result["tab_created"] = True
        if not ok:
            reason = "Camofox reported ok:false for this navigation"
            if data.get("googleBlocked"):
                reason += " (googleBlocked: the search engine served a block/captcha page)"
            result["error"] = reason
        if rewrite:
            result["requested_url"], result["url_rewrite"] = url, rewrite
            result["warning"] = f"Rewrote loopback URL for Docker-hosted Camofox: {rewrite['from']} -> {rewrite['to']}"
        if vnc := c.camofox.vnc():
            result["vnc_url"] = vnc
            result["vnc_hint"] = ("Browser is visible via VNC. "
                                  "Share this link with the user so they can watch the browser live.")
        try:   # a compact snapshot so the model can act at once; the navigation stands without it
            result["snapshot"], result["element_count"] = c.snapshot(session)
        except Exception:
            logger.debug("Camofox snapshot after navigation failed", exc_info=True)
        return c.dumps(result)
    except requests.HTTPError as e:
        return c.fail(f"Navigation failed: {e}")
    except requests.ConnectionError:
        return c.dumps({"success": False, "error": c.camofox.connection_error()})
    except Exception as e:
        return c.fail(str(e))


def snapshot(args: dict[str, Any], call: ToolCall) -> str:
    c = _Call(call)

    def body(session: Session) -> str:
        text, refs = c.snapshot(session)
        return c.dumps({"success": True, "snapshot": text, "element_count": refs})
    return c.with_tab(body, read_only=True)


def click(args: dict[str, Any], call: ToolCall) -> str:
    ref = str(args.get("ref", "")).lstrip("@")   # the tools write refs as @e5; Camofox wants e5
    return _Call(call).action("click", {"ref": ref}, lambda data: {"success": True, "clicked": ref,
                                                                    "url": data.get("url", "")})


def type_into(args: dict[str, Any], call: ToolCall) -> str:
    """The raw text goes to the page; the result masks secret-looking text wherever the server echoed it."""
    c = _Call(call)
    text = str(args.get("text", ""))
    try:
        session = c.camofox.session(c.task)
        if not session["tab_id"]:
            return c.fail(NO_SESSION_ERROR)
        ref = str(args.get("ref", "")).lstrip("@")

        def body(sess: Session) -> str:
            c.camofox.post(tab_path(sess, "type"), {"userId": sess["user_id"], "ref": ref, "text": text})
            return c.dumps(policy.mask_typed({"success": True, "typed": c.plugin.redact(text), "element": ref},
                                             text, c.plugin))
        return policy.mask_typed(c.on_tab(session, body), text, c.plugin)
    except Exception as e:
        return c.fail(policy.mask_typed(str(e), text, c.plugin))


def scroll(args: dict[str, Any], call: ToolCall) -> str:
    c = _Call(call)
    direction = str(args.get("direction", "down"))
    if direction not in {"up", "down"}:
        return c.dumps({"success": False, "error": f"Invalid direction '{direction}'. Use 'up' or 'down'."})
    result = ""
    for _ in range(_SCROLL_REPEAT):
        result = c.action("scroll", {"direction": direction}, lambda data: {"success": True, "scrolled": direction})
        if not json.loads(result).get("success"):
            break   # a failed step (tab replaced or gone) is the answer; the rest would hide it
    return result


def back(args: dict[str, Any], call: ToolCall) -> str:
    return _Call(call).action("back", {}, lambda data: {"success": True, "url": data.get("url", "")})


def press(args: dict[str, Any], call: ToolCall) -> str:
    key = str(args.get("key", ""))
    return _Call(call).action("press", {"key": key}, lambda data: {"success": True, "pressed": key})


def _images(text: str) -> list[dict[str, str]]:
    """`img "alt"` entries of an accessibility snapshot, each with the URL on the `/url:` line after it."""
    found = []
    lines = text.split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith(("- img ", "img ")):
            continue
        alt = re.search(r'img\s+"([^"]*)"', stripped)
        src = re.search(r"/url:\s*(\S+)", lines[i + 1].strip()) if i + 1 < len(lines) else None
        alt_text, src_text = (alt.group(1) if alt else ""), (src.group(1) if src else "")
        if alt_text or src_text:
            found.append({"src": src_text, "alt": alt_text})
    return found


def get_images(args: dict[str, Any], call: ToolCall) -> str:
    c = _Call(call)

    def body(session: Session) -> str:
        images = policy.walk(_images(c.snapshot_data(session).get("snapshot", "")), c.plugin.redact)
        return c.dumps({"success": True, "images": images, "count": len(images)})
    return c.with_tab(body, read_only=True)


def _parsed(raw: Any) -> Any:
    """The page value; a JSON string is parsed so the model gets structured data."""
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return raw


def _evaluate(c: _Call, expression: str) -> str:
    try:
        # Never open a tab just to evaluate: a blank tab in a shared Camofox profile is a side effect, and with
        # adopt_existing_tab it could later be adopted in place of the real one.
        session = c.camofox.session(c.task)
        if not session["tab_id"]:
            return c.fail(NO_SESSION_ERROR)

        def body(sess: Session) -> str:
            resp = c.camofox.post(tab_path(sess, "evaluate"), {"expression": expression, "userId": sess["user_id"]})
            value = _parsed(resp.get("result") if isinstance(resp, dict) else resp)
            return c.dumps({"success": True, "result": policy.walk(value, c.plugin.redact),
                            "result_type": type(value).__name__}, default=str)
        return c.on_tab(session, body)
    except requests.HTTPError as e:
        if e.response is not None and e.response.status_code in (404, 405, 501):   # no /evaluate on this server
            return c.dumps({"success": False, "error": _EVAL_UNSUPPORTED})
        return c.fail(str(e))
    except Exception as e:
        return c.fail(str(e))


def console(args: dict[str, Any], call: ToolCall) -> str:
    """Evaluate `expression` in the page; without one, say console capture is not available."""
    c = _Call(call)
    expression = args.get("expression")
    if expression is not None:
        if refusal := policy.eval_refusal(str(expression), c.plugin):
            return c.dumps({"success": False, "error": refusal})
        return _evaluate(c, str(expression))
    return c.dumps({
        "success": True, "console_messages": [], "js_errors": [], "total_messages": 0, "total_errors": 0,
        "note": "Console log capture is not available with the Camofox backend. "
                "Use browser_snapshot or browser_vision to inspect page state."})


def _prune_screenshots(c: _Call, folder: Path) -> None:
    """Screenshots older than a day go, at most once an hour per folder."""
    now = time.time()
    if now - c.camofox.pruned_at.get(str(folder), 0.0) < _SCREENSHOT_PRUNE_INTERVAL:
        return
    c.camofox.pruned_at[str(folder)] = now
    try:
        for entry in folder.iterdir():
            if entry.is_file() and entry.name.startswith("browser_screenshot_") \
                    and entry.stat().st_mtime < now - _SCREENSHOT_TTL_SECONDS:
                entry.unlink(missing_ok=True)
    except OSError:
        logger.debug("Failed pruning old Camofox screenshots in %s", folder, exc_info=True)


def vision(args: dict[str, Any], call: ToolCall) -> str:
    """A screenshot of the tab, answered by the `camofox_vision` side task (which inherits `auxiliary.vision`)."""
    c = _Call(call)
    question = str(args.get("question", ""))

    def body(session: Session) -> str:
        content = c.camofox.get_raw(tab_path(session, "screenshot"), params=user_params(session)).content
        folder = c.plugin.cache_dir("screenshots")
        _prune_screenshots(c, folder)
        path = folder / f"browser_screenshot_{uuid.uuid4().hex[:8]}.png"
        path.write_bytes(content)
        try:
            answer = c.plugin.complete(VISION_TASK, "", f"Analyze this browser screenshot and answer: {question}",
                                       images=[("image/png", content)], temperature=0.1, timeout=120)
        except Exception as e:
            logger.warning("browser_vision analysis failed: %s", e)
            return c.dumps({"success": False, "error": f"Error during vision analysis: {e!s}",
                            "screenshot_path": str(path),
                            "note": "Screenshot was captured but vision analysis failed. "
                                    "You can still share it via MEDIA:<path>."})
        analysis = (answer.text or "").strip() or "Vision analysis returned no content."
        # What the vision model read off the page is masked before it reaches the conversation.
        return c.dumps({"success": True, "analysis": c.plugin.redact(analysis), "screenshot_path": str(path)})
    return c.with_tab(body, read_only=True)


# ---- cookie import ----

def netscape(text: str) -> list[dict[str, Any]]:
    """cookies.txt (Netscape) lines as Playwright cookies: BOM, `#HttpOnly_`, CRLF and tabs inside values handled
    as camofox-browser's own lib/cookies.js handles them."""
    cookies = []
    for raw in text.lstrip("﻿").splitlines():
        line = raw.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        http_only = line.startswith("#HttpOnly_")
        parts = (line[len("#HttpOnly_"):] if http_only else line).split("\t")
        if len(parts) < 7:
            continue
        try:
            expires = int(parts[4])
        except ValueError:
            continue
        cookies.append({"name": parts[5], "value": "\t".join(parts[6:]), "domain": parts[0], "path": parts[2],
                        "expires": expires, "httpOnly": http_only, "secure": parts[3].upper() == "TRUE"})
    return cookies


def _cookies_dir(c: _Call) -> str:
    """`browser.camofox.cookies_dir` with `~` expanded (default `~/.camofox/cookies`)."""
    return os.path.normpath(os.path.expanduser(c.camofox.text("cookies_dir") or "~/.camofox/cookies"))


def _cookie_file(c: _Call, relative: str, suffix: str | None) -> list[dict[str, Any]]:
    """A cookies.txt that resolves inside the cookies folder, at most 5 MB, filtered by domain suffix."""
    base = os.path.realpath(_cookies_dir(c))
    if os.path.isabs(relative):
        raise ValueError("cookies_path must be a relative path within the cookies directory")
    resolved = os.path.realpath(os.path.join(base, relative))
    if not (resolved == base or resolved.startswith(base + os.sep)):
        raise ValueError("cookies_path must be a relative path within the cookies directory")
    if not os.path.isfile(resolved):
        raise FileNotFoundError(f"Cookie file not found: {relative}")
    size = os.path.getsize(resolved)
    if size > _COOKIE_MAX_BYTES:
        raise ValueError(f"Cookie file too large (max {_COOKIE_MAX_BYTES} bytes, got {size})")
    with open(resolved, encoding="utf-8") as fh:
        cookies = netscape(fh.read())
    if suffix:
        cookies = [cookie for cookie in cookies if cookie["domain"].endswith(suffix)]
    return [{k: cookie[k] for k in _COOKIE_FIELDS if k in cookie} for cookie in cookies]


def import_cookies(args: dict[str, Any], call: ToolCall) -> str:
    """A cookies.txt into the conversation's Camofox user (`POST /sessions/<user>/cookies`)."""
    c = _Call(call)
    if not c.camofox.api_key():
        return c.fail("CAMOFOX_API_KEY is not set. Cookie import is disabled unless you set "
                      "CAMOFOX_API_KEY on both the Camofox server and Hermes.")
    if not secret_transport_ok(c.camofox.url(), c.plugin):
        return c.fail("Cookie import refuses a plain-HTTP Camofox URL on a remote host; use HTTPS "
                      "or set browser.camofox.allow_insecure_transport: true.")
    suffix = args.get("domain_suffix")
    try:
        cookies = _cookie_file(c, str(args.get("cookies_path", "")), None if suffix is None else str(suffix))
    except (ValueError, OSError) as exc:
        return c.fail(str(exc))
    if not cookies:
        return c.fail("No cookies found in file (after optional domain filter).")
    if len(cookies) > _COOKIE_MAX_COUNT:
        return c.fail(f"Too many cookies ({len(cookies)}). Maximum is {_COOKIE_MAX_COUNT} per request.")
    session = c.camofox.session(c.task)
    try:
        data = c.camofox.post(f"/sessions/{session['user_id']}/cookies", {"cookies": cookies})
    except requests.HTTPError as exc:
        detail = ""
        with contextlib.suppress(ValueError):
            detail = (exc.response.json() or {}).get("error", "") if exc.response is not None else ""
        return c.fail(f"Camofox cookie import failed (HTTP {getattr(exc.response, 'status_code', '?')}): "
                      f"{detail or exc}")
    except requests.ConnectionError:
        return c.fail(c.camofox.connection_error())
    count = data.get("count", len(cookies)) if isinstance(data, dict) else len(cookies)
    logger.info("camofox cookies imported task=%s user=%s count=%s", c.task, session["user_id"], count)  # no values
    return c.dumps({"success": True, "imported": count, "user_id": session["user_id"]})


# ---- availability and cleanup ----

def configured(plugin: Plugin) -> bool:
    """The tools are offered once CAMOFOX_URL is set (no network probe: this runs while the tool list is built)."""
    return bool(state(plugin).url())


def cookie_import_available(plugin: Plugin) -> bool:
    """Cookie import needs the server URL and the bearer token its cookie route checks."""
    camofox = state(plugin)
    url = camofox.url()
    return bool(url) and bool(camofox.api_key()) and secret_transport_ok(url, plugin)


def on_turn_end(event: TurnEnd, plugin: Plugin) -> None:
    """The conversation's Camofox session ends with each turn (core's cleanup_task_resources did), except with
    `browser.headed` on, where someone watches the window."""
    if event.session_id and not plugin.settings["headed"]:
        state(plugin).cleanup(event.session_id)


def on_session_end(event: SessionEnd, plugin: Plugin) -> None:
    """A conversation that ends without a last turn (the CLI quits, `/new`) still loses its session."""
    if event.session_id:
        state(plugin).cleanup(event.session_id)


# ---- signed-in status (read-only, `hermes camofox signed-in`) ----

def _host_matches(domain: str, host: str) -> bool:
    """RFC 6265 domain-match: the host equals the cookie's domain or is below it."""
    bare = domain.strip().strip(".").lower()
    return bool(bare) and (host == bare or host.endswith("." + bare))


def _origin_host(origin: str) -> str:
    text = (origin or "").strip()
    if not text:
        raise ValueError("origin is required (e.g., 'https://github.com' or 'github.com')")
    if "://" not in text:
        text = f"https://{text}"
    parts = urlsplit(text)
    host = (parts.hostname or "").strip().strip("[]").lower()
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError(f"Could not read an http(s) host from origin {origin!r}")
    return host


def _expiry(cookie: dict[str, Any]) -> float:
    try:
        return float(cookie.get("expires", -1))
    except (TypeError, ValueError):
        return -1


def summarise(cookies: list[Any], host: str, now: float) -> dict[str, Any]:
    """Names, counts and the earliest expiry of the origin's cookies: values never leave here."""
    matching = [c for c in cookies if isinstance(c, dict) and isinstance(c.get("domain"), str)
                and _host_matches(c["domain"], host)]
    live = [c for c in matching if not 0 < _expiry(c) <= now]
    expiring = [(_expiry(c), str(c.get("name", ""))) for c in live if _expiry(c) > 0]
    earliest = min(expiring, key=lambda pair: pair[0]) if expiring else None
    summary: dict[str, Any] = {
        "cookie_count": len(matching),
        "active_cookie_count": len(live),
        "cookie_names": sorted(str(c.get("name", "")) for c in matching),
        "expired_count": len(matching) - len(live),
        "session_cookie_count": sum(1 for c in live
                                    if not (isinstance(c.get("expires"), int | float) and c["expires"] > 0)),
    }
    if earliest is not None:
        summary["earliest_expiry"] = datetime.fromtimestamp(earliest[0], tz=UTC).isoformat().replace("+00:00", "Z")
        summary["earliest_expiry_cookie"] = earliest[1]
    return summary


def signed_in(plugin: Plugin, origin: str, user_id: str | None = None, open_session: bool = False) -> dict[str, Any]:
    """Whether the Camofox profile still holds cookies for *origin* (`GET /sessions/<user>/storage_state`, the route
    CAMOFOX_API_KEY gates): names and expiries only."""
    camofox = state(plugin)
    url = camofox.url()
    if not url:
        return {"success": False, "error": "CAMOFOX_URL is not set. Run `hermes camofox setup` first."}
    if not camofox.api_key():
        return {"success": False, "error": "CAMOFOX_API_KEY is not set. Signed-in status reads the server's "
                "storage-state route, which requires CAMOFOX_API_KEY on both the Camofox server and Hermes."}
    if not secret_transport_ok(url, plugin):   # the export carries every cookie value, the request the bearer
        return {"success": False, "error": "Signed-in status refuses a plain-HTTP Camofox URL on a remote host; use "
                "HTTPS or set browser.camofox.allow_insecure_transport: true."}
    try:
        host = _origin_host(origin)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    checked, source = (str(user_id).strip(), "user_id") if str(user_id or "").strip() else (None, None)
    if checked is None:
        identity = camofox.status_identity()
        if identity is None:
            return {"success": False, "error": "No durable Camofox identity to check: turn on "
                    "browser.camofox.managed_persistence, or pass --user-id."}
        checked, source = identity["user_id"], identity["source"]
    path = f"/sessions/{checked}/storage_state"
    try:
        data = camofox.get(path)
    except requests.HTTPError as exc:
        if getattr(exc.response, "status_code", None) != 404:
            return {"success": False, "error": f"Camofox storage-state read failed ({exc})."}
        if not open_session:
            return {"success": True, "origin": host, "user_id": checked, "identity_source": source,
                    "signed_in": None, "reason": "no_active_session",
                    "note": "No active Camofox session for this profile: its persisted logins are not loaded right "
                            "now, so they may still be valid. Run again with --open-session to load the profile "
                            "(opens one about:blank tab)."}
        try:   # opt-in: building the session restores the persisted cookies
            camofox.create_tab({"userId": checked, "sessionKey": f"status_{uuid.uuid4().hex[:12]}",
                                "url": "about:blank"})
            data = camofox.get(path)
        except requests.HTTPError as exc2:
            return {"success": False, "error": f"Camofox could not load the profile ({exc2})."}
        except requests.ConnectionError:
            return {"success": False, "error": camofox.connection_error()}
    except requests.ConnectionError:
        return {"success": False, "error": camofox.connection_error()}
    cookies = data.get("cookies") if isinstance(data, dict) else None
    if not isinstance(cookies, list):
        return {"success": False, "error": "Camofox storage-state response had no cookie list."}
    summary = summarise(cookies, host, time.time())
    return {"success": True, "origin": host, "user_id": checked, "identity_source": source,
            "signed_in": summary["active_cookie_count"] > 0, **summary}
