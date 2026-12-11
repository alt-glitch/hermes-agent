"""The CDP supervisor: one live connection per conversation's browser that sees every tab, holds the
JavaScript dialogs pages open until the model answers them (`browser.dialog_policy`), and keeps the
out-of-process iframes' sessions for `browser_cdp(frame_id=...)`.

Dialogs reach it two ways: Chrome's own `Page.javascriptDialogOpening`, and a page script that turns
`alert`/`confirm`/`prompt` into a synchronous request to a host that never resolves, which the `Fetch`
domain pauses and the supervisor answers (cloud proxies that auto-dismiss native dialogs never stop
that one). A dialog nobody answers is dismissed after `browser.dialog_timeout_s`.

Events arrive on the connection's reader thread; anything that must send a command is handed to the
supervisor's own worker thread, so the reader never waits on itself.
"""

import base64
import json
import logging
import queue
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

from hermes.core.owner import Background
from hermes.core.units import seconds
from hermes.tools.browser.cdp import Connection
from hermes.tools.browser.settings import DialogPolicy

logger = logging.getLogger(__name__)

RECENT = 20
BRIDGE_HOST = "hermes-dialog-bridge.invalid"
_BRIDGE_SCRIPT = """(() => {
  if (window.__hermesDialogBridge) return;
  window.__hermesDialogBridge = true;
  const ask = (kind, message, preset) => {
    try {
      const query = new URLSearchParams({kind, message: String(message ?? ""), default_prompt: String(preset ?? "")});
      const xhr = new XMLHttpRequest();
      xhr.open("GET", "http://BRIDGE_HOST/?" + query, false);
      xhr.send(null);
      return xhr.status === 200 ? JSON.parse(xhr.responseText || "null") : null;
    } catch (e) { return null; }
  };
  window.alert = (message) => { ask("alert", message, ""); };
  window.confirm = (message) => Boolean(ask("confirm", message, "")?.accept);
  window.prompt = (message, preset) => {
    const answer = ask("prompt", message, preset);
    return answer && answer.accept ? String(answer.prompt_text ?? "") : null;
  };
})();""".replace("BRIDGE_HOST", BRIDGE_HOST)
_AUTO_ATTACH = {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True}


@dataclass
class Dialog:
    id: str
    type: str
    message: str
    default_prompt: str
    opened_at: float
    session: str
    frame_id: str | None = None
    bridge_request: str | None = None


@dataclass(frozen=True, slots=True)
class Frame:
    frame_id: str
    url: str
    session: str | None         # an out-of-process iframe's own CDP session


class Supervisor:
    def __init__(self, url: str, environ: Mapping[str, str], policy: DialogPolicy, timeout: float,
                 redact: Callable[[str], str]) -> None:
        self.url, self.policy, self.timeout, self._redact = url, policy, timeout, redact
        self._lock = threading.Lock()
        self._pending: dict[str, Dialog] = {}
        self._recent: list[dict[str, Any]] = []
        self._timers: dict[str, threading.Timer] = {}
        self._pages: dict[str, str] = {}          # target id -> flattened session
        self._frames: dict[str, Frame] = {}
        self._seq = 0
        self.driven_target: str | None = None
        self._work: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._jobs = Background("cdp-supervisor")
        self._jobs.thread("worker", lambda _stop: self._serve())
        self.conn = Connection(url, environ, self._event)
        self.conn.call("Target.setDiscoverTargets", {"discover": True})
        for info in self.conn.call("Target.getTargets").get("targetInfos") or []:
            if info.get("type") == "page":
                self._attach(str(info["targetId"]))

    # --- lifecycle --------------------------------------------------------------------------

    def alive(self) -> bool:
        return not self.conn.closed.is_set()

    def stop(self) -> None:
        with self._lock:
            timers, self._timers = list(self._timers.values()), {}
        for timer in timers:
            timer.cancel()
        self.conn.close()
        self._work.put(None)
        self._jobs.close(seconds(5))

    def _serve(self) -> None:
        while (job := self._work.get()) is not None:
            try:
                job()
            except Exception:
                logger.debug("supervisor job failed", exc_info=True)

    def _later(self, job: Callable[[], None]) -> None:
        self._work.put(job)

    # --- sessions ---------------------------------------------------------------------------

    def _attach(self, target_id: str) -> str:
        with self._lock:
            if target_id in self._pages:
                return self._pages[target_id]
        session = str(self.conn.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"])
        with self._lock:
            self._pages[target_id] = session
        self._enable(session)
        return session

    def _enable(self, session: str) -> None:
        for method, params in (("Page.enable", {}), ("Target.setAutoAttach", _AUTO_ATTACH),
                               ("Page.addScriptToEvaluateOnNewDocument", {"source": _BRIDGE_SCRIPT,
                                                                          "runImmediately": True}),
                               ("Fetch.enable", {"patterns": [{"urlPattern": f"http://{BRIDGE_HOST}/*",
                                                               "requestStage": "Request"}]}),
                               ("Runtime.evaluate", {"expression": _BRIDGE_SCRIPT, "returnByValue": True})):
            try:
                self.conn.call(method, params, session=session, timeout=5.0)
            except Exception as exc:
                logger.debug("%s on %s failed: %s", method, session[:12], exc)

    def _attach_quietly(self, target_id: str) -> None:
        self._attach(target_id)

    def page_session(self, target_id: str) -> str:
        """The supervisor's session on a page target (attached on demand)."""
        return self._attach(target_id)

    def frame(self, frame_id: str) -> Frame | None:
        with self._lock:
            return self._frames.get(frame_id)

    # --- events (reader thread) -------------------------------------------------------------

    def _event(self, method: str, params: dict[str, Any], session: str | None) -> None:
        handler = _HANDLERS.get(method)
        if handler is not None:
            handler(self, params, session)

    def _target_created(self, params: dict[str, Any], _session: str | None) -> None:
        info = params.get("targetInfo") or {}
        if info.get("type") == "page":
            target = str(info["targetId"])
            self._later(lambda: self._attach_quietly(target))

    def _target_gone(self, params: dict[str, Any], _session: str | None) -> None:
        target = params.get("targetId") or (params.get("targetInfo") or {}).get("targetId")
        with self._lock:
            self._pages.pop(str(target), None)
            self._frames.pop(str(target), None)

    def _attached(self, params: dict[str, Any], _parent: str | None) -> None:
        info, session = params.get("targetInfo") or {}, str(params.get("sessionId") or "")
        if info.get("type") == "iframe" and session:
            with self._lock:
                self._frames[str(info["targetId"])] = Frame(str(info["targetId"]), str(info.get("url") or ""), session)
            self._later(lambda: self._enable(session))

    def _frame_attached(self, params: dict[str, Any], _session: str | None) -> None:
        frame_id = str(params.get("frameId") or "")
        with self._lock:
            if frame_id and frame_id not in self._frames:
                self._frames[frame_id] = Frame(frame_id, "", None)

    def _opening(self, params: dict[str, Any], session: str | None) -> None:
        self._admit(str(params.get("type") or ""), str(params.get("message") or ""),
                    str(params.get("defaultPrompt") or ""), session or "", params.get("frameId"), None)

    def _paused(self, params: dict[str, Any], session: str | None) -> None:
        url, request_id = str((params.get("request") or {}).get("url") or ""), str(params.get("requestId") or "")
        if not request_id:
            return
        if urlsplit(url).hostname != BRIDGE_HOST:
            self._later(lambda: self._quiet("Fetch.continueRequest", {"requestId": request_id}, session))
            return
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        self._admit(query.get("kind") or "alert", query.get("message", ""), query.get("default_prompt", ""),
                    session or "", params.get("frameId"), request_id)

    def _closed(self, params: dict[str, Any], session: str | None) -> None:
        with self._lock:
            native = next((d.id for d in self._pending.values()
                           if d.session == (session or "") and d.bridge_request is None), None)
        if native:
            self._retire(native, "remote")

    # --- dialogs ----------------------------------------------------------------------------

    def _admit(self, kind: str, message: str, preset: str, session: str, frame_id: object,
               bridge: str | None) -> None:
        with self._lock:
            self._seq += 1
            dialog = Dialog(f"d-{self._seq}", kind, message, preset, time.time(), session,
                            str(frame_id) if frame_id else None, bridge)
        if self.policy is not DialogPolicy.MUST_RESPOND:
            accept = self.policy is DialogPolicy.AUTO_ACCEPT
            self._archive(dialog, "auto_policy")
            self._later(lambda: self._answer_quietly(dialog, accept, preset if accept else ""))
            return
        timer = threading.Timer(self.timeout, lambda: self._expire(dialog.id))
        timer.daemon = True
        with self._lock:
            self._pending[dialog.id] = dialog
            self._timers[dialog.id] = timer
        timer.start()

    def _expire(self, dialog_id: str) -> None:
        with self._lock:
            dialog = self._pending.get(dialog_id)
        if dialog is None:
            return
        logger.warning("CDP supervisor: dialog %s (%s) auto-dismissed after %ss timeout", dialog_id, dialog.type,
                       self.timeout)
        self._retire(dialog_id, "watchdog")
        self._answer_quietly(dialog, False, None)

    def _answer(self, dialog: Dialog, accept: bool, text: str | None) -> None:
        if dialog.bridge_request:
            body = json.dumps({"accept": accept, "dialog_id": dialog.id,
                               "prompt_text": (text or "") if dialog.type == "prompt" else ""}).encode()
            self._quiet("Fetch.fulfillRequest", {
                "requestId": dialog.bridge_request, "responseCode": 200, "body": base64.b64encode(body).decode(),
                "responseHeaders": [{"name": "Content-Type", "value": "application/json"},
                                    {"name": "Access-Control-Allow-Origin", "value": "*"}]}, dialog.session)
            return
        params: dict[str, Any] = {"accept": accept}
        if text is not None and dialog.type == "prompt":
            params["promptText"] = text
        self.conn.call("Page.handleJavaScriptDialog", params, session=dialog.session or None, timeout=5.0)

    def _answer_quietly(self, dialog: Dialog, accept: bool, text: str | None) -> None:
        try:
            self._answer(dialog, accept, text)
        except Exception as exc:
            logger.debug("auto response failed for %s: %s", dialog.id, exc)

    def _quiet(self, method: str, params: dict[str, Any], session: str | None) -> None:
        try:
            self.conn.call(method, params, session=session, timeout=5.0)
        except Exception as exc:
            logger.debug("%s failed: %s", method, exc)

    def _retire(self, dialog_id: str, closed_by: str) -> None:
        with self._lock:
            dialog = self._pending.pop(dialog_id, None)
            timer = self._timers.pop(dialog_id, None)
        if timer is not None:
            timer.cancel()
        if dialog is not None:
            self._archive(dialog, closed_by)

    def _archive(self, dialog: Dialog, closed_by: str) -> None:
        record = {"id": dialog.id, "type": dialog.type, "message": self._redact(dialog.message),
                  "opened_at": dialog.opened_at, "closed_at": time.time(), "closed_by": closed_by,
                  "frame_id": dialog.frame_id}
        with self._lock:
            self._recent = [*self._recent, record][-RECENT:]

    def view(self, dialog: Dialog) -> dict[str, Any]:
        return {"id": dialog.id, "type": dialog.type, "message": self._redact(dialog.message),
                "default_prompt": self._redact(dialog.default_prompt), "opened_at": dialog.opened_at,
                "frame_id": dialog.frame_id}

    def recent(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._recent)

    def respond(self, action: str, prompt_text: str | None, dialog_id: str | None) -> dict[str, Any]:
        """`{"ok": True, "dialog"}` or `{"ok": False, "error"}`, in `main`'s words."""
        if action not in ("accept", "dismiss"):
            return {"ok": False, "error": f"action must be 'accept' or 'dismiss', got {action!r}"}
        with self._lock:
            pending = list(self._pending.values())
            if not self.alive():
                return {"ok": False, "error": "supervisor is not active"}
            if not pending:
                return {"ok": False, "error": "no dialog is currently open"}
            if dialog_id:
                dialog = self._pending.get(dialog_id)
                if dialog is None:
                    return {"ok": False, "error": f"dialog_id {dialog_id!r} not found (known: {sorted(self._pending)})"}
            elif len(pending) > 1:
                return {"ok": False, "error": f"{len(pending)} pending dialogs; specify dialog_id. "
                                              f"Candidates: {[d.id for d in pending]}"}
            else:
                dialog = pending[0]
        try:
            self._answer(dialog, action == "accept", prompt_text or "")
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            self._retire(dialog.id, "agent")
        return {"ok": True, "dialog": self.view(dialog)}


_HANDLERS: dict[str, Callable[[Supervisor, dict[str, Any], str | None], None]] = {
    "Target.targetCreated": Supervisor._target_created,
    "Target.targetDestroyed": Supervisor._target_gone,
    "Target.detachedFromTarget": Supervisor._target_gone,
    "Target.attachedToTarget": Supervisor._attached,
    "Page.frameAttached": Supervisor._frame_attached,
    "Page.javascriptDialogOpening": Supervisor._opening,
    "Page.javascriptDialogClosed": Supervisor._closed,
    "Fetch.requestPaused": Supervisor._paused,
}
