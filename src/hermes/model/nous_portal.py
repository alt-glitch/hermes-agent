"""The signed-in Nous account's Portal API: `/api/billing/*` reads and writes (`main`'s hermes_cli/nous_billing.py).

One way in for every surface (the desktop's billing page, `/billing` in a chat): `connect()` answers why there is no
account to call (signed out, a guest, a Portal this login was not issued by) or a `Portal` whose `request()` sends the
profile's Nous token, refreshes it once on a 401, and refuses to send it if the signed-in account changed meanwhile.

A refusal is a `Refused` carrying `main`'s typed outcome (`Refusal.error`: `insufficient_scope` drives the
`billing:manage` step-up, `remote_spending_revoked`, `session_revoked`, `rate_limited`, `stripe_unavailable`,
`upgrade_cap_exceeded`, `network_error`, `endpoint_unavailable`, or the Portal's own code such as
`cli_billing_disabled`), its message, the Portal's deep link, `Retry-After`, and the Remote-Spending extras
(`actor`, `code`, `recovery`). Money is a decimal string on the wire and a JSON number in request bodies, as `main`
sends it.
"""

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlparse

import httpx

from hermes.core import tls
from hermes.core.home import account_home
from hermes.core.json import JsonObject
from hermes.core.units import Seconds, epoch_seconds, seconds
from hermes.model.credentials import AuthStore, GrantRef, Places, RefreshUnavailable, SignInRequired, refresh
from hermes.model.credentials.login import nous
from hermes.model.credentials.singletons import is_guest
from hermes.model.errors import wait_seconds

TIMEOUT = seconds(15.0)  # main's DEFAULT_TIMEOUT: a hung Portal must not freeze the page

type Absent = Literal["signed_out", "guest", "unavailable", "unreadable"]
type Method = Literal["GET", "POST", "PATCH", "PUT", "DELETE"]


@dataclass(frozen=True, slots=True)
class Refusal:
    error: str
    message: str
    status: int | None = None
    portal_url: str = ""  # the Portal's page for this refusal, absolute; "" when it names none
    retry_after: int | None = None
    actor: str = ""
    code: str = ""
    recovery: str = ""
    payload: JsonObject = field(default_factory=dict)
    # main's classify_billing_lookup_failure: a refused credential means sign in again; an outage, a timeout or a
    # refresh the Portal asked to retry does not.
    retryable: bool = False
    # No usable sign-in to send (the login is gone, or its renewal failed): the Portal itself was not asked.
    signed_out: bool = False


class Refused(Exception):
    def __init__(self, refusal: Refusal) -> None:
        super().__init__(refusal.message)
        self.refusal = refusal


# main's _raise_for_error tables, in its order: the server code alone, then (status, code), then the status alone.
# Each row: (generic, transient, fallback message). `generic` is main's plain BillingError, whose message falls back to
# the server's code; `transient` (429 / 503 / Stripe down / the daily upgrade cap) reads as `rate_limited` when the
# Portal names no code.
_BY_CODE = {"stripe_unavailable": (False, True, "Stripe is temporarily unavailable — try again shortly."),
            "upgrade_cap_exceeded": (False, True, "Daily plan-change limit reached — try again tomorrow.")}
_BY_STATUS_CODE = {(401, "session_revoked"): (False, False, "Your session was logged out — log in again."),
                   (403, "remote_spending_revoked"): (False, False, "Remote spending was stopped for this terminal."),
                   (403, "insufficient_scope"): (False, False, "This action needs the billing:manage scope.")}
_BY_STATUS = {401: (False, False, "Authentication required."), 403: (True, False, "Billing request denied."),
              429: (False, True, "Rate limited — try again shortly."),
              503: (False, True, "Rate limited — try again shortly.")}
NOT_SIGNED_IN = "Not logged into Nous Portal — run `hermes portal` to log in."


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _retry_after(headers: httpx.Headers) -> int | None:
    """`Retry-After` in whole seconds (main int()s parse_retry_after_seconds)."""
    wait = wait_seconds(headers.get("retry-after"), epoch_seconds(time.time()))
    return None if wait is None else int(wait)


def refusal_of(status: int, payload: JsonObject, headers: httpx.Headers, portal: str) -> Refusal:
    """A non-2xx answer as `main`'s typed billing error (hermes_cli/nous_billing._raise_for_error, serialized as
    tui_gateway/billing_view._serialize_billing_error)."""
    code = _text(payload.get("error"))
    row = (_BY_CODE.get(code or "") or _BY_STATUS_CODE.get((status, code or ""))
           or _BY_STATUS.get(status) or (True, False, f"Billing request failed ({status})."))
    generic, transient, fallback = row
    typed = (status, code or "") in _BY_STATUS_CODE and (code or "") not in _BY_CODE
    error = code if typed else (code or ("rate_limited" if transient else "error"))
    link = _text(payload.get("portalUrl"))
    return Refusal(error=error or "error", status=status, retryable=status not in (401, 403),
                   message=_text(payload.get("message")) or (code if generic else None) or fallback,
                   portal_url=urljoin(portal + "/", link) if link else "", retry_after=_retry_after(headers),
                   actor=_text(payload.get("actor")) or "", code=_text(payload.get("code")) or "",
                   recovery=_text(payload.get("recovery")) or "", payload=payload)


@dataclass(frozen=True, slots=True)
class Portal:
    """The signed-in account's Portal, ready to call."""

    url: str
    _store: AuthStore
    _places: Places
    _environ: Mapping[str, str]
    _refreshable: bool  # the login holds a refresh token: the retry after a 401 sends a refreshed one

    def request(self, method: Method, route: str, body: JsonObject | None = None, *,
                idempotency_key: str | None = None, timeout: Seconds = TIMEOUT,
                renew_on_401: bool = True) -> JsonObject:
        """One authenticated call -> its JSON object (`{}` for an empty body). Raises `Refused`. *renew_on_401*
        False: a 401 is the answer (`main`'s Hermes Cloud calls say the sign-in expired; its billing renews once)."""
        ref = GrantRef("nous")
        spec = nous.ACCESS_SPEC   # the grant's own lifetime; no inference key named (main's resolve_nous_access_token)
        headers = {"Accept": "application/json"}
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key

        def check(token: str) -> None:
            current = self._store.read().provider_state("nous")
            if (not current or current.get("access_token") != token or is_guest(current)
                    or nous.portal_of(current, {}) != self.url):
                raise Refused(Refusal("invalid_token", "The signed-in account changed.", retryable=True))

        try:
            token = refresh(self._store, ref, places=self._places, spec=spec).access_token
            with httpx.Client(timeout=timeout, verify=tls.context(self._environ)) as client:
                def send(bearer: str) -> httpx.Response:
                    check(bearer)
                    sent = client.request(method, f"{self.url}{route}", json=body,
                                          headers={**headers, "Authorization": f"Bearer {bearer}"})
                    if method == "GET":  # a read answered after a sign-out or a switch is not this account's;
                        check(bearer)    # a write that went through is reported as it happened
                    return sent

                response = send(token)
                if response.status_code == 401 and renew_on_401:
                    # Once, as main does: a refreshed token, or the stored one again (a peer may have replaced it).
                    if self._refreshable:
                        token = refresh(self._store, ref, failed_access_token=token, places=self._places,
                                        spec=spec).access_token
                    response = send(token)
        except SignInRequired:
            raise Refused(Refusal("invalid_token", NOT_SIGNED_IN, status=401, signed_out=True)) from None
        except RefreshUnavailable:
            raise Refused(Refusal("invalid_token", NOT_SIGNED_IN, status=401, retryable=True,
                                  signed_out=True)) from None
        except httpx.TimeoutException:
            raise Refused(Refusal("network_error", "Could not reach Nous Portal: timed out", retryable=True)) from None
        except (httpx.HTTPError, OSError) as error:
            raise Refused(Refusal("network_error", f"Could not reach Nous Portal: {error}", retryable=True)) from None
        payload = _json(response)
        if not response.is_success:
            raise Refused(refusal_of(response.status_code, payload or {}, response.headers, self.url))
        if payload is None:
            raise Refused(Refusal("endpoint_unavailable", "Billing endpoint returned a non-JSON response (it may not "
                                  "be available on this deployment).", status=response.status_code, retryable=True))
        return payload


def _json(response: httpx.Response) -> JsonObject | None:
    """The body as a JSON object; `{}` when empty; None when it is not JSON (an HTML fallback page)."""
    if not response.content.strip():
        return {}
    try:
        value = json.loads(response.content)
    except ValueError:
        return None
    return value if isinstance(value, dict) else {}


def connect(home: Path, environ: Mapping[str, str]) -> Portal | Absent:
    """The profile's signed-in Nous account, or why there is none (no network)."""
    store = AuthStore.at(home)
    snapshot = store.read()
    if snapshot.corrupt:
        return "unreadable"
    login = snapshot.provider_state("nous")
    if not login or not (login.get("access_token") or login.get("refresh_token")):
        return "signed_out"
    if is_guest(login):
        return "guest"
    portal = nous.portal_of(login, {})
    if login.get("portal_base_url") and str(login["portal_base_url"]).rstrip("/") != portal:
        return "unavailable"
    target = urlparse(portal)
    if target.username or target.password or target.query or target.fragment:
        return "unavailable"
    places = Places(home, account_home(environ), environ)
    return Portal(portal, store, places, environ, bool(login.get("refresh_token")))

