"""The ``homeassistant`` gateway platform: Home Assistant's WebSocket ``state_changed`` events in, persistent
notifications out.

An adapter of the ``hermes_plugin.platform.Adapter`` contract, which only translates: ``connect`` opens the
WebSocket, authenticates with ``HASS_TOKEN`` and subscribes to ``state_changed`` (a refused token is
``Fatal``); ``listen`` turns each event that passes the filters into an ``Inbound`` and awaits the sink;
``send`` posts one ``persistent_notification.create`` over REST (not the WebSocket, so it never races the
listener). The gateway owns reconnecting (with backoff), chunking, retries and dedupe; a lost socket is
simply raised.

Filters, as before: ``ignore_entities`` first, then ``watch_domains`` / ``watch_entities`` (else
``watch_all``; closed by default), then a per-entity cooldown (``cooldown_seconds``, 30). Each is read from
the platform's block of config.yaml (``platforms.homeassistant.<key>`` or ``.extra.<key>``, where the
previous plugin read them), else from the plugin setting of the same name.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from hermes_plugin.platform import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Command,
    Fatal,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    PlatformSetup,
    ReplyTarget,
    Sender,
    SendResult,
    Sink,
)

from .client import DEFAULT_URL, HttpError, Instance, request, url_scheme_problem, websocket_url

if TYPE_CHECKING:
    import logging

    from websockets.asyncio.client import ClientConnection

PLATFORM = "homeassistant"
# Title of the persistent notification outbound replies are posted as.
NOTIFICATION_TITLE = "Hermes Agent"
MAX_MESSAGE_LENGTH = 4096
EVENTS_CHAT = ChatRef(PLATFORM, "ha_events", ChatType.CHANNEL, name="Home Assistant Events")
HOME_ASSISTANT = Sender("homeassistant", "Home Assistant")
# One notification per reply: with a fixed notification_id a second part would replace the first, so a
# reply longer than one notification is cut (with the gateway's notice), as the previous plugin cut it.
CAPS = AdapterCaps(max_len=MAX_MESSAGE_LENGTH, max_parts=1)

_HANDSHAKE_TIMEOUT = 30.0
_DEFAULT_COOLDOWN = 30
_DEFAULT_HEARTBEAT = 30.0

# domain -> description template; see ``format_state_change`` for the fields.
_TURNED = "[Home Assistant] {name}: turned {on_off}"
_DOMAIN_TEMPLATES = {
    "climate": (
        "[Home Assistant] {name}: HVAC mode changed from "
        "'{old}' to '{new}' (current: {temp}, target: {target})"
    ),
    "sensor": "[Home Assistant] {name}: changed from {old}{unit} to {new}{unit}",
    "binary_sensor": "[Home Assistant] {name}: {new_trig} (was {old_trig})",
    "light": _TURNED,
    "switch": _TURNED,
    "fan": _TURNED,
    "alarm_control_panel": "[Home Assistant] {name}: alarm state changed from '{old}' to '{new}'",
}
_DEFAULT_TEMPLATE = "[Home Assistant] {name} ({entity_id}): changed from '{old}' to '{new}'"
_TRIGGERED = ("cleared", "triggered")  # binary_sensor wording, indexed by ``state == "on"``


def _domain_of(entity_id: str) -> str:
    return entity_id.split(".")[0] if "." in entity_id else ""


def format_state_change(entity_id: str, old_state: Mapping[str, Any] | None,
                        new_state: Mapping[str, Any] | None) -> str | None:
    """A state_changed event as the text the agent reads, or None when it is not worth a turn."""
    if not new_state:
        return None
    old_val = old_state.get("state", "unknown") if old_state else "unknown"
    new_val = new_state.get("state", "unknown")
    attrs = new_state.get("attributes", {})
    domain = _domain_of(entity_id)
    if old_val == new_val:
        # Only setpoint changes are actionable attribute-only climate events; the measured
        # current_temperature drifts constantly and would wake the agent on every reading.
        if domain == "climate" and new_val not in {"unknown", "unavailable"}:
            old_attrs = (old_state or {}).get("attributes", {})
            changes = [
                f"{key}: {old_attrs.get(key, '?')} -> {attrs.get(key, '?')}"
                for key in ("temperature", "target_temp_low", "target_temp_high")
                if old_attrs.get(key) != attrs.get(key)
            ]
            if changes:
                return (f"[Home Assistant] {attrs.get('friendly_name', entity_id)}: "
                        f"temperature changed ({'; '.join(changes)}; HVAC mode: '{new_val}')")
        return None
    template = _DOMAIN_TEMPLATES.get(domain, _DEFAULT_TEMPLATE)
    if domain in {"switch", "light", "fan", "binary_sensor"} and (
            old_val not in {"on", "off"} or new_val not in {"on", "off"}):
        template = _DEFAULT_TEMPLATE
    return template.format(
        name=attrs.get("friendly_name", entity_id), entity_id=entity_id, old=old_val, new=new_val,
        temp=attrs.get("current_temperature", "?"), target=attrs.get("temperature", "?"),
        unit=attrs.get("unit_of_measurement", ""), on_off="on" if new_val == "on" else "off",
        new_trig=_TRIGGERED[new_val == "on"], old_trig=_TRIGGERED[old_val == "on"])


def _cooldown(raw: Any) -> int:
    """Seconds; a bad value falls back to 30 (it must not stop the platform), a negative one to no delay."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return _DEFAULT_COOLDOWN
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError, OverflowError):
        return _DEFAULT_COOLDOWN


def _heartbeat(raw: Any) -> float | None:
    """The ping interval, or None when 0 turns it off; a non-numeric value falls back to 30."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return _DEFAULT_HEARTBEAT
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return _DEFAULT_HEARTBEAT
    return value if value > 0 else None


def _ids(entries: Any, what: str, log: logging.Logger, dropped: set[str]) -> set[str]:
    """A watch list: plain strings, or the single-key dict form whose options (``deliver``, ``deliver_mode``)
    are not offered any more (their names are collected in *dropped*)."""
    out: set[str] = set()
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, str):
            out.add(entry)
        elif isinstance(entry, dict) and len(entry) == 1 and isinstance(next(iter(entry)), str):
            key, options = next(iter(entry.items()))
            out.add(key)
            if isinstance(options, dict):
                dropped.update(k for k in options if k in ("deliver", "deliver_mode"))
        else:
            log.warning("[homeassistant] Malformed %s entry: %s, skipping", what, entry)
    return out


def _when(time_fired: Any, fallback: float) -> float:
    """The event's own timestamp (``time_fired``) as epoch seconds; the arrival time when it has none."""
    if isinstance(time_fired, str):
        with contextlib.suppress(ValueError):
            return datetime.fromisoformat(time_fired).timestamp()
    return fallback


class HomeAssistantAdapter:
    """One connection to one Home Assistant instance."""

    caps = CAPS

    def __init__(self, instance: Instance, options: Mapping[str, Any], log: logging.Logger) -> None:
        self.instance = instance
        self.log = log
        dropped: set[str] = set()
        self.watch_domains = _ids(options.get("watch_domains"), "watch_domains", log, dropped)
        self.watch_entities = _ids(options.get("watch_entities"), "watch_entities", log, dropped)
        self.ignore_entities = {str(e) for e in options.get("ignore_entities") or () if isinstance(e, str)}
        self.watch_all = bool(options.get("watch_all"))
        self.cooldown = _cooldown(options.get("cooldown_seconds"))
        self.heartbeat = _heartbeat(options.get("ws_heartbeat_seconds"))
        notification_id = options.get("notification_id")
        # An explicit empty value keeps HA's default: a new notification per reply.
        self.notification_id = "hermes_agent" if notification_id is None else str(notification_id)
        dropped.update(k for k in ("deliver", "default_deliver", "deliver_mode") if options.get(k))
        self.dropped = sorted(dropped)
        self.last_event: dict[str, float] = {}   # entity_id -> when its last event was forwarded
        self._ws: ClientConnection | None = None
        self._closing = False
        self._next_id = 0

    # --- in ----------------------------------------------------------------------------------------

    async def connect(self) -> Identity:
        if problem := url_scheme_problem(self.instance.url):
            raise Fatal(problem)   # only a config edit fixes it
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus

        self._closing = False
        try:
            ws = await connect(websocket_url(self.instance.url), proxy=None, max_size=None,
                               ping_interval=self.heartbeat, ping_timeout=self.heartbeat,
                               open_timeout=_HANDSHAKE_TIMEOUT)
        except InvalidStatus as refused:
            status = refused.response.status_code
            raise ConnectionError(f"Home Assistant refused the WebSocket (HTTP {status})") from None
        except OSError as error:
            raise ConnectionError(f"Home Assistant is unreachable at {self.instance.url}: {error}") from None
        try:
            async with asyncio.timeout(_HANDSHAKE_TIMEOUT):
                version = await self._handshake(ws)
        except BaseException:
            await ws.close()
            raise
        self._ws = ws
        if not (self.watch_domains or self.watch_entities or self.watch_all):
            self.log.warning(
                "[homeassistant] No watch_domains, watch_entities, or watch_all configured. "
                "All state_changed events will be dropped. Configure filters in "
                "your HA platform config to receive events.")
        if self.dropped:
            self.log.warning(
                "[homeassistant] %s: cross-platform delivery is not offered under plugin API 1; events are "
                "answered as Home Assistant notifications", ", ".join(self.dropped))
        self.log.info("[homeassistant] Connected to %s", self.instance.url)
        return Identity(self.instance.url, f"Home Assistant {version}".strip())

    async def _handshake(self, ws: ClientConnection) -> str:
        """auth_required -> auth -> auth_ok -> subscribe_events(state_changed) -> result. Returns HA's version."""
        msg = json.loads(await ws.recv())
        if msg.get("type") != "auth_required":
            raise ConnectionError(f"Expected auth_required, got: {msg.get('type')}")
        await ws.send(json.dumps({"type": "auth", "access_token": self.instance.token}))
        msg = json.loads(await ws.recv())
        if msg.get("type") == "auth_invalid":
            raise Fatal(f"Home Assistant rejected HASS_TOKEN ({msg.get('message') or 'auth_invalid'}): create a "
                        "Long-Lived Access Token in your Home Assistant profile and set HASS_TOKEN")
        if msg.get("type") != "auth_ok":
            raise ConnectionError(f"Auth failed: {msg}")
        version = str(msg.get("ha_version") or "")
        self._next_id += 1
        await ws.send(json.dumps({"id": self._next_id, "type": "subscribe_events", "event_type": "state_changed"}))
        msg = json.loads(await ws.recv())
        if not msg.get("success"):
            raise ConnectionError(f"Failed to subscribe to events: {msg}")
        return version

    async def listen(self, sink: Sink) -> None:
        from websockets.exceptions import ConnectionClosed

        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected")
        try:
            async for raw in ws:
                try:
                    data = json.loads(raw)
                except ValueError:
                    self.log.debug("Invalid JSON from HA WS: %s", str(raw)[:200])
                    continue
                if isinstance(data, dict) and data.get("type") == "event":
                    inbound = self.inbound(data.get("event") or {})
                    if inbound is not None:
                        await sink(inbound)
        except ConnectionClosed as closed:
            if not self._closing:
                raise ConnectionError(f"Home Assistant closed the WebSocket ({closed})") from None
        if not self._closing:
            raise ConnectionError("Home Assistant closed the WebSocket")

    def passes_filters(self, entity_id: str) -> bool:
        """Closed by default: requires watch_domains, watch_entities, or watch_all."""
        if entity_id in self.ignore_entities:
            return False
        if self.watch_domains or self.watch_entities:
            return _domain_of(entity_id) in self.watch_domains or entity_id in self.watch_entities
        return self.watch_all

    def inbound(self, event: Mapping[str, Any], now: float | None = None) -> Inbound | None:
        """One state_changed event as the message the agent gets, or None when a filter or the cooldown drops it."""
        data = event.get("data") or {}
        entity_id = str(data.get("entity_id") or "")
        if not entity_id or not self.passes_filters(entity_id):
            return None
        now = time.time() if now is None else now
        if now - self.last_event.get(entity_id, 0) < self.cooldown:
            return None
        text = format_state_change(entity_id, data.get("old_state") or {}, data.get("new_state") or {})
        if not text:
            return None
        self.last_event[entity_id] = now
        fired = event.get("time_fired")
        # time_fired (microsecond ISO) keeps two changes within one second distinct; an event without it
        # falls back to the receive time.
        return Inbound(chat=EVENTS_CHAT, sender=HOME_ASSISTANT, message_id=f"ha_{entity_id}_{fired or f'{now:.6f}'}",
                       text=text, at=_when(fired, now))

    # --- out ---------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text   # persistent notifications render Markdown

    async def send(self, out: Outbound) -> SendResult:
        """``persistent_notification.create`` titled "Hermes Agent"; one call, never retried."""
        payload = {"title": NOTIFICATION_TITLE, "message": out.text[:MAX_MESSAGE_LENGTH]}
        if self.notification_id:
            payload["notification_id"] = self.notification_id
        try:
            await asyncio.to_thread(request, self.instance, "POST", "/api/services/persistent_notification/create",
                                    10, payload)
        except HttpError as error:
            return SendResult.refused(f"HTTP {error.status}: {error.message}")
        except TimeoutError:
            return SendResult.unknown("Timeout sending notification to HA")
        except OSError as error:
            return SendResult.refused(str(error))
        return SendResult.ok(uuid.uuid4().hex[:12])

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Home Assistant shows no drafts")

    async def edit(self, message_id: str, out: Outbound) -> SendResult:
        return SendResult.refused("Home Assistant notifications are not edited")

    async def delete(self, chat: ChatRef, message_id: str) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: str, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise ValueError("Home Assistant events carry no files")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("Home Assistant cannot look a notification up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closing = True
        ws, self._ws = self._ws, None
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()


_OPTIONS = ("watch_domains", "watch_entities", "ignore_entities", "watch_all", "cooldown_seconds",
            "ws_heartbeat_seconds", "notification_id")


def create(setup: PlatformSetup) -> HomeAssistantAdapter:
    """The `[[platform]]` factory: called by the gateway when the platform is configured (no I/O here)."""
    plugin = setup.plugin
    settings = plugin.settings
    token = (setup.token or setup.env("HASS_TOKEN") or plugin.secret("HASS_TOKEN") or "").strip()
    if not token:
        raise Fatal("Home Assistant needs HASS_TOKEN (a Long-Lived Access Token from your Home Assistant profile)")
    url = str(setup.extra.get("url") or settings.get("url") or DEFAULT_URL).strip().rstrip("/")
    # The platform block (where the previous plugin read these) wins over the plugin setting.
    options: dict[str, Any] = {key: setup.extra[key] if key in setup.extra else settings.get(key) for key in _OPTIONS}
    options.update({key: setup.extra[key] for key in ("deliver", "default_deliver", "deliver_mode")
                    if key in setup.extra})
    return HomeAssistantAdapter(Instance(url, token), options, plugin.log)
