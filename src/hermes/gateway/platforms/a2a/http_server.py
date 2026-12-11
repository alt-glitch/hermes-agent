"""The A2A server's HTTP side: routes, the checks every request passes, JSON-RPC and SSE answers.

Runs on the server's own threads (`main` served A2A the same way); the adapter holds all state.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler
from typing import TYPE_CHECKING, Any

from hermes.gateway.platforms.a2a import guard as guard
from hermes.gateway.platforms.a2a import wire as wire

if TYPE_CHECKING:
    from hermes.gateway.platforms.a2a import A2AAdapter
    from hermes.gateway.platforms.a2a.task_store import Task

log = logging.getLogger("hermes.gateway.platforms.a2a")


METHODS = {name: handler for handler, *names in (
    ("send", "SendMessage", "message/send"), ("stream", "SendStreamingMessage", "message/stream"),
    ("get", "GetTask", "tasks/get"), ("list", "ListTasks", "tasks/list"), ("cancel", "CancelTask", "tasks/cancel"),
    ("subscribe", "SubscribeToTask", "tasks/subscribe"),
    ("push_set", "CreateTaskPushNotificationConfig", "tasks/pushNotificationConfig/create",
     "tasks/pushNotificationConfig/set", "tasks/pushNotification/set"),
    ("push_get", "GetTaskPushNotificationConfig", "tasks/pushNotificationConfig/get"),
    ("push_list", "ListTaskPushNotificationConfigs", "tasks/pushNotificationConfig/list"),
    ("push_delete", "DeleteTaskPushNotificationConfig", "tasks/pushNotificationConfig/delete"),
) for name in names}


def _int(value: object, default: int) -> int:
    if not isinstance(value, int | str) or isinstance(value, bool):
        return default
    try:
        return int(value)
    except ValueError:
        return default


class Handler(BaseHTTPRequestHandler):
    adapter: A2AAdapter
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("A2A http: " + format, *args)

    def parse_request(self) -> bool:
        """Without a token, only a loopback `Host` (no DNS rebinding) from our own OS user."""
        if not super().parse_request():
            return False
        gate = self.adapter.guard
        if gate.open_locally and not gate.host_allowed(self.headers.get("Host")):
            self._answer(403, wire.error(None, wire.UNAUTHORIZED, "Host must be a loopback name or the A2A_PUBLIC_URL "
                                                                  "host (no A2A token configured)"))
            return False
        client, server = self._pair(self.client_address), self._pair(self.server.server_address)
        if gate.open_locally and (refusal := guard.other_user_refusal(client, server)):
            self._answer(403, wire.error(None, wire.UNAUTHORIZED, refusal))
            return False
        return True

    @staticmethod
    def _pair(address: Any) -> tuple[str, int]:
        return (str(address[0]), int(address[1])) if isinstance(address, tuple) and len(address) >= 2 else ("", 0)

    def _answer(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _address(self) -> str:
        ip = self._pair(self.client_address)[0]
        return ip.removeprefix("::ffff:") if ip.startswith("::ffff:") and "." in ip else ip

    def _base(self) -> str:
        if self.adapter.guard.public_url:
            return self.adapter.guard.public_url
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
        scheme = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        if host:
            return f"{scheme}://{host}/"
        bound = self.adapter.guard.bind_host()
        return f"http://{f'[{bound}]' if ':' in bound else bound}:{self.adapter.config.port}/"

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        adapter = self.adapter
        if path in ("/.well-known/agent.json", "/.well-known/agent-card.json"):
            return self._answer(200, adapter.card(self._base()))
        if path == "/metrics":
            return self._answer(200, dict(adapter.metrics))
        if path not in ("/", "/health"):
            return self._answer(404, {"error": "not found"})
        payload: dict[str, Any] = {"status": "ok", "agent": adapter.config.name}
        if adapter.guard.authenticate(self.headers.get("Authorization"), self._address()) is not None:
            payload["served_agents"] = [{"slug": "default", "name": adapter.config.name, "url": self._base(),
                                         "tenant": None, "profile": "default", "local": True}]
        return self._answer(200, payload)

    def do_POST(self) -> None:
        adapter = self.adapter
        peer = adapter.guard.authenticate(self.headers.get("Authorization"), self._address())
        if peer is None:
            return self._answer(401, wire.error(None, wire.UNAUTHORIZED, "unauthorized"))
        headers = {k.lower(): v for k, v in self.headers.items()}
        if adapter.guard.open_locally and (refusal := guard.browser_refusal(headers)):
            return self._answer(403, wire.error(None, wire.UNAUTHORIZED, refusal))
        length = _int(self.headers.get("Content-Length"), 0)
        if length > 1_048_576:
            return self._answer(413, wire.error(None, wire.PARSE, "payload too large"))
        try:
            request = json.loads(self.rfile.read(length) if length else b"{}")
        except ValueError:
            return self._answer(400, wire.error(None, wire.PARSE, "parse error"))
        if not isinstance(request, dict):
            return self._answer(400, wire.error(None, wire.INVALID, "JSON-RPC request must be an object"))
        self._call(request, peer)

    def _call(self, request: dict[str, Any], peer: str) -> None:
        adapter = self.adapter
        req_id, method = request.get("id"), str(request.get("method", ""))
        params = request["params"] if request.get("params") is not None else {}
        version = (self.headers.get("A2A-Version") or "").strip()
        if not isinstance(params, dict):
            return self._answer(200, wire.error(req_id, wire.INVALID, "params must be an object"))
        if version and version not in ("1.0", "1.0.0"):
            return self._answer(200, wire.error(req_id, wire.INVALID, f"unsupported A2A-Version: {version}"))
        if not adapter.limiter.allow(peer):
            adapter.metrics["rate_limit_triggers"] += 1
            return self._answer(429, wire.error(req_id, wire.RATE_LIMITED, "rate limit exceeded"))
        if not adapter.guard.trusts(peer):
            return self._answer(403, wire.error(req_id, wire.UNTRUSTED, f"peer '{peer}' not trusted"))
        handler = METHODS.get(method)
        if handler is None:
            return self._answer(200, wire.error(req_id, wire.NO_METHOD, f"method not found: {method}"))
        getattr(self, f"_rpc_{handler}")(req_id, params, peer, method in ("SendMessage",))

    # --- methods ---------------------------------------------------------------------------------

    def _rpc_send(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        task, answer = self.adapter.admit(params, peer)
        state, text = (task.state, task.reply) if answer is None else self.adapter.wait(task, answer)
        found = wire.task(task.id, task.context, state, text)
        self._answer(200, wire.ok(req_id, {"task": found} if v1 else found))

    def _sse_open(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

    def _write(self, data: bytes) -> None:
        self.wfile.write(data)
        self.wfile.flush()

    def _rpc_stream(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        self.adapter.metrics["streams_started"] += 1
        self._sse_open()
        task, answer = self.adapter.admit(params, peer)
        try:
            if answer is None:
                self._write(wire.terminal_events(task.id, task.context, task.state, task.reply, req_id))
                return
            self._write(wire.sse({"task": wire.task(task.id, task.context, wire.SUBMITTED)}, req_id))
            self._write(wire.sse(wire.status_update(task.id, task.context, wire.WORKING), req_id))
            state, text = self.adapter.wait(task, answer, keepalive=lambda: self._write(b": keepalive\n\n"))
            self._write(wire.terminal_events(task.id, task.context, state, text, req_id))
        except OSError:
            if answer is not None and not answer.done():
                self.adapter.finish(task, wire.FAILED, "[client disconnected]")

    def _find(self, req_id: Any, params: dict[str, Any], peer: str) -> Task | None:
        task_id = str(params.get("taskId") or params.get("id") or "")
        found = self.adapter.tasks.get(task_id, self.adapter.guard.owner(peer))
        if found is None:
            self._answer(200, wire.error(req_id, wire.NOT_FOUND, f"task not found: {task_id}"))
        return found

    def _rpc_get(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        if (found := self._find(req_id, params, peer)) is not None:
            self._answer(200, wire.ok(req_id, found.wire()))

    def _rpc_list(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        size = _int(params.get("pageSize") or 50, 50)
        found, following, total = self.adapter.tasks.page(
            self.adapter.guard.owner(peer), str(params.get("contextId") or ""),
            str(params.get("status") or params.get("state") or ""), size, max(0, _int(params.get("pageToken"), 0)))
        artifacts = bool(params.get("includeArtifacts", False))
        self._answer(200, wire.ok(req_id, {"tasks": [t.wire(artifacts=artifacts) for t in found],
                                           "nextPageToken": str(following) if following else "",
                                           "pageSize": max(1, min(size, 100)), "totalSize": total}))

    def _rpc_cancel(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        found = self._find(req_id, params, peer)
        if found is None:
            return
        if found.state in wire.TERMINAL:
            return self._answer(200, wire.error(req_id, wire.NOT_CANCELABLE, f"task {found.id} already {found.state}"))
        self.adapter.cancel(found)
        latest = self.adapter.tasks.get(found.id, found.owner) or found
        self._answer(200, wire.ok(req_id, latest.wire()))

    def _rpc_subscribe(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        found = self._find(req_id, params, peer)
        if found is None:
            return
        watcher: Future[tuple[str, str]] | None = self.adapter.tasks.watch(found.id, found.owner)
        self._sse_open()
        try:
            if watcher is None:
                self._write(b": done\n\n")
                return
            state, text = found.state, found.reply
            while True:
                try:
                    state, text = watcher.result(timeout=5.0)
                    break
                except TimeoutError:
                    self._write(b": keepalive\n\n")
            self._write(wire.terminal_events(found.id, found.context, state, text, req_id))
        except OSError:
            log.debug("A2A: subscribe client disconnected")

    def _rpc_push_set(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        task_id = str(params.get("taskId") or "")
        url = str((params.get("pushNotificationConfig") or params.get("config") or {}).get("url") or "")
        if not task_id or not url:
            return self._answer(200, wire.error(req_id, wire.INVALID, "taskId and pushNotificationConfig.url required"))
        stored = self.adapter.tasks.set_push(task_id, self.adapter.guard.owner(peer), url)
        self._answer(200, wire.ok(req_id, stored.push_view()) if stored is not None
                     else wire.error(req_id, wire.NOT_FOUND, f"task not found: {task_id}"))

    def _push_of(self, req_id: Any, params: dict[str, Any], peer: str) -> Task | None:
        task_id = str(params.get("taskId") or "")
        if not task_id:
            self._answer(200, wire.error(req_id, wire.INVALID, "taskId required"))
            return None
        found = self.adapter.tasks.get(task_id, self.adapter.guard.owner(peer))
        wanted = str(params.get("id") or params.get("configId") or "")
        if found is None or not found.push_url or (wanted and wanted != found.push_id):
            self._answer(200, wire.error(req_id, wire.NOT_FOUND, f"push config not found for task: {task_id}"))
            return None
        return found

    def _rpc_push_get(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        if (found := self._push_of(req_id, params, peer)) is not None:
            self._answer(200, wire.ok(req_id, found.push_view()))

    def _rpc_push_list(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        task_id = str(params.get("taskId") or "")
        if not task_id:
            return self._answer(200, wire.error(req_id, wire.INVALID, "taskId required"))
        found = self.adapter.tasks.get(task_id, self.adapter.guard.owner(peer))
        configs = [found.push_view()] if found is not None and found.push_url else []
        self._answer(200, wire.ok(req_id, {"configs": configs, "nextPageToken": ""}))

    def _rpc_push_delete(self, req_id: Any, params: dict[str, Any], peer: str, v1: bool) -> None:
        if (found := self._push_of(req_id, params, peer)) is not None:
            self.adapter.tasks.update(found.id, push_url="", push_id="")
            self._answer(200, wire.ok(req_id, {"deleted": True}))

