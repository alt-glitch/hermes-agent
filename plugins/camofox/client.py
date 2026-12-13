"""The Camofox REST client: configuration, identity, the conversation's tab sessions and the HTTP calls.

camofox-browser (https://github.com/jo-inc/camofox-browser) is a self-hosted Node.js server around Camoufox (a
Firefox fork with fingerprint spoofing). Its REST API maps onto the browser tools: accessibility snapshots with
element refs, click/type/scroll by ref, screenshots.

Everything is read at each call from the profile (`CAMOFOX_URL`/`CAMOFOX_API_KEY` as the plugin's secrets, the
rest as its settings, which read `browser.camofox.*` and `browser.*` where the previous plugin did). The tab
sessions and the VNC probes live on `Camofox`, what `setup` returns: one per profile in this process, so a gateway
serving several profiles never hands one profile's tab to another.
"""

import ipaddress
import logging
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

import requests
from hermes_plugin import Plugin

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30  # browser.command_timeout's default (seconds)
NO_SESSION_ERROR = "No browser session. Call browser_navigate first."
_DOCKER_HINT = "docker run -p 9377:9377 -e CAMOFOX_PORT=9377 jo-inc/camofox-browser"
# Cold-start budget for the first tab of an idle server (it must outlast the server's own context build).
_TAB_CREATE_RETRY_TIMEOUT_S = 60
# A healthy server that reported no VNC is asked again after this long (a restart can switch VNC on).
_VNC_REPROBE_SECONDS = 60.0
# Task ids whose agent outlives one run (a cron job's), so its browser identity persists.
_AGENT_PREFIX = "cron:"

type Session = dict[str, Any]   # {"user_id", "tab_id", "session_key", "managed", "adopt_existing_tab"}


class Camofox:
    """One profile's Camofox state in this process: the conversations' tab sessions and what the server said about
    VNC. Made by `setup`, read back as `plugin.state`."""

    def __init__(self, plugin: Plugin) -> None:
        self.plugin = plugin
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()
        self.vnc_url: dict[str, str] = {}          # one per server URL: profiles may each point at their own
        self.vnc_missing_at: dict[str, float] = {}
        self.pruned_at: dict[str, float] = {}      # screenshot folder -> last prune

    # ---- configuration ----

    def url(self) -> str:
        """`CAMOFOX_URL` without its trailing slash, or ""."""
        return (self.plugin.secret("CAMOFOX_URL") or "").strip().rstrip("/")

    def api_key(self) -> str:
        return (self.plugin.secret("CAMOFOX_API_KEY") or "").strip()

    def setting(self, key: str) -> Any:
        return self.plugin.settings[key]

    def text(self, key: str) -> str:
        return str(self.setting(key) or "").strip()

    def command_timeout(self) -> int:
        """`browser.command_timeout`, at least 5 s."""
        return max(int(self.setting("command_timeout")), 5)

    def headers(self) -> dict[str, str]:
        key = self.api_key()
        return {"Authorization": f"Bearer {key}"} if key else {}

    # ---- identity ----

    def state_dir(self) -> Path:
        """The profile's root for Camofox identities (`<profile>/browser_auth/camofox`): every derived userId hashes
        it, so a profile keeps the Camofox profile (and its logins) it had."""
        return self.plugin.home / "browser_auth" / "camofox"

    def profile_identity(self, task: str | None = None) -> dict[str, str]:
        """The profile-scoped identity (managed persistence), byte-equal to the one core and the previous plugin
        derived: the userId names the Firefox profile, the session key the logical browser task."""
        root = str(self.state_dir())
        user = uuid.uuid5(uuid.NAMESPACE_URL, f"camofox-user:{root}").hex[:10]
        session = uuid.uuid5(uuid.NAMESPACE_URL, f"camofox-session:{root}:{task or 'default'}").hex[:16]
        return {"user_id": f"hermes_{user}", "session_key": f"task_{session}"}

    def agent_identity(self, agent_key: str) -> dict[str, str]:
        """A scheduled agent's own identity, derived from its key (`cron:<job id>`) so every run of the job reaches
        the same Camofox profile and nothing is stored to drift."""
        digest = uuid.uuid5(uuid.NAMESPACE_URL, f"camofox-agent:{self.state_dir()}:{agent_key}").hex[:16]
        return {"user_id": f"hermes_ag_{digest[:12]}", "session_key": f"agent_{digest}"}

    def override(self, task: str | None) -> dict[str, str] | None:
        """The identity an integration that owns the visible browser shares (`CAMOFOX_USER_ID`), or None."""
        user_id = self.text("user_id")
        if not user_id:
            return None
        return {"user_id": user_id, "session_key": self.text("session_key") or f"task_{(task or 'default')[:16]}"}

    def agent_key(self, task: str | None) -> str | None:
        """`cron:<job id>` for a cron run's conversation (the job outlives the run), else None."""
        if not task:
            return None
        facts = self.plugin.sessions.get(task)
        return f"{_AGENT_PREFIX}{facts.cron_job}" if facts is not None and facts.cron_job else None

    def status_identity(self) -> dict[str, str] | None:
        """The identity `hermes camofox signed-in` checks without making a session: an override, else the profile's
        under managed persistence, else None (a random identity holds nothing worth checking)."""
        identity, source = self.override(None), "override"
        if identity is None and self.setting("managed_persistence"):
            identity, source = self.profile_identity(None), "profile"
        return None if identity is None else {**identity, "source": source}

    # ---- loopback rewrite (a Camofox in Docker) ----

    def rewrite_loopback(self, url: str) -> tuple[str, dict[str, str] | None]:
        """A loopback page URL opened through the host alias when `rewrite_loopback_urls` is on: the browser inside
        a container reaches the host there. The metadata is set only when it rewrote, for the result to say so."""
        if not self.setting("rewrite_loopback_urls"):
            return url, None
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            return url, None
        alias = self.text("loopback_host_alias") or "host.docker.internal"
        if parsed.scheme not in {"http", "https"} or not _is_loopback(parsed.hostname):
            return url, None
        userinfo = (parsed.username + (f":{parsed.password}" if parsed.password else "") + "@") if parsed.username \
            else ""
        host = f"[{alias}]" if ":" in alias and not alias.startswith("[") else alias
        rewritten = urlunsplit(SplitResult(parsed.scheme, f"{userinfo}{host}{f':{port}' if port else ''}",
                                           parsed.path, parsed.query, parsed.fragment))
        return rewritten, {"from": parsed.hostname or "", "to": alias, "original_url": url, "rewritten_url": rewritten}

    # ---- health and VNC ----

    def available(self) -> bool:
        """Whether the server answers `/health` (its VNC address is recorded the first time)."""
        url = self.url()
        if not url:
            return False
        try:
            with requests.get(f"{url}/health", timeout=5) as resp:
                if resp.status_code == 200 and url not in self.vnc_url:
                    vnc = _vnc_from_health(url, resp) or self._vnc_from_status(url)
                    if vnc:
                        self.vnc_url[url] = vnc
                        self.vnc_missing_at.pop(url, None)
                    else:
                        self.vnc_missing_at[url] = time.monotonic()
                return resp.status_code == 200
        except Exception:
            return False

    def _vnc_from_status(self, url: str) -> str | None:
        """The noVNC viewer from camofox-browser's VNC plugin (`GET /vnc/status`, 404 when it is off)."""
        try:
            with requests.get(f"{url}/vnc/status", timeout=2, headers=self.headers()) as resp:
                data = resp.json() if resp.status_code == 200 else None
        except (requests.RequestException, ValueError):
            return None
        if not isinstance(data, dict) or not data.get("enabled"):
            return None
        port = data.get("novncPort")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            return None
        path = data.get("path")
        path = path if isinstance(path, str) and path.startswith("/") else "/vnc.html"
        return f"http://{urlsplit(url).hostname or 'localhost'}:{port}{path}"

    def vnc(self) -> str | None:
        url = self.url()
        missing_at = self.vnc_missing_at.get(url)
        if url not in self.vnc_url and (missing_at is None or time.monotonic() - missing_at >= _VNC_REPROBE_SECONDS):
            self.available()
        return self.vnc_url.get(url)

    # ---- HTTP ----

    def request(self, method: str, path: str, timeout: float | None = None, **kwargs: Any) -> requests.Response:
        """One authenticated call; an error status raises `HTTPError` carrying the server's own explanation."""
        resp = getattr(requests, method)(f"{self.url()}{path}", headers=self.headers(),
                                         timeout=self.command_timeout() if timeout is None else timeout, **kwargs)
        try:
            resp.raise_for_status()
        except requests.HTTPError as exc:
            detail = _error_detail(resp)
            if detail:
                raise requests.HTTPError(f"{exc} ({detail})", response=resp) from exc
            raise
        return resp

    def post(self, path: str, body: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        return self.request("post", path, timeout, json=body).json()

    def get(self, path: str, params: dict[str, str] | None = None, timeout: float | None = None) -> dict[str, Any]:
        return self.request("get", path, timeout, params=params).json()

    def get_raw(self, path: str, params: dict[str, str] | None = None) -> requests.Response:
        return self.request("get", path, None, params=params)

    def delete(self, path: str, timeout: float | None = None) -> dict[str, Any]:
        return self.request("delete", path, timeout, json=None).json()

    def create_tab(self, body: dict[str, Any]) -> dict[str, Any]:
        """`POST /tabs`, retried once after the cold-start failure (a 5xx or a client timeout while an idle server
        builds its browser: the build finishes just after the server's own 30 s budget, so the retry is warm)."""
        try:
            return self.post("/tabs", body)
        except requests.RequestException as exc:
            if not _cold_start(exc):
                raise
            logger.info("camofox tab create failed cold (%s); retrying once", exc)
            return self.post("/tabs", body, timeout=max(self.command_timeout(), _TAB_CREATE_RETRY_TIMEOUT_S))

    def connection_error(self) -> str:
        return (f"Cannot connect to Camofox at {self.url()}. Is the server running? "
                f"Start with: npm start (in camofox-browser dir) or: {_DOCKER_HINT}")

    # ---- sessions ----

    def session(self, task: str | None) -> Session:
        """The conversation's session, made on first use. Identity: an override, else a cron job's own (with
        `durable_agent_identity`), else the profile's (managed persistence), else one derived from the conversation
        (random only without one)."""
        key = task or "default"
        with self.lock:
            found = self.sessions.get(key)
        if found is not None:
            return self._adopt(found)   # network I/O outside the lock
        task_scoped = False
        with self.lock:
            if key in self.sessions:
                return self.sessions[key]
            identity = self.override(key)
            if identity is None and self.setting("durable_agent_identity") and (agent := self.agent_key(task)):
                identity = self.agent_identity(agent)
            if identity is None and self.setting("managed_persistence"):
                identity = self.profile_identity(key)
            if identity is None:
                digest = (uuid.uuid5(uuid.NAMESPACE_URL, f"camofox-task:{self.state_dir()}:{task}").hex[:10]
                          if task else uuid.uuid4().hex[:10])
                identity = {"user_id": f"hermes_{digest}", "session_key": f"task_{key[:16]}"}
                # Its tabs are only ever this conversation's, so a rebuilt entry takes the tab an earlier call opened.
                managed, adopt = False, bool(task) and bool(self.setting("adopt_existing_tab"))
                task_scoped = bool(task)
            else:
                managed, adopt = True, bool(self.setting("adopt_existing_tab"))
            made: Session = {"user_id": identity["user_id"], "tab_id": None, "session_key": identity["session_key"],
                             "managed": managed, "adopt_existing_tab": adopt}
            self.sessions[key] = made
        return self._adopt(made, task_scoped=task_scoped)

    def tracked(self, task: str | None) -> Session | None:
        """The session a browser tool already made for the conversation; never makes one."""
        with self.lock:
            return self.sessions.get(task or "default")

    def _adopt(self, session: Session, *, task_scoped: bool = False) -> Session:
        """Take the tab this session's key already has open on the server (a restart empties the map while Camofox
        keeps the tab). Only this session's own tabs: a shared userId's other tabs belong to other sessions."""
        if session.get("tab_id") or not (task_scoped or session.get("adopt_existing_tab")) or not self.url():
            return session
        try:
            tabs = self.get("/tabs", params=user_params(session), timeout=5).get("tabs", [])
        except Exception as exc:
            logger.debug("Camofox tab adoption failed for %s: %s", session.get("user_id"), exc)
            return session
        mine = [t for t in tabs if isinstance(t, dict) and t.get("listItemId") == session.get("session_key")] \
            if isinstance(tabs, list) else []
        tab_id = mine[-1].get("tabId") if mine else None
        if isinstance(tab_id, str) and tab_id:
            session["tab_id"] = tab_id
        return session

    def resync(self, session: Session) -> bool:
        """After a 404/410 for the cached tab: True when a live tab is tracked again (the same one, or one carrying
        this session's key); otherwise the dead id is forgotten."""
        try:
            tabs = self.get("/tabs", params=user_params(session), timeout=5).get("tabs", [])
        except Exception as exc:
            logger.debug("Camofox tab resync failed for %s: %s", session.get("user_id"), exc)
            return False
        live = [t for t in tabs if isinstance(t, dict) and t.get("tabId")] if isinstance(tabs, list) else []
        if any(t.get("tabId") == session.get("tab_id") for t in live):
            return True
        mine = [t for t in live if t.get("listItemId") == session.get("session_key")]
        session["tab_id"] = mine[-1]["tabId"] if mine else None
        return bool(mine)

    def ensure_tab(self, task: str | None, url: str = "about:blank") -> tuple[Session, dict[str, Any]]:
        """The session with a tab, made at *url* when it has none: (session, the server's create reply or {})."""
        session = self.session(task)
        if not session["tab_id"]:
            data = self.create_tab({"userId": session["user_id"], "listItemId": session["session_key"], "url": url})
            session["tab_id"] = data.get("tabId")
            return session, data
        return session, {}

    def drop(self, task: str | None) -> Session | None:
        with self.lock:
            return self.sessions.pop(task or "default", None)

    def forget_agent(self, agent_key: str) -> dict[str, Any]:
        """Close a scheduled agent's live session on the server (its profile directory is the server's to keep)."""
        user_id = self.agent_identity(agent_key)["user_id"]
        result: dict[str, Any] = {"agent_key": agent_key, "user_id": user_id, "session_closed": False}
        if self.url():
            try:
                self.delete(f"/sessions/{user_id}", timeout=10)
                result["session_closed"] = True
            except Exception as exc:
                logger.debug("Camofox session delete failed for %s: %s", user_id, exc)
        with self.lock:
            for key in [k for k, s in self.sessions.items() if s.get("user_id") == user_id]:
                self.sessions.pop(key, None)
        return result

    def cleanup(self, task: str | None) -> None:
        """At a conversation's end: an identity whose browser profile must outlive it (managed persistence, an
        external owner, a scheduled agent's own) only leaves the map; an ephemeral one is deleted on the server."""
        durable = bool(self.setting("durable_agent_identity")) and self.agent_key(task) is not None
        if self.setting("managed_persistence") or self.override(task) or durable:
            self.drop(task)
            return
        session = self.drop(task)
        if session is None:
            return
        try:
            self.delete(f"/sessions/{session['user_id']}")
        except Exception as exc:
            logger.debug("Camofox close for task %s: %s", task, exc)


def setup(plugin: Plugin) -> Camofox:
    return Camofox(plugin)


def state(plugin: Plugin) -> Camofox:
    found = plugin.state
    if not isinstance(found, Camofox):
        raise RuntimeError("the camofox plugin was not set up in this process")
    return found


def tab_path(session: Session, suffix: str) -> str:
    return f"/tabs/{session['tab_id']}/{suffix}"


def user_params(session: Session) -> dict[str, str]:
    return {"userId": session["user_id"]}


def _is_loopback(hostname: str | None) -> bool:
    if not hostname:
        return False
    host = hostname.strip().strip("[]").lower()
    if host in {"localhost", "localhost.localdomain"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _vnc_from_health(url: str, resp: requests.Response) -> str | None:
    try:
        port = resp.json().get("vncPort")
        if isinstance(port, int) and 1 <= port <= 65535:
            return f"http://{urlsplit(url).hostname or 'localhost'}:{port}"
    except (ValueError, KeyError, AttributeError):
        pass
    return None


def _error_detail(resp: requests.Response) -> str:
    """The server's own explanation (`error`, `code`, `recovery`: `stale_refs`, say)."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    return "; ".join(f"{k}: {body[k]}" for k in ("error", "code", "recovery") if body.get(k))


def _cold_start(exc: requests.RequestException) -> bool:
    """A 5xx answer, or a client timeout, from `POST /tabs` (a 4xx is the request's fault: never retried)."""
    if isinstance(exc, requests.HTTPError):
        status = getattr(exc.response, "status_code", None)
        return status is not None and status >= 500
    return isinstance(exc, requests.Timeout)
