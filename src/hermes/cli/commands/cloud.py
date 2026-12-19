"""`hermes cloud`: the Hermes Cloud agents of this install's Nous account (`main`'s hermes_cli/cloud_agents/cli.py).

`list` (and bare `cloud`) asks the Portal's `GET /api/agents` with the default profile's Nous sign-in, whatever
profile the command runs for (`main`'s `accounts.default_scope`: the sign-in is the install's), and prints one line
per agent. `transfer` and `undo` move this Hermes into a cloud agent and back; they are not built yet.
"""

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.json import JsonObject
from hermes.model import nous_portal

if TYPE_CHECKING:
    from hermes.cli.context import Context

AGENTS_ROUTE = "/api/agents"
SIGN_IN = ("Run `hermes auth add nous` and keep \"Open, create and start your Hermes Cloud machines\" "
           "ticked on the Connect screen, then try again.")
# Refusals that a new sign-in cures (`main`'s _SIGN_IN_CODES).
_SIGN_IN_CODES = frozenset({"insufficient_scope", "portal_signin_required", "invalid_grant", "org_access_denied",
                            "org_not_found", "org_selection_required", "exchange_unsupported"})
# Statuses whose own error code and message `main` passes on; any other refusal reads "Nous Portal answered N."
_PASSTHROUGH = frozenset({400, 402, 403, 404, 409, 422, 429, 503})


class CloudError(Exception):
    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.message, self.code = message, code


def _refused(refusal: nous_portal.Refusal) -> CloudError:
    """`main`'s `_raise_for_status` / `discover` reading of a refused call."""
    status, payload = refusal.status, refusal.payload
    if refusal.signed_out:   # main's resolve_nous_access_token failed: no install session at all
        return CloudError("Sign in to Nous Portal first.", "portal_signin_required")
    if status is None:   # the Portal was not reached
        return CloudError(refusal.message, "portal_unreachable")
    if status == 401:
        return CloudError("Your Nous Portal sign-in has expired. Sign in again.", "portal_signin_required")
    code = payload.get("error")
    if status == 409 and code == "org_selection_required":
        return CloudError("This Nous sign-in is not pinned to one team.", "org_selection_required")
    if status in _PASSTHROUGH and isinstance(code, str) and code:
        said = next((payload[k] for k in ("message", "error_description")
                     if isinstance(payload.get(k), str) and payload[k]), f"Nous Portal answered {status}.")
        return CloudError(str(said), code)
    return CloudError(f"Nous Portal answered {status}.", "portal_error")


def _field(raw: Mapping[str, object], key: str, fallback: str) -> str:
    value = raw.get(key)
    return value if isinstance(value, str) else fallback


def cloud_agents(ctx: Context[object]) -> list[tuple[str, str, str]]:
    """(name, status, id) of each cloud agent of the install's account. Raises `CloudError`."""
    connected = nous_portal.connect(ctx.home.root, effective.secrets(ctx))
    if isinstance(connected, str):
        raise CloudError("Sign in to Nous Portal first.", "portal_signin_required")
    try:
        body: JsonObject = connected.request("GET", AGENTS_ROUTE, renew_on_401=False)
    except nous_portal.Refused as refused:
        raise _refused(refused.refusal) from None
    listed = body.get("agents")
    rows = [a for a in listed if isinstance(a, dict) and isinstance(a.get("id"), str)] if isinstance(
        listed, list) else []
    return [(_field(a, "name", str(a["id"])), _field(a, "status", "unknown"), str(a["id"])) for a in rows]


def cloud_list(ctx: Context[object]) -> int:
    """`hermes cloud` and `hermes cloud list` (`main`'s cloud_agents/cli.py `_run_list`)."""
    try:
        found = cloud_agents(ctx)
    except CloudError as error:
        print(f"  {error.message}", file=sys.stderr)
        if error.code in _SIGN_IN_CODES:
            print(f"  {SIGN_IN}", file=sys.stderr)
        return 1
    if not found:
        print("  You have no Hermes Cloud agents. Create one with: hermes cloud transfer --new", flush=True)
    for name, status, agent_id in found:
        print(f"  {name}  ({status.lower()}, {agent_id})", flush=True)
    return 0
