"""The routes the mobile apps call under `/api/plugins/hermes-mobile-app-connector/` (openapi.yaml), served by the
gateway's listener, which checks the caller's session token and picks the profile from `?profile=` first.

Pairing (`/pair`) and the device bridge (`/setup`, `/devices/...`, `/requests/...`) answer as main's dashboard
routes did: the same bodies, the same `{"detail": ...}` errors and status codes (400 bad input naming the field
and never its value, 401 without a device token, 403 for a device token that matches no paired device, 409 when
the bridge or pairing refuses, 415 for a non-JSON `POST /pair`, 422 for a body that fails validation, 503 while
storage is busy). The routes that hand work to a phone and take its answers also check the phone's pairing token
(`X-Hermes-Mobile-Device-Token`).
"""

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from hermes_plugin.http import HttpError, HttpRequest

from . import bridge, pairing, privacy, push
from .profile import Profile
from .validation import Field, validated


def _profile(request: HttpRequest) -> Profile:
    return Profile(request.plugin)


# --- pairing -----------------------------------------------------------------------------------------


def get_pair(request: HttpRequest) -> dict:
    return pairing.pairing_status(_profile(request))


def _is_json_media_type(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type == "application/json" or (
        media_type.startswith("application/") and media_type.endswith("+json")
        and len(media_type) > len("application/+json"))


def _invalid(field: str, rule: str = "") -> HttpError:
    """A 400 naming the offending field and its rule, never the value sent."""
    return HttpError(400, f"Invalid {field}." + (f" {rule}" if rule else ""))


def _pair_fields(raw: bytes) -> tuple[str, str | None]:
    try:
        body = json.loads(raw) if raw else None
    except (ValueError, UnicodeDecodeError):
        body = None
    if not isinstance(body, dict):
        raise HttpError(400, "The request body must be a JSON object.")
    relay_url = body.get("relay_url")
    if not isinstance(relay_url, str):
        raise _invalid("relay_url", "A string is required.")
    install_key = body.get("install_key")
    if install_key is not None and not isinstance(install_key, str):
        raise _invalid("install_key", "A string or null is required.")
    return relay_url, install_key


def post_pair(request: HttpRequest) -> dict:
    profile = _profile(request)
    if not _is_json_media_type(request.headers.get("content-type", "")):
        raise HttpError(415, "The request body must be JSON sent as Content-Type: application/json.")
    relay_url, install_key = _pair_fields(request.body)
    try:
        return pairing.pair_install(relay_url, install_key, home=profile, load_preview_key=privacy.load_key)
    except pairing.PairingInvalidError as error:
        raise _invalid(error.field or "pairing input", str(error)) from None
    except pairing.PairingConflictError as error:
        raise HttpError(409, str(error)) from None
    except pairing.PairingStorageError as error:
        raise HttpError(503, str(error)) from None


def delete_pair(request: HttpRequest) -> dict:
    try:
        return pairing.unpair_install(_profile(request))
    except pairing.PairingStorageError as error:
        raise HttpError(503, str(error)) from None


# --- device bridge -----------------------------------------------------------------------------------


def _store(request: HttpRequest) -> bridge.Store:
    return bridge.open_store(request.plugin.home, request.plugin.profile)


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except bridge.DeviceUnauthorized as error:
        # Not 401: to the apps that means the session expired. The session is fine; the device's token is not.
        raise HttpError(403, str(error)) from None
    except bridge.BridgeError as error:
        raise HttpError(409, str(error)) from None
    except sqlite3.OperationalError as error:
        if "locked" not in str(error) and "busy" not in str(error):
            raise
        raise HttpError(503, "Device storage is busy; try again") from None


def _token(request: HttpRequest) -> str:
    value = request.headers.get("x-hermes-mobile-device-token", "")
    if not value or len(value) < 32:
        raise HttpError(401, "Device pairing token required")
    return value


REGISTRATION = (Field("name", str, min_length=1, max_length=128), Field("grants", list, max_length=16, items=str),
                Field("token", str, min_length=32, max_length=128), Field("scope", dict),
                Field("features", list, max_length=64, items=str, default=None))
COMPLETION = (Field("lease", str, min_length=32, max_length=32), Field("result", dict))


def setup(request: HttpRequest) -> dict:
    return {"protocol_version": 2, "plugin_version": bridge.VERSION, "state": "ready",
            "profiles": list(request.plugin.profiles().names)}


def register(request: HttpRequest) -> dict:
    body = validated(request.body, REGISTRATION)
    with _errors():
        _store(request).register(request.params["device_id"], body["name"], body["grants"], body["token"],
                                 body["scope"], body["features"])
    return {"status": "registered"}


def pending(request: HttpRequest) -> dict:
    credential = _token(request)
    with _errors():
        store = _store(request)
        claimed = store.claim(request.params["device_id"], credential)
    _follow_up(request, store)
    return {"requests": claimed}


def complete(request: HttpRequest) -> Any:
    body = validated(request.body, COMPLETION)   # main's framework checked the body before the header
    credential = _token(request)
    with _errors():
        store = _store(request)
        completed = store.complete(request.params["device_id"], credential, request.params["request_id"],
                                   body["lease"], body["result"])
    _follow_up(request, store)
    return completed


def _follow_up(request: HttpRequest, store: bridge.Store) -> None:
    """A claim or an answer may make a deferred reply ready (main's device_api.follow_up)."""
    followups = push.followups(request.plugin)
    if followups is not None:
        followups.reconcile(store)


def result(request: HttpRequest) -> Any:
    with _errors():
        return _store(request).result(request.params["request_id"])


# --- push --------------------------------------------------------------------------------------------


MAX_SESSIONS = 1000


def silent(request: HttpRequest) -> dict:
    """The newest scheduled and webhook runs whose final reply was a silence marker, by Hermes' own rule."""
    found: Callable[..., tuple[str, ...]] = request.plugin.sessions.silent_runs
    try:
        return {"silent": list(found(limit=MAX_SESSIONS))}
    except OSError:
        raise HttpError(503, "The session store could not be read; try again.") from None
