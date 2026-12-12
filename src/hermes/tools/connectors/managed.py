"""Account lifecycle shared by manage_connections and the CLI. Match aliases within a
single app. Existing accounts are addressed by connection id when the portal supplies it.
"""

import contextlib
import difflib
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import quote

from hermes.core.json import JsonObject, JsonValue, as_str
from hermes.tools.connectors.gateway import Client, Failure, available, link, pending, rows
from hermes.tools.questions.types import Approval, ApprovalReply

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ALIAS = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_HINT = ("Use action 'connect' to authorize an app. Use its account alias or, for an unnamed account, "
         "its label. Retired accounts were replaced by a reconnect.")
_UNAVAILABLE = "Connectors are not available in this session."


@dataclass(frozen=True, slots=True)
class Target:
    name: str
    alias: str | None = None
    to: str | None = None


def _name(entry: JsonObject) -> str:
    return (as_str(entry.get("connector")) or "").lower()


def slug(name: str) -> str:
    name = name.strip().lower()
    if not _NAME.fullmatch(name):
        raise Failure("Use connector slugs from the app directory.")
    return name


def _account(entry: JsonObject) -> JsonObject:
    result = {k: entry.get(k) for k in ("alias", "label", "status", "active")}
    if entry.get("disabled"):
        result["retired"] = True
    return result


def status(client: Client, names: Sequence[str] = (), *, state: str | None = None,
           query: str | None = None) -> JsonObject:
    catalog = client.catalog()
    known = {_name(item) for item in catalog}
    unknown: JsonObject = {}
    for name in names:
        if name not in known:
            matches = difflib.get_close_matches(name, known, n=3)
            unknown[name] = f"Unknown connector {name}." + (f" Did you mean {', '.join(matches)}?" if matches else "")
    accounts: list[JsonObject] | None = None
    with contextlib.suppress(Failure):  # the directory still answers when per-account detail is unavailable
        accounts = client.accounts()
    selected: list[JsonValue] = []
    for item in catalog:
        name = _name(item)
        if not name or (names and name not in names) or (query and query not in name):
            continue
        connected = item.get("connected") is True
        if (state == "connected" and not connected) or (state in {"needs_auth", "not_connected"} and connected):
            continue
        if state in {"disabled", "error"}:
            continue
        entry = {k: item[k] for k in ("connector", "enabled", "connected", "connectionStatus", "statusReason",
                                      "disabledTools") if k in item}
        if accounts is not None:
            entry["accounts"] = [_account(row) for row in accounts if _name(row) == name]
        selected.append(entry)
    result: JsonObject = {"connectors": selected, "hint": _HINT}
    if unknown:
        result["unknown"] = unknown
    return result


def account(client: Client, target: Target, *, retired: bool = False) -> JsonObject:
    accounts = [row for row in client.accounts() if _name(row) == target.name
                and (not row.get("disabled") or (retired and target.alias))]
    if target.alias:
        matches = [row for row in accounts if row.get("alias") == target.alias]
        accounts = matches or [row for row in accounts if not row.get("alias") and row.get("label") == target.alias]
    if not accounts:
        raise Failure(f"No matching {target.name} account. Check the account list.")
    if len(accounts) != 1:
        raise Failure(f"Multiple {target.name} accounts match. Specify a unique account alias.")
    return accounts[0]


def account_key(item: JsonObject) -> str:
    key = as_str(item.get("connectionId"))
    if not key or key in {".", ".."}:
        raise Failure("The portal did not supply an account identifier.")
    return key


def rename_account(client: Client, current: JsonObject, alias: str) -> JsonObject:
    if not _ALIAS.fullmatch(alias):
        raise Failure("Use 1 to 32 lowercase letters, digits or hyphens for the new account name.")
    key = account_key(current)
    renamed = client.request("PATCH", "/accounts/" + quote(key, safe=""), {"alias": alias}, portal=True)
    if _name(renamed) != _name(current) or account_key(renamed) != key or renamed.get("alias") != alias:
        raise Failure("The portal did not confirm the account change. Check its status before retrying.")
    return renamed


def rename(client: Client, target: Target) -> JsonObject:
    if not target.to or not _ALIAS.fullmatch(target.to):
        raise Failure("Use 1 to 32 lowercase letters, digits or hyphens for the new account name.")
    renamed = rename_account(client, account(client, target), target.to)
    return {"renamed": {"connector": target.name, "alias": target.to, "label": renamed.get("label")},
            "notice": f"Tell the user their {target.name} account {target.alias!r} is now called {target.to!r}."}


def disconnect(client: Client, row: JsonObject) -> None:
    key = account_key(row)
    removed = client.request("DELETE", "/accounts/" + quote(key, safe=""), portal=True)
    if account_key(removed) != key or _name(removed) != _name(row) or removed.get("status") != "removed":
        raise Failure("The portal did not confirm removal. Check the account list before retrying.")


def _row(target: Target, action: str, result: JsonObject) -> JsonObject:
    address = link(result.get("connectUrl"))
    match result.get("status"):
        case "active":
            state = "connected"
        case "initiated" if address:
            state = "initiated"
        case _:
            state = "failed"
    row: JsonObject = {"name": target.name, "kind": "connector", "action": action, "state": state,
                       "resolved": state != "initiated"}
    if target.alias:
        row["alias"] = target.alias
    if address and state == "initiated":
        row["connect_url"] = address
    if key := as_str(result.get("connectionId")):
        row["connection_id"] = key
    if state == "failed":
        row["detail"] = result.get("statusReason") or result.get("instruction") or "No authorization link available."
    return row


def connect(client: Client, targets: Sequence[Target], *, reconnect: bool, force: bool = False,
            agent: bool = True, repair_id: str | None = None) -> JsonObject:
    action = "reconnect" if reconnect else "connect"
    if not targets:
        raise Failure(f"'{action}' requires 'connectors'. Use action 'status' to list the available apps.")
    if len(targets) > 1 and any(t.alias for t in targets):
        raise Failure("Name one account at a time.")
    alias = targets[0].alias
    ready: dict[str, JsonObject] = {}
    request: JsonObject = {"reinitiate": reconnect}
    operation = uuid.uuid4().hex
    if agent:
        request["initiator"] = "agent_tool"
    elif client.return_to:
        request["initiator"] = "desktop_page"
    if client.return_to:
        request.update(returnTo=client.return_to, op=operation)
    if repair_id:
        request["connectionId"] = repair_id
    elif reconnect and alias:
        current = account(client, targets[0])
        request["connectionId"] = account_key(current)
        if not force and current.get("status") == "active":
            ready[targets[0].name] = current
    elif alias:
        if not _ALIAS.fullmatch(alias):
            raise Failure("Use 1 to 32 lowercase letters, digits or hyphens for the account name.")
        request["alias"] = alias
    elif reconnect and not force:
        ready = {_name(row): {"status": "active"} for row in client.catalog() if row.get("connected") is True}
    pending = [target.name for target in targets if target.name not in ready]
    if pending:
        request["connectors"] = list(pending)
        response = client.request("POST", "/connections", request)
        for row in rows(response, "results"):
            name = _name(row)
            if name in pending and name not in ready:
                ready[name] = row
    results = [_row(target, action, ready.get(target.name, {})) for target in targets]
    initiated = any(row.get("state") == "initiated" for row in results)
    return {"op_id": operation, "targets": list(results), "status": "initiated" if initiated else "settled",
            "note": ("Show each connect_url to the user. When they finish in their browser, use action 'status' "
                     "to check the account.") if initiated else "Review the account status for each app."}


def _setup(ctx: ToolContext) -> bool:
    if (not pending(ctx) or ctx.ask is None or ctx.oneshot
            or ctx.platform in {"cron", "webhook", "msgraph_webhook", "api_server"}):
        return False
    decision = ctx.ask(Approval("Set up hosted app connections?",
                                "Hermes will create or reuse a Nous account for this profile. "
                                "Each app still requires authorization in your browser.", ("once", "deny")))
    ctx.cancel.check()
    return isinstance(decision, ApprovalReply) and decision.decision == "once"


def run(ctx: ToolContext, action: str, targets: Sequence[Target], *, force: bool = False) -> JsonObject:
    if any(not _NAME.fullmatch(t.name) for t in targets):
        raise Failure("Use connector slugs from the app directory.")
    if action in {"connect", "reconnect"} and not targets:
        raise Failure(f"'{action}' requires 'connectors'. Use action 'status' to list the available apps.")
    claim = not available(ctx)
    if claim and (action != "connect" or not _setup(ctx)):
        raise Failure(_UNAVAILABLE)
    client = Client.open(ctx, claim=claim)
    if action == "display":
        return {**status(client), "suggested": [t.name for t in targets],
                "note": "Use action 'connect' for each app the user chooses."}
    if action == "rename":
        return rename(client, targets[0])
    return connect(client, targets, reconnect=action == "reconnect", force=force)
