"""The four Home Assistant tools: ``ha_list_entities``, ``ha_get_state``, ``ha_list_services``,
``ha_call_service`` (toolset ``homeassistant``; names and schemas are declared in ``plugin.toml``).

Each handler is ``(args, call) -> result``: a dict becomes the JSON the model reads, and ``ToolError(text)``
becomes ``{"error": text}``, the same shapes the previous plugin answered. Configuration comes from the
plugin's settings (``url``, ``entity_allowlist``, ``entity_denylist``, ``max_entities``, ``timezone``, each
falling back to the ``HASS_*`` variable the previous plugin read) and the ``HASS_TOKEN`` secret.

Optional operator configuration (all opt-in; unset preserves plain behaviour): the allow/deny lists restrict
which entities ``ha_list_entities`` may return, ``ha_get_state`` may read and ``ha_call_service`` may control
(see ``_service_call_violation``), and ``max_entities`` caps list results. ``ha_list_entities`` also supports
targeted queries (``name``, ``entity_ids``, ``max``) and resolves areas and devices through the WebSocket
registries, so ``area`` filters work even when an entity's name does not mention its room.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from hermes_plugin import Plugin, ToolCall, ToolError

from .client import DEFAULT_URL, HttpError, Instance, request, url_scheme_problem, websocket_url

_HANDLE: list[Plugin] = []


def setup(plugin: Plugin) -> None:
    """`[plugin] setup`: runs once per profile before anything else of the plugin. `available()` is called
    without arguments, so it reads the handle kept here."""
    _HANDLE[:] = [plugin]


def available() -> bool:
    """The tools are offered only when HASS_TOKEN is set (as before)."""
    return bool(_HANDLE and (_HANDLE[0].secret("HASS_TOKEN") or "").strip())


# ── Configuration, read from the plugin for each call ────────────────────────


@dataclass(frozen=True, slots=True)
class _Config:
    url: str
    token: str
    allow: list[str]
    deny: list[str]
    max_entities: int | None
    timezone: str
    log: logging.Logger = field(compare=False)

    def instance(self) -> Instance:
        """The instance to call; raises ValueError on a URL without a scheme (reported as the call's failure)."""
        if problem := url_scheme_problem(self.url):
            raise ValueError(problem)
        return Instance(self.url, self.token)


def _config(plugin: Plugin) -> _Config:
    settings = plugin.settings
    max_entities = settings.get("max_entities")
    return _Config(
        url=str(settings.get("url") or DEFAULT_URL).strip().rstrip("/"),
        token=(plugin.secret("HASS_TOKEN") or "").strip(),
        allow=_patterns(settings.get("entity_allowlist")),
        deny=_patterns(settings.get("entity_denylist")),
        max_entities=max_entities if isinstance(max_entities, int) and max_entities > 0 else None,
        timezone=str(settings.get("timezone") or "").strip(),
        log=plugin.log)


def _patterns(value: Any) -> list[str]:
    """A list setting (or the comma-separated variable it came from) as trimmed, non-empty patterns."""
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return [p.strip() for item in items for p in str(item).split(",") if p.strip()]


# ── Operator allow/deny lists ────────────────────────────────────────────────


def _entity_matches(entity_id: str, patterns: list[str]) -> bool:
    """True if ``entity_id`` matches any operator pattern.

    Matching is deliberately forgiving so an operator can write ``office_thermostat_*`` and have it cover
    ``office_thermostat.0_external_temperature`` (a real HA entity id whose separator after the device name
    is a dot): exact match; prefix match treating ``.`` and ``_`` as equivalent at the boundary; shell glob.
    """
    for pat in patterns:
        if not pat:
            continue
        if entity_id == pat or fnmatch.fnmatch(entity_id, pat):
            return True
        # A pattern ending in ``*`` or a separator is a family prefix; a bare id like ``climate.office`` is
        # only an exact/glob match, so it does NOT swallow ``climate.office_zombie``.
        if pat[-1] in "*._":
            base = pat.rstrip("*._")
            if base and entity_id.startswith(base) and (
                len(entity_id) == len(base) or entity_id[len(base)] in "._"
            ):
                return True
    return False


def _apply_operator_filters(states: list[dict[str, Any]], allow: list[str], deny: list[str]) -> list[dict[str, Any]]:
    """The allowlist narrows to a whitelist; the denylist is a final veto."""
    if not allow and not deny:
        return states
    out = []
    for s in states:
        entity_id = s.get("entity_id", "")
        if allow and not _entity_matches(entity_id, allow):
            continue
        if deny and _entity_matches(entity_id, deny):
            continue
        out.append(s)
    return out


def _operator_filter_violation(config: _Config, entity_id: str) -> str | None:
    """Why an entity may not be read, or None. Checked before the entity is fetched."""
    if config.deny and _entity_matches(entity_id, config.deny):
        return "excluded by HASS_ENTITY_DENYLIST"
    if config.allow and not _entity_matches(entity_id, config.allow):
        return "not in HASS_ENTITY_ALLOWLIST"
    return None


# Target keys that select entities indirectly: they cannot be checked against entity-id patterns.
_INDIRECT_TARGET_KEYS = ("area_id", "device_id", "floor_id", "label_id")
# Domains whose services act on no entity (they deliver a message).
_NON_ENTITY_DOMAINS = frozenset({"notify", "persistent_notification"})
# Built-in script services; any other ``script.<name>`` service runs the ``script.<name>`` entity itself.
_SCRIPT_BUILTIN_SERVICES = frozenset({"turn_on", "turn_off", "toggle", "reload"})


def _is_entity_key(key: str) -> bool:
    return key in ("entity_id", "entities", "snapshot_entities") or key.endswith(("_entity_id", "_entity_ids"))


def _collect_service_targets(payload: Any, entity_ids: set[str], indirect: set[str]) -> None:
    """Gather the entities a service payload names, recursing into nested dicts."""
    if not isinstance(payload, dict):
        return
    for key, value in payload.items():
        if not isinstance(key, str) or value in (None, "", [], {}):
            continue
        if key in _INDIRECT_TARGET_KEYS:
            indirect.add(key)
        elif _is_entity_key(key):
            # Home Assistant lowercases entity ids before matching, so check them the same way.
            entity_ids.update(
                e.lower() for e in _normalize_id_list(list(value) if isinstance(value, dict) else value))
        elif isinstance(value, dict):
            _collect_service_targets(value, entity_ids, indirect)


def _service_call_violation(config: _Config, domain: str, service: str, payload: Any) -> str | None:
    """Why the operator allow/deny lists refuse this service call, or None.

    With neither list set nothing is checked. Otherwise every entity the payload names (and the script a
    custom ``script.<name>`` service selects) must pass the ha_get_state check; area/device/floor/label
    targets and ``entity_id: all`` are refused; a call naming no entity is refused except for ``notify.*``
    and ``persistent_notification.*``.
    """
    allow, deny = config.allow, config.deny
    if not allow and not deny:
        return None
    hint = ("Call ha_call_service with explicit entity_id values that the operator "
            "allow/deny lists permit, or ask the operator to adjust the lists.")
    entity_ids: set[str] = set()
    indirect: set[str] = set()
    _collect_service_targets(payload, entity_ids, indirect)
    if indirect:
        return (f"{domain}.{service} targets by {', '.join(sorted(indirect))}, which cannot be "
                f"checked against HASS_ENTITY_ALLOWLIST/HASS_ENTITY_DENYLIST. {hint}")
    if "all" in entity_ids:
        return (f"{domain}.{service} with entity_id 'all' would act on every entity, which "
                f"HASS_ENTITY_ALLOWLIST/HASS_ENTITY_DENYLIST do not permit. {hint}")
    entity_ids.discard("none")
    if domain == "script" and service not in _SCRIPT_BUILTIN_SERVICES:
        entity_ids.add(f"script.{service}")
    if not entity_ids:
        if domain in _NON_ENTITY_DOMAINS:
            return None
        return (f"{domain}.{service} names no entity, so it could act on every {domain} "
                f"entity while HASS_ENTITY_ALLOWLIST/HASS_ENTITY_DENYLIST are set. {hint}")
    for eid in sorted(entity_ids):
        if deny:
            hit = next((p for p in deny if _entity_matches(eid, [p])), None)
            if hit:
                return (f"{eid} is excluded by HASS_ENTITY_DENYLIST (pattern {hit!r}); "
                        f"{domain}.{service} refused. {hint}")
        if allow and not _entity_matches(eid, allow):
            return f"{eid} is not in HASS_ENTITY_ALLOWLIST; {domain}.{service} refused. {hint}"
    return None


def _normalize_id_list(value: Any) -> set[str]:
    """A list or a comma/space-delimited string of entity_ids, deduplicated."""
    if value is None:
        return set()
    if isinstance(value, str):
        parts = re.split(r"[,\s]+", value.strip())
    elif isinstance(value, (list, tuple)):
        parts = [str(p).strip() for p in value]
    else:
        parts = [str(value).strip()]
    return {p for p in parts if p}


# Valid HA entity_id (e.g. "light.living_room", "sensor.temperature_1").
_ENTITY_ID_RE = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z0-9_]+$")
# Domain/service names are interpolated into /api/services/{domain}/{service}, so only [a-z0-9_] is
# allowed: anything else enables SSRF via path traversal (domain="../../api/config").
_SERVICE_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# Domains that allow arbitrary code/command execution on the HA host or SSRF on the local network. HA has
# zero service-level access control; all safety lives here.
_BLOCKED_DOMAINS = frozenset({
    "shell_command",    # arbitrary shell commands as root in HA container
    "command_line",     # sensors/switches that execute shell commands
    "python_script",    # sandboxed but can escalate via hass.services.call()
    "pyscript",         # scripting integration with broader access
    "hassio",           # addon control, host shutdown/reboot, stdin to containers
    "rest_command",     # HTTP requests from HA server (SSRF vector)
})


def _api_json(config: _Config, method: str, path: str, timeout: float, payload: Any = None) -> Any:
    return request(config.instance(), method, path, timeout, payload)


# ── ha_list_entities ─────────────────────────────────────────────────────────


def _filter_and_summarize(
    config: _Config,
    states: list[dict[str, Any]],
    domain: str | None = None,
    area: str | None = None,
    entity_ids: Any = None,
    name: str | None = None,
    max_entities: int | None = None,
    entity_area: Mapping[str, str] | None = None,
    entity_device: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Filter raw HA states (operator lists, then caller filters, then the cap), then build the payload."""
    entity_area = entity_area or {}
    entity_device = entity_device or {}
    states = _apply_operator_filters(states, config.allow, config.deny)

    id_filter = _normalize_id_list(entity_ids)
    if id_filter:
        # An explicit entity list is the caller's precise intent: it supersedes the broader filters.
        states = [s for s in states if s.get("entity_id", "") in id_filter]
    else:
        if domain:
            states = [s for s in states if s.get("entity_id", "").startswith(f"{domain}.")]
        if area:
            area_lower = area.lower()

            def _in_area(s: dict[str, Any]) -> bool:
                registered = entity_area.get(s.get("entity_id", ""))
                if registered is not None:
                    return area_lower in registered.lower()
                # No registry area: keep the name/attribute match so nothing disappears.
                attrs = s.get("attributes", {})
                return (area_lower in (attrs.get("friendly_name", "") or "").lower()
                        or area_lower in (attrs.get("area", "") or "").lower())

            states = [s for s in states if _in_area(s)]
        if name:
            name_lower = name.lower()
            states = [
                s for s in states
                if name_lower in (s.get("attributes", {}).get("friendly_name", "") or "").lower()
                or name_lower in (s.get("entity_id", "") or "").lower()]

    # An explicit per-call ``max`` always wins; otherwise the operator's cap; otherwise none.
    explicit = (
        max_entities
        if (isinstance(max_entities, int) and not isinstance(max_entities, bool) and max_entities > 0)
        else None)
    cap = explicit if explicit is not None else config.max_entities
    total = len(states)
    truncated = cap is not None and total > cap
    if cap is not None and truncated:
        states = states[:cap]

    entities = []
    for s in states:
        eid = s["entity_id"]
        item = {"entity_id": eid, "state": s["state"],
                "friendly_name": s.get("attributes", {}).get("friendly_name", "")}
        if eid in entity_area:
            item["area"] = entity_area[eid]
        if eid in entity_device:
            item["device"] = entity_device[eid]
        entities.append(item)

    result: dict[str, Any] = {"count": len(entities), "entities": entities}
    if truncated:
        result["truncated"] = True
        result["truncated_note"] = (
            f"Showing first {cap} of {total} matching entities. "
            "Refine with domain/area/name filters or an explicit entity_ids "
            "list, or pass a larger max.")
    return result


# /api/states does NOT expose area or device; the registries are WebSocket-only. Without them `area`
# filtering degrades to a friendly_name substring match.
_REGISTRY_CACHE: dict[str, Any] = {"ts": 0.0, "entity_area": {}, "entity_device": {}}
_REGISTRY_TTL = 300.0
_REGISTRY_FAILURE_TTL = 60.0  # a failed pull is not retried on every call for this long
_REGISTRY_TIMEOUT_S = 20.0
_REGISTRY_MAX_MSG = 64 * 1024 * 1024  # entity_registry/list on a big install is large


def _pull_registries(instance: Instance, log: logging.Logger) -> tuple[dict[str, str], dict[str, str]] | None:
    """Auth + the three registry lists, under one deadline. None = auth refused (logged, not cached)."""
    from websockets.sync.client import connect

    deadline = time.monotonic() + _REGISTRY_TIMEOUT_S

    def left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return remaining

    ent_area: dict[str, str] = {}
    ent_dev: dict[str, str] = {}
    with connect(websocket_url(instance.url), max_size=_REGISTRY_MAX_MSG, proxy=None, open_timeout=left(),
                 compression=None) as ws:

        def receive() -> dict[str, Any]:
            message = json.loads(ws.recv(timeout=left()))
            return message if isinstance(message, dict) else {}

        receive()  # auth_required
        ws.send(json.dumps({"type": "auth", "access_token": instance.token}))
        auth_reply = receive()
        if auth_reply.get("type") != "auth_ok":
            log.warning("HA registry websocket auth failed (%s); area filter degraded",
                        auth_reply.get("message") or auth_reply.get("type"))
            return None

        def fetch(mid: int, mtype: str) -> list[dict[str, Any]]:
            ws.send(json.dumps({"id": mid, "type": mtype}))
            while True:
                m = receive()
                if m.get("id") == mid and m.get("type") == "result":
                    if not m.get("success", True):
                        raise RuntimeError(f"{mtype} refused: {m.get('error')}")
                    return m.get("result") or []

        areas = {a["area_id"]: a["name"] for a in fetch(1, "config/area_registry/list")}
        devices = {d["id"]: d for d in fetch(2, "config/device_registry/list")}
        for e in fetch(3, "config/entity_registry/list"):
            dev = devices.get(e.get("device_id")) or {}
            aid = e.get("area_id") or dev.get("area_id")
            if aid in areas:
                ent_area[e["entity_id"]] = areas[aid]
            dname = dev.get("name_by_user") or dev.get("name")
            if dname:
                ent_dev[e["entity_id"]] = dname
    return ent_area, ent_dev


def _registry_area_map(config: _Config) -> tuple[Mapping[str, str], Mapping[str, str]]:
    """({entity_id: area_name}, {entity_id: device_name}), cached per instance."""
    instance = config.instance()
    if _REGISTRY_CACHE.get("url") == instance.url:
        if time.time() - _REGISTRY_CACHE.get("failed_at", 0.0) < _REGISTRY_FAILURE_TTL:
            return {}, {}
        if _REGISTRY_CACHE["ts"] and time.time() - _REGISTRY_CACHE["ts"] < _REGISTRY_TTL:
            return _REGISTRY_CACHE["entity_area"], _REGISTRY_CACHE["entity_device"]
    try:
        pulled = _pull_registries(instance, config.log)
    except TimeoutError:
        config.log.warning("HA registry lookup timed out after %ss; area filter degraded", _REGISTRY_TIMEOUT_S)
        pulled = None
    except Exception as exc:
        config.log.warning("HA registry lookup failed (%s: %s); area filter degraded", type(exc).__name__, exc)
        pulled = None
    if pulled is None:
        # Remember the failure briefly so a stalled or refusing HA costs one timeout per window.
        _REGISTRY_CACHE.update({"url": instance.url, "ts": 0.0, "failed_at": time.time(),
                                "entity_area": {}, "entity_device": {}})
        return {}, {}
    ent_area, ent_dev = pulled
    _REGISTRY_CACHE.update({"url": instance.url, "ts": time.time(), "failed_at": 0.0,
                            "entity_area": ent_area, "entity_device": ent_dev})
    return ent_area, ent_dev


def _warm_registry_maps(config: _Config) -> tuple[Mapping[str, str], Mapping[str, str]]:
    """Area/device maps from a fresh cache for this instance, without a network call."""
    if (_REGISTRY_CACHE.get("url") == config.url and _REGISTRY_CACHE["ts"]
            and time.time() - _REGISTRY_CACHE["ts"] < _REGISTRY_TTL):
        return _REGISTRY_CACHE["entity_area"], _REGISTRY_CACHE["entity_device"]
    return {}, {}


def _list_entities(config: _Config, domain: str | None = None, area: str | None = None, entity_ids: Any = None,
                   name: str | None = None, max_entities: int | None = None) -> dict[str, Any]:
    states = _api_json(config, "GET", "/api/states", 15)
    # The registry is only needed to resolve rooms; a plain list stays one REST call.
    entity_area, entity_device = _registry_area_map(config) if area else _warm_registry_maps(config)
    return _filter_and_summarize(config, states, domain=domain, area=area, entity_ids=entity_ids, name=name,
                                 max_entities=max_entities, entity_area=entity_area, entity_device=entity_device)


# ── ha_get_state: local-time twins for the timestamps HA answers in UTC ──────

_TZ_CACHE: dict[str, Any] = {"ts": 0.0, "name": "", "url": "", "failed_at": 0.0}
_TZ_TTL = 3600.0
_TZ_FAILURE_TTL = 60.0


def _instance_timezone(config: _Config) -> str:
    """The `timezone` setting, else the instance's configured time_zone (``/api/config``, cached for an hour);
    empty when it cannot be read (the caller then uses the machine's local time)."""
    if config.timezone:
        return config.timezone
    if url_scheme_problem(config.url):
        return ""
    now = time.time()
    if _TZ_CACHE.get("url") == config.url:
        if now - _TZ_CACHE.get("ts", 0.0) < _TZ_TTL:
            return _TZ_CACHE["name"]
        if now - _TZ_CACHE.get("failed_at", 0.0) < _TZ_FAILURE_TTL:
            return ""
    try:
        answer = _api_json(config, "GET", "/api/config", 10)
    except Exception:  # the zone is a nicety: a failed call must not fail the read
        config.log.debug("homeassistant: could not read the instance time zone", exc_info=True)
        _TZ_CACHE.update(name=_TZ_CACHE.get("name", ""), ts=0.0, failed_at=now, url=config.url)
        return ""
    name = answer.get("time_zone") if isinstance(answer, dict) else ""
    if not isinstance(name, str) or not name.strip():
        _TZ_CACHE.update(name="", ts=now, url=config.url)
        return ""
    _TZ_CACHE.update(name=name.strip(), ts=now, url=config.url)
    return _TZ_CACHE["name"]


def _local_timestamp(value: Any, tz_name: str = "") -> str | None:
    """One HA timestamp as an ISO string in ``tz_name`` (the machine's local zone when empty), or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    zone = None
    if tz_name:
        try:
            zone = ZoneInfo(tz_name)
        except (KeyError, ValueError):
            zone = None
    try:
        return moment.astimezone(zone).isoformat()
    except (OSError, OverflowError, ValueError):
        return None


def _get_state(config: _Config, entity_id: str) -> dict[str, Any]:
    data = _api_json(config, "GET", f"/api/states/{entity_id}", 10)
    tz_name = _instance_timezone(config)
    attributes = dict(data.get("attributes") or {})
    local = _local_timestamp(attributes.get("last_triggered"), tz_name)
    if local:
        attributes["last_triggered_local"] = local
    out = {"entity_id": data["entity_id"], "state": data["state"], "attributes": attributes,
           "last_changed": data.get("last_changed"), "last_updated": data.get("last_updated")}
    for key in ("last_changed", "last_updated"):
        local = _local_timestamp(out.get(key), tz_name)
        if local:
            out[f"{key}_local"] = local
    return out


# ── ha_call_service ──────────────────────────────────────────────────────────


def _build_service_payload(entity_id: str | None = None, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """JSON payload for a HA service call; ``entity_id`` overrides data["entity_id"]."""
    payload: dict[str, Any] = dict(data or {})
    if entity_id:
        payload["entity_id"] = entity_id
    return payload


def _parse_service_response(domain: str, service: str, result: Any, entity_id: str | None = None) -> dict[str, Any]:
    """Compact a HA service response: a bare list of changed states, or ``{"changed_states": [...],
    "service_response": {...}}`` (calls made with ``?return_response``)."""
    affected = []
    service_response = None
    if isinstance(result, list):
        affected = [{"entity_id": s.get("entity_id", ""), "state": s.get("state", "")}
                    for s in result if isinstance(s, dict)]
    elif isinstance(result, dict):
        for s in result.get("changed_states") or []:
            if isinstance(s, dict):
                affected.append({"entity_id": s.get("entity_id", ""), "state": s.get("state", "")})
        if result.get("service_response") is not None:
            service_response = result["service_response"]
    out: dict[str, Any] = {"success": True, "service": f"{domain}.{service}", "affected_entities": affected}
    if service_response is not None:
        out["service_response"] = service_response
    if entity_id and not affected and service_response is None:
        # HA returns 200 with an empty list when nothing changed: the caller verifies why.
        out["success"] = False
        out["error"] = f"{domain}.{service} affected no entities for {entity_id}"
    return out


def _call_service(config: _Config, domain: str, service: str, entity_id: str | None = None,
                  data: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _build_service_payload(entity_id, data)
    # Baseline read before the call: an entity that applies the change synchronously is already in the
    # target state when the empty result is verified.
    baseline = None
    if entity_id:
        try:
            baseline = _api_json(config, "GET", f"/api/states/{entity_id}", 5)
        except Exception:
            baseline = None
    try:
        result = _api_json(config, "POST", f"/api/services/{domain}/{service}", 15, payload)
    except HttpError as e:
        # Response services (e.g. weather.get_forecasts) 400 unless the call asks for the response; plain
        # services 400 when it does, so retry once with the flag only when HA says so.
        if "requires responses" not in str(e):
            raise
        result = _api_json(config, "POST", f"/api/services/{domain}/{service}?return_response", 15, payload)
    out = _parse_service_response(domain, service, result, entity_id)
    if out.get("success") is not False or not entity_id:
        return out
    # HA returns only states that actually changed: an empty result can mean the target is missing from
    # this domain, OR the entity already had the requested state. Check which.
    try:
        state = _api_json(config, "GET", f"/api/states/{entity_id}", 10)
    except HttpError as e:
        if e.status == 404:
            out["error"] = (
                f"{domain}.{service} affected no entities: {entity_id} does not exist in "
                f"Home Assistant. Check the exact entity_id with ha_list_entities."
            )
        else:
            out["error"] += f" (could not verify {entity_id}: HTTP {e.status})"
        return out
    except Exception as e:
        out["error"] += f" (could not verify {entity_id}: {e})"
        return out
    actual_domain = state["entity_id"].split(".", 1)[0]
    # The homeassistant.* services act on entities of any domain, so a mismatch there is not a mistake.
    if actual_domain != domain and domain != "homeassistant":
        out["error"] = (
            f"{domain}.{service} affected no entities: {entity_id} exists but is in the "
            f"'{actual_domain}' domain, not '{domain}'. Service calls only affect entities "
            f"of their own domain — call {actual_domain}.{service} instead."
        )
        return out
    if (
        baseline
        and state.get("state") != baseline.get("state")
        and state.get("state") not in ("unavailable", "unknown", None)
    ):
        out["success"] = True
        del out["error"]
        out["affected_entities"] = [{"entity_id": entity_id, "state": state["state"]}]
        out["note"] = (
            f"{entity_id} changed from '{baseline['state']}' to '{state['state']}' "
            f"via {domain}.{service} — Home Assistant returned an empty result but the state did change."
        )
        return out
    if state.get("state") in ("unavailable", "unknown", None):
        out["success"] = False
        out["error"] = (
            f"{domain}.{service} was accepted but {entity_id} is "
            f"'{state['state']}': the device may be offline or slow to confirm. "
            "Check it with ha_get_state before retrying."
        )
        return out
    return _verify_unchanged_entity(config, out, domain, service, entity_id, state.get("state"))


# A Zigbee or Wi-Fi plug flips its state ~150-300 ms after HA answers, so HA's empty "changed states" list
# does not mean the call was a no-op. Re-read the state at these intervals (1.5 s in all).
_STATE_CONFIRM_DELAYS = (0.25, 0.5, 0.75)

# Services that name the state they put an entity in, and the states that satisfy them.
_TARGET_STATES = {
    "turn_off": ("off",),
    "lock": ("locked",),
    "unlock": ("unlocked",),
    "open": ("open",),
    "open_cover": ("open",),
    "close_cover": ("closed",),
    "open_valve": ("open",),
    "close_valve": ("closed",),
}


def _requested_state_reached(service: str, state: Any) -> bool | None:
    """Whether *state* is the state *service* asks for; None when the service names no state."""
    if service == "toggle":
        return False
    if service == "turn_on":
        return state not in ("off", "unavailable", "unknown", None)
    targets = _TARGET_STATES.get(service)
    return None if targets is None else state in targets


def _verify_unchanged_entity(config: _Config, out: dict[str, Any], domain: str, service: str, entity_id: str,
                             observed: Any) -> dict[str, Any]:
    """HA accepted the call and reported no changed state for an entity that exists in the right domain.
    Say what actually happened instead of assuming the request was already satisfied."""
    del out["error"]
    out["success"] = True
    reached = _requested_state_reached(service, observed)
    if reached:
        out["note"] = f"{entity_id} was already in state '{observed}' — nothing to change."
        return out
    if reached is None:
        out["note"] = (
            f"{domain}.{service} was accepted; Home Assistant reported no state change for "
            f"{entity_id} (state '{observed}'). Check with ha_get_state if the change matters."
        )
        return out
    current, recheck_failed = observed, False
    for delay in _STATE_CONFIRM_DELAYS:
        time.sleep(delay)
        try:
            current = _api_json(config, "GET", f"/api/states/{entity_id}", 5).get("state")
        except Exception:
            recheck_failed = True
            break
        moved = current != observed and current not in ("unavailable", "unknown", None)
        if moved or _requested_state_reached(service, current):
            out["affected_entities"] = [{"entity_id": entity_id, "state": current}]
            out["note"] = f"{entity_id} is now '{current}' (the device confirmed after the call returned)."
            return out
    out["success"] = False
    waited = "could not be re-checked" if recheck_failed else f"after {sum(_STATE_CONFIRM_DELAYS):g} s"
    still = "still " if current == observed else ""
    out["error"] = (
        f"{domain}.{service} was accepted but {entity_id} is {still}'{current}' ({waited}): the device "
        "may be offline or slow to confirm. Check it with ha_get_state before retrying."
    )
    return out


# ── ha_list_services ─────────────────────────────────────────────────────────


def _list_services(config: _Config, domain: str | None = None) -> dict[str, Any]:
    """Available services, optionally filtered by domain, compacted for context."""
    services = _api_json(config, "GET", "/api/services", 15)
    if domain:
        services = [s for s in services if s.get("domain") == domain]
    result = []
    for svc_domain in services:
        domain_services = {}
        for svc_name, svc_info in svc_domain.get("services", {}).items():
            svc_entry: dict[str, Any] = {"description": svc_info.get("description", "")}
            fields = svc_info.get("fields", {})
            if fields:
                svc_entry["fields"] = {k: v.get("description", "") for k, v in fields.items() if isinstance(v, dict)}
            domain_services[svc_name] = svc_entry
        result.append({"domain": svc_domain.get("domain", ""), "services": domain_services})
    return {"count": len(result), "domains": result}


# ── Handlers: (args, call) -> dict; ToolError(text) for what the model should read as an error ──


def _dispatch(config: _Config, work: Any, log_name: str, fail_msg: str) -> dict[str, Any]:
    """Run *work* and wrap its value as ``{"result": ...}``; a failure is logged and becomes the tool error."""
    try:
        return {"result": work()}
    except Exception as e:
        config.log.error("%s error: %s", log_name, e)
        raise ToolError(f"{fail_msg}: {e}") from None


def list_entities(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    config = _config(call.plugin)
    max_entities = args.get("max")
    if isinstance(max_entities, str):
        try:
            max_entities = int(max_entities)
        except ValueError:
            raise ToolError(f"Invalid 'max' value: {max_entities!r} (expected a positive integer)") from None
    return _dispatch(config, lambda: _list_entities(
        config, domain=args.get("domain"), area=args.get("area"), entity_ids=args.get("entity_ids"),
        name=args.get("name"), max_entities=max_entities), "ha_list_entities", "Failed to list entities")


def get_state(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    config = _config(call.plugin)
    entity_id = args.get("entity_id", "")
    if not entity_id:
        raise ToolError("Missing required parameter: entity_id")
    # fullmatch: a terminal LF passes match(), misses an exact denylist entry, and is dropped from the URL.
    if not _ENTITY_ID_RE.fullmatch(entity_id):
        raise ToolError(f"Invalid entity_id format: {entity_id!r}")
    violation = _operator_filter_violation(config, entity_id)
    if violation:
        raise ToolError(
            f"{entity_id} is excluded by operator config ({violation}). "
            "Use ha_list_entities with a filter to discover an alternative "
            "entity, or ask the operator to adjust the allow/deny lists.")
    return _dispatch(config, lambda: _get_state(config, entity_id), "ha_get_state",
                     f"Failed to get state for {entity_id}")


def list_services(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    config = _config(call.plugin)
    return _dispatch(config, lambda: _list_services(config, domain=args.get("domain")), "ha_list_services",
                     "Failed to list services")


def call_service(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    config = _config(call.plugin)
    domain = args.get("domain", "")
    service = args.get("service", "")
    if not domain or not service:
        raise ToolError("Missing required parameters: domain and service")
    # Validate the whole selector BEFORE the blocklist (fullmatch rejects a terminal LF).
    if not _SERVICE_NAME_RE.fullmatch(domain):
        raise ToolError(f"Invalid domain format: {domain!r}")
    if not _SERVICE_NAME_RE.fullmatch(service):
        raise ToolError(f"Invalid service format: {service!r}")
    if domain in _BLOCKED_DOMAINS:
        raise ToolError(
            f"Service domain '{domain}' is blocked for security. "
            f"Blocked domains: {', '.join(sorted(_BLOCKED_DOMAINS))}")
    entity_id = args.get("entity_id")
    if entity_id and not _ENTITY_ID_RE.fullmatch(entity_id):
        raise ToolError(f"Invalid entity_id format: {entity_id!r}")
    data = args.get("data")
    if isinstance(data, str):  # XML tool-calling mode delivers data as a JSON string
        try:
            data = json.loads(data) if data.strip() else None
        except json.JSONDecodeError as e:
            raise ToolError(f"Invalid JSON string in 'data' parameter: {e}") from None
    if data is not None and not isinstance(data, dict):
        raise ToolError(f"Invalid 'data' parameter: expected a JSON object, got {type(data).__name__}")
    # The operator lists also govern control: refuse before any network call, on the payload actually sent.
    violation = _service_call_violation(config, domain, service, _build_service_payload(entity_id, data))
    if violation:
        raise ToolError(f"Refused by operator config: {violation}")
    return _dispatch(config, lambda: _call_service(config, domain, service, entity_id, data), "ha_call_service",
                     f"Failed to call {domain}.{service}")
