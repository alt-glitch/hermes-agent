"""The mobile_device toolset: requests a paired phone answers (Calendar, Reminders, Health, Contacts, location,
alarms and timers), queued in the profile's device bridge, as main's plugin offered them. The phone claims a request
through `POST /devices/{id}/pending` and answers through `.../results/{request_id}` (routes.py); a tool waits up to
`wait_seconds` (20 at most) for the answer, then returns what is there with a request id to read later."""

import json
import logging
import sqlite3
import time
import urllib.request
from urllib.parse import quote

from hermes_plugin import Plugin, ToolCall

from . import bridge, pairing, push
from .profile import Profile

log = logging.getLogger(__name__)
OPERATIONS = {
    "mobile_calendar_events": "calendar.events", "mobile_calendar_create": "calendar.create",
    "mobile_reminders_list": "reminders.list", "mobile_reminder_create": "reminders.create",
    "mobile_reminder_complete": "reminders.complete", "mobile_reminder_update": "reminders.update",
    "mobile_health_summary": "health.summary", "mobile_health_log": "health.log", "mobile_location": "location.current",
    "mobile_alarms_list": "alarms.list", "mobile_alarm_create": "alarms.create", "mobile_timer_start": "timers.start",
    "mobile_alarm_cancel": "alarms.cancel", "mobile_contacts_search": "contacts.search",
}
FAILED = json.dumps({"status": "failed", "error": "Device access is temporarily unavailable."})


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def setup_instruction(owner: str) -> str:
    return (f"Ask the user to open Hermes Agent Settings → Device Access, select agent '{owner}', "
            "and choose the calendars or data categories to share. Stop here until they enable access. "
            "Retrying tools or inspecting server files cannot grant iPhone access.")


def _store(plugin: Plugin) -> bridge.Store:
    return bridge.open_store(plugin.home, plugin.profile)


def _paired(plugin: Plugin) -> list[dict]:
    """The profile's paired devices without creating bridge.db."""
    return bridge.read_devices_readonly(bridge.store_path(plugin.home))


def _busy(error: sqlite3.OperationalError) -> bool:
    code = getattr(error, "sqlite_errorcode", None)
    if isinstance(code, int) and (code & 0xFF) in (5, 6):  # SQLITE_BUSY, SQLITE_LOCKED
        return True
    message = str(error).lower()
    return "database is locked" in message or "database is busy" in message or "database table is locked" in message


def has_paired_device(plugin: Plugin) -> bool:
    """At least one phone shares something with this profile (a row with no grants offers nothing that could
    succeed). Busy past the short read wait: the store exists, so a phone may well be paired."""
    try:
        return any(device.get("grants") for device in _paired(plugin))
    except sqlite3.OperationalError as error:
        if not _busy(error):
            log.warning("Paired device check failed: %s", error)
            return False
        return True


def can_update_reminders(plugin: Plugin) -> bool:
    """A phone whose app can edit reminders shares them with this profile."""
    try:
        return any("reminders.update" in device.get("features", []) and "reminders.write" in device["grants"]
                   for device in _paired(plugin))
    except sqlite3.Error:
        log.exception("Device feature check failed")
        return False


def _guarded(handler):
    def run(args: dict, call: ToolCall) -> str:
        try:
            return handler(args, call)
        except Exception:  # the model gets one plain line, the log the reason (main's guard)
            log.exception("Device tool failed")
            return FAILED
    return run


def _with_current_access(store: bridge.Store, result: dict) -> dict:
    try:
        result["current_access"] = {"profile": store.profile, "devices": store.devices()}
    except (sqlite3.Error, OSError):
        log.exception("Device access refresh failed")
        return result
    result["access_note"] = (
        "current_access is the latest server-synced sharing configuration, not the scope of an older result. "
        "It supersedes calendar/access details remembered from earlier conversation. "
        "An empty event list does not mean calendar access is missing. "
        "If the user changed sharing and these details disagree, refresh mobile_devices; "
        "the iPhone may still need to sync.")
    return result


def _await(store: bridge.Store, request_id: str, seconds: float) -> dict:
    deadline = time.monotonic() + max(0.0, min(float(seconds), 20.0))
    while True:
        result = store.result(request_id)
        if result["status"] in bridge.TERMINAL or time.monotonic() >= deadline:
            return result
        time.sleep(0.25)


def _wake(home: Profile, device_id: str) -> str:
    resolved = pairing.resolve_relay_settings(home)
    if not resolved.raw_relay_url or not resolved.install_key:
        return "Push is not configured; Hermes Agent will fetch this request when opened."
    if resolved.url_refused:
        log.warning("Device wake skipped: HERMES_MOBILE_PUSH_RELAY_URL must start with https:// (http:// only for "
                    "localhost), as the install key travels with the request.")
        return ("Background refresh unavailable: the push relay URL must start with https:// (http:// only for "
                "localhost). Hermes Agent will fetch this request when opened.")
    try:
        request = urllib.request.Request(
            f"{resolved.relay_url}/devices/{quote(device_id, safe='')}/wake", data=b"{}", method="POST",
            headers={"Authorization": f"Bearer {resolved.install_key}", "Content-Type": "application/json",
                     "User-Agent": f"hermes-mobile-app-connector/{bridge.VERSION}"})
        with pairing.open_relay_request(request, timeout=4) as response:
            response.read(1024)
        return "Background refresh requested; iOS delivery is best effort."
    except (OSError, ValueError) as error:
        log.debug("Device wake failed: %s", error)
        return "Background refresh unavailable; Hermes Agent will fetch this request when opened."


def _can_defer(call: ToolCall) -> bool:
    """Whether this call may schedule a follow-up (main's can_defer_in_current_run): outside a cron run it may;
    inside one (a follow-up carries the device tools, so it could chain the next) only when the profile lets cron
    runs schedule jobs (`cron.allow_agent_scheduling`)."""
    return "cron" not in (call.platform, call.surface) or call.plugin.cron.scheduling_allowed()


@_guarded
def list_devices(args: dict, call: ToolCall) -> str:
    store = _store(call.plugin)
    devices = store.devices()
    result: dict = {"profile": store.profile, "devices": devices}
    if not devices:
        result.update(setup_required=True, message=setup_instruction(store.profile))
    return dumps(result)


@_guarded
def get_result(args: dict, call: ToolCall) -> str:
    store = _store(call.plugin)
    try:
        result = _await(store, args["request_id"], args.get("wait_seconds", 0))
        return dumps(_with_current_access(store, result))
    except (bridge.BridgeError, ValueError, KeyError) as error:
        return dumps(_with_current_access(store, {"status": "failed", "error": str(error)}))


@_guarded
def device_request(args: dict, call: ToolCall) -> str:
    operation = OPERATIONS[call.name]
    store = _store(call.plugin)
    try:
        arguments = {k: v for k, v in args.items()
                     if k not in {"device_id", "wait_seconds", "idempotency_key", "notify_when_ready"}}
        request = store.request(operation, arguments, device=args.get("device_id"),
                                idempotency_key=args.get("idempotency_key"))
        wake_status = None
        if request["status"] not in bridge.TERMINAL:
            wake_status = _wake(Profile(call.plugin), request["device_id"])
        result = _await(store, request["id"], args.get("wait_seconds", 20))
        if result["status"] not in bridge.TERMINAL:
            result["message"] = ("Request saved, not completed. Use mobile_request_result with this ID; do not repeat "
                                 "a write with a new idempotency key.")
            result["wake_status"] = wake_status
            followups = push.followups(call.plugin)
            if (args.get("notify_when_ready", True) and followups is not None and _can_defer(call)
                    and push.can_deliver_followup(call.plugin)):
                task = push.TURNS.task(call.session_id) or f"Report the result of {operation}."
                store.defer_reply(request["id"], task, str(call.plugin.home))
                followups.at_deadline(store, request["id"])
                result["followup"] = ("A one-shot Hermes reply will be scheduled after the result arrives or the "
                                      "request expires.")
        return dumps(_with_current_access(store, result))
    except bridge.AccessUnavailable as error:
        if error.update_required:
            return dumps(_with_current_access(store, {
                "status": "unavailable", "error": str(error), "retryable": False, "update_required": True,
                "message": "Tell the user to update Hermes Agent on the iPhone. Stop here; retrying cannot help."}))
        return dumps(_with_current_access(store, {
            "status": "unavailable", "error": str(error), "retryable": False, "setup_required": True,
            "message": setup_instruction(store.profile)}))
    except (bridge.BridgeError, ValueError, KeyError) as error:
        return dumps(_with_current_access(store, {"status": "failed", "error": str(error)}))


__all__ = ["can_update_reminders", "device_request", "get_result", "has_paired_device", "list_devices"]
