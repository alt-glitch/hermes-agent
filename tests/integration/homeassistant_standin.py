"""A local stand-in for a Home Assistant instance: the REST API the tools and the platform call, and the
WebSocket API on the same port (`/api/websocket`), as Home Assistant serves them.

Shapes follow Home Assistant's REST and WebSocket API documentation: every REST call needs
`Authorization: Bearer <token>` (401 otherwise); `GET /api/states`, `GET /api/states/<id>` (404
`{"message": "Entity not found."}`), `GET /api/services`, `GET /api/config`, `POST /api/services/<domain>/
<service>` answering the states it changed. The WebSocket sends `auth_required`, takes `auth` (then
`auth_ok`, or `auth_invalid` and a close), answers `subscribe_events` with a `result` and then carries
`state_changed` events with that id, and answers the three `config/*_registry/list` commands. A change of
state (by a service call or `set_state`) is pushed to every subscriber, as Home Assistant does.
"""
from __future__ import annotations

import copy
import json
import re
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from websockets.http11 import Request
from websockets.server import ServerProtocol
from websockets.sync.server import ServerConnection

VERSION = "2026.12.0"


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _state(entity_id: str, state: str, **attributes: Any) -> dict[str, Any]:
    at = "2026-12-01T18:30:00.123456+00:00"
    return {"entity_id": entity_id, "state": state, "attributes": attributes, "last_changed": at,
            "last_updated": at, "context": {"id": "01J0000000000000000000000", "parent_id": None, "user_id": None}}


def entities() -> dict[str, dict[str, Any]]:
    found = [
        _state("light.kitchen", "off", friendly_name="Kitchen Light", supported_color_modes=["brightness"]),
        _state("light.ceiling", "off", friendly_name="Ceiling"),   # in the Kitchen only by the area registry
        _state("switch.porch", "on", friendly_name="Porch Switch"),
        _state("sensor.office_temp", "21.5", friendly_name="Office Temperature", unit_of_measurement="°C"),
        _state("climate.office", "heat", friendly_name="Office", current_temperature=21.5, temperature=22),
        _state("office_thermostat.0_valve", "37", friendly_name="Zombie valve"),
        _state("lock.front_door", "locked", friendly_name="Front Door"),
        _state("automation.morning", "on", friendly_name="Morning", last_triggered="2026-12-01T05:00:00+00:00"),
    ]
    return {s["entity_id"]: s for s in found}


SERVICES = [
    {"domain": "light", "services": {
        "turn_on": {"name": "Turn on", "description": "Turn on one or more lights.",
                    "fields": {"brightness": {"description": "Number indicating brightness."},
                               "color_name": {"description": "A human-readable color name."}}},
        "turn_off": {"name": "Turn off", "description": "Turn off one or more lights.", "fields": {}},
        "toggle": {"name": "Toggle", "description": "Toggle one or more lights.", "fields": {}}}},
    {"domain": "switch", "services": {
        "turn_on": {"name": "Turn on", "description": "Turn a switch on.", "fields": {}},
        "turn_off": {"name": "Turn off", "description": "Turn a switch off.", "fields": {}}}},
    {"domain": "persistent_notification", "services": {
        "create": {"name": "Create", "description": "Shows a notification on the notifications panel.",
                   "fields": {"message": {"description": "Message body of the notification."},
                              "title": {"description": "Optional title of the notification."}}}}},
]
AREAS = [{"area_id": "kitchen", "name": "Kitchen"}, {"area_id": "office", "name": "Office"}]
DEVICES = [{"id": "dev-hue", "name": "Hue Bridge", "name_by_user": None, "area_id": "kitchen"}]
ENTITY_REGISTRY = [{"entity_id": "light.ceiling", "device_id": "dev-hue", "area_id": None},
                   {"entity_id": "light.kitchen", "device_id": None, "area_id": "kitchen"},
                   {"entity_id": "climate.office", "device_id": None, "area_id": "office"}]
_ON_OFF = {"turn_on": "on", "turn_off": "off"}


class StandIn:
    def __init__(self, token: str) -> None:
        self.token = token
        self.lock = threading.Condition()
        self.states = entities()
        self.calls: list[tuple[str, str, Any]] = []
        self.notifications: list[dict[str, Any]] = []
        self.ws_messages: list[dict[str, Any]] = []
        self.auth_failures = 0
        self._subscribers: list[tuple[ServerConnection, int]] = []
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.http.daemon_threads = True
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.http.server_address[1]}"

    def close(self) -> None:
        with self.lock:
            subscribers = list(self._subscribers)
        for conn, _ in subscribers:
            conn.close()
        self.http.shutdown()
        self.http.server_close()

    # --- what a test does ---------------------------------------------------------------------

    def set_state(self, entity_id: str, state: str, **attributes: Any) -> None:
        """Change an entity as a device would; subscribers get a `state_changed` event."""
        with self.lock:
            old = self.states.get(entity_id)
            new = copy.deepcopy(old) if old else _state(entity_id, state)
            new["state"] = state
            new["attributes"].update(attributes)
            new["last_changed"] = new["last_updated"] = _now()
            self.states[entity_id] = new
        self._push(entity_id, old, new)

    def subscribed(self) -> bool:
        with self.lock:
            return bool(self._subscribers)

    def called(self, method: str, pattern: str) -> list[Any]:
        with self.lock:
            return [body for m, path, body in self.calls if m == method and re.fullmatch(pattern, path)]

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; calls: {[c[:2] for c in self.calls][-30:]}")
                self.lock.wait(min(remaining, 0.1))

    # --- the WebSocket API --------------------------------------------------------------------

    def _push(self, entity_id: str, old: dict[str, Any] | None, new: dict[str, Any]) -> None:
        with self.lock:
            subscribers = list(self._subscribers)
        for conn, sub in subscribers:
            event = {"event_type": "state_changed", "data": {"entity_id": entity_id, "old_state": old,
                                                             "new_state": new},
                     "origin": "LOCAL", "time_fired": _now(), "context": new["context"]}
            try:
                conn.send(json.dumps({"id": sub, "type": "event", "event": event}))
            except Exception:
                continue

    def _socket(self, conn: ServerConnection) -> None:
        conn.send(json.dumps({"type": "auth_required", "ha_version": VERSION}))
        try:
            auth = json.loads(conn.recv(timeout=10))
            if auth.get("type") != "auth" or auth.get("access_token") != self.token:
                with self.lock:
                    self.auth_failures += 1
                    self.lock.notify_all()
                conn.send(json.dumps({"type": "auth_invalid", "message": "Invalid access token or password"}))
                conn.close()
                return
            conn.send(json.dumps({"type": "auth_ok", "ha_version": VERSION}))
            for raw in conn:
                message = json.loads(raw)
                with self.lock:
                    self.ws_messages.append(message)
                    self.lock.notify_all()
                ident, kind = message.get("id"), message.get("type")
                result: Any = None
                if kind == "subscribe_events":
                    with self.lock:
                        self._subscribers.append((conn, ident))
                        self.lock.notify_all()
                elif kind == "config/area_registry/list":
                    result = AREAS
                elif kind == "config/device_registry/list":
                    result = DEVICES
                elif kind == "config/entity_registry/list":
                    result = ENTITY_REGISTRY
                else:
                    conn.send(json.dumps({"id": ident, "type": "result", "success": False,
                                          "error": {"code": "unknown_command", "message": "Unknown command."}}))
                    continue
                conn.send(json.dumps({"id": ident, "type": "result", "success": True, "result": result}))
        except Exception:
            pass
        finally:
            with self.lock:
                self._subscribers = [(c, i) for c, i in self._subscribers if c is not conn]

    # --- the REST API -------------------------------------------------------------------------

    def _rest(self, method: str, path: str, query: str, body: Any, auth: str | None) -> tuple[int, Any]:
        with self.lock:
            self.calls.append((method, path, body))
            self.lock.notify_all()
        if auth != f"Bearer {self.token}":
            return 401, "401: Unauthorized"
        parts = path.strip("/").split("/")
        match method, parts:
            case "GET", ["api"]:
                return 200, {"message": "API running."}
            case "GET", ["api", "config"]:
                return 200, {"location_name": "Home", "time_zone": "Europe/Berlin", "version": VERSION}
            case "GET", ["api", "states"]:
                with self.lock:
                    return 200, list(self.states.values())
            case "GET", ["api", "states", entity_id]:
                with self.lock:
                    found = self.states.get(entity_id)
                return (200, found) if found else (404, {"message": "Entity not found."})
            case "GET", ["api", "services"]:
                return 200, SERVICES
            case "POST", ["api", "services", domain, service]:
                return self._service(domain, service, body or {})
        return 404, {"message": f"not found: {method} {path}"}

    def _service(self, domain: str, service: str, data: dict[str, Any]) -> tuple[int, Any]:
        if domain == "persistent_notification" and service == "create":
            with self.lock:
                self.notifications.append(data)
                self.lock.notify_all()
            return 200, []
        known = {d["domain"]: d["services"] for d in SERVICES}
        if service not in known.get(domain, {}):
            return 400, {"message": f"Service {domain}.{service} not found."}
        changed = []
        targets = data.get("entity_id") or []
        for entity_id in [targets] if isinstance(targets, str) else targets:
            with self.lock:
                old = self.states.get(entity_id)
            if old is None or not entity_id.startswith(f"{domain}."):
                continue
            new_state = _ON_OFF.get(service) or ("off" if old["state"] == "on" else "on")
            extra = {k: v for k, v in data.items() if k != "entity_id"}
            if new_state == old["state"] and not extra:
                continue
            self.set_state(entity_id, new_state, **extra)
            with self.lock:
                changed.append(self.states[entity_id])
        return 200, changed

    def _upgrade(self, handler: BaseHTTPRequestHandler) -> None:
        """Answer the WebSocket handshake on the HTTP connection and serve the socket on it."""
        protocol = ServerProtocol(max_size=None)
        # The HTTP server already read the request; hand the same bytes to the protocol so its parser moves on
        # to frames.
        head = [f"{handler.command} {handler.path} {handler.request_version}",
                *(f"{key}: {value}" for key, value in handler.headers.items())]
        protocol.receive_data("".join(f"{line}\r\n" for line in head).encode("latin-1") + b"\r\n")
        request = protocol.events_received()[0]
        assert isinstance(request, Request)
        response = protocol.accept(request)
        protocol.send_response(response)
        answer = b"".join(protocol.data_to_send())
        handler.close_connection = True
        if response.status_code != 101:
            handler.connection.sendall(answer)
            return
        # The connection takes the handshake as done (it would read the first event as the request), and only
        # then is the client told so: it sends nothing before the 101.
        conn = ServerConnection(handler.connection, protocol, ping_interval=None)
        conn.request = request
        handler.connection.sendall(answer)
        self._socket(conn)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/api/websocket" and self.headers.get("Upgrade", "").lower() == "websocket":
                    standin._upgrade(self)
                    return
                self._any()

            def do_POST(self) -> None:
                self._any()

            def _any(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                path, _, query = self.path.partition("?")
                status, answer = standin._rest(self.command, path, query, json.loads(raw) if raw else None,
                                               self.headers.get("Authorization"))
                data = answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/plain" if isinstance(answer, str) else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler
