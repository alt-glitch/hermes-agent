"""Desktop hosted apps. Each request reads the selected profile. Opening a page never claims a guest."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING
from urllib.parse import quote

from hermes.core.config.store import Config
from hermes.core.json import JsonObject, as_object, as_str, as_strings
from hermes.rpc import connector_types as ct
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools import ConversationState, ToolContext
from hermes.tools.connectors import gateway, managed
from hermes.tools.connectors.gateway import Client, Failure, rows
from hermes.tools.preview import app_title

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.CONNECTORS_LIST)(directory)
    handlers.add(m.CONNECTORS_CONNECT)(connect)
    handlers.add(m.CONNECTORS_STATUS)(progress)
    handlers.add(m.CONNECTORS_RENAME)(rename)
    handlers.add(m.CONNECTORS_REMOVE)(remove)
    handlers.add(m.CONNECTORS_TOOLS)(tools)
    handlers.add(m.CONNECTORS_POLICY)(apply_policy)


def _context(call: Call[Services]) -> ToolContext:
    home = call.services.home
    config = Config(config_files.read(home).merged)
    return ToolContext(home, home.path, config_files.environ(home), config, "connections", "desktop",
                       ConversationState())


@contextmanager
def _session(ctx: ToolContext, *, claim: bool = False) -> Generator[Client]:
    try:
        yield Client.open(ctx, claim=claim)
    except Failure as exc:
        raise Fail("conflict" if exc.status == 409 else "unsupported", str(exc)) from None


def _app(name: str) -> str:
    try:
        return managed.slug(name)
    except Failure as exc:
        raise Fail("invalid_params", str(exc)) from None


def _account(item: JsonObject) -> ct.ConnectorAccount:
    return ct.ConnectorAccount(connector=_app(as_str(item.get("connector")) or ""),
                               connection_id=managed.account_key(item), alias=as_str(item.get("alias")),
                               label=as_str(item.get("label")) or "", status=as_str(item.get("status")) or "",
                               retired=item.get("disabled") is True)


def _review(client: Client, before: ct.ConnectorAccount) -> JsonObject:
    found = [row for row in client.accounts() if row.get("connectionId") == before.connection_id]
    if len(found) != 1 or _account(found[0]) != before:
        raise Fail("conflict", "The app account changed. Refresh the list and review the account again.")
    return found[0]


def _apps(catalog: list[JsonObject], live: list[JsonObject] | None = None) -> tuple[ct.ConnectorInfo, ...]:
    metadata = {entry.get("slug"): entry for entry in catalog if isinstance(entry.get("slug"), str)}
    entries = live if live is not None else [{"connector": entry.get("slug")} for entry in catalog]
    result: list[ct.ConnectorInfo] = []
    for entry in entries:
        try:
            slug = managed.slug(as_str(entry.get("connector")) or "")
        except Failure:
            continue
        item = metadata.get(slug, {})
        result.append(ct.ConnectorInfo(slug=slug, name=as_str(item.get("name")) or app_title(slug),
                                       description=as_str(item.get("description")) or "",
                                       category=as_str(item.get("category")) or "",
                                       connected=entry.get("connected") is True,
                                       enabled=entry.get("enabled") is not False,
                                       status=as_str(entry.get("connectionStatus")) or ""))
    return tuple(result)


def directory(call: Call[Services], params: ct.ConnectorQuery) -> ct.ConnectorList:
    ctx = _context(call)
    if not gateway.enabled(ctx):
        return ct.ConnectorList(access="disabled", connectors=(), accounts=(), notice="")
    if gateway.pending(ctx):
        try:
            catalog = gateway.public_catalog(ctx) if params.public else []
        except Failure as exc:
            raise Fail("unsupported", str(exc)) from None
        return ct.ConnectorList(access="setup", connectors=_apps(catalog), accounts=(), notice="")
    if not gateway.available(ctx):
        return ct.ConnectorList(access="sign_in", connectors=(), accounts=(), notice="")
    with _session(ctx) as client:
        live = client.catalog()
        accounts: tuple[ct.ConnectorAccount, ...] = ()
        catalog = []
        notice = ""
        if not client.access.gateway_only:
            try:
                catalog = rows(client.request("GET", "/catalog", portal=True), "connectors")
            except Failure:
                notice = "App descriptions are unavailable."
            try:
                accounts = tuple(_account(item) for item in client.accounts())
            except Failure as exc:
                notice = f"Account details are unavailable. {exc}"
        else:
            notice = "Sign in to Nous to manage individual accounts."
        return ct.ConnectorList(access="ready", connectors=_apps(catalog, live), accounts=accounts, notice=notice)


def connect(call: Call[Services], params: ct.ConnectApp) -> ct.ConnectorProgress:
    name = _app(params.connector)
    if params.repair and (params.alias or params.repair.connector != name or params.repair.retired or params.setup):
        raise Fail("invalid_params", "Choose one live account of the selected app.")
    with _session(_context(call), claim=params.setup) as client:
        repair = managed.account_key(_review(client, params.repair)) if params.repair else None
        result = managed.connect(client, [managed.Target(name, params.alias)], reconnect=repair is not None,
                                 force=True, agent=False, repair_id=repair)
        row = rows(result, "targets")[0]
        key = as_str(row.get("connection_id"))
        if row.get("state") == "connected":
            return ct.ConnectorProgress(state="connected", connection_id=key)
        if url := gateway.link(row.get("connect_url")):
            return ct.ConnectorProgress(state="pending", connection_id=key, url=url)
        return ct.ConnectorProgress(state="failed", detail=as_str(row.get("detail")) or "Could not start sign-in.")


def progress(call: Call[Services], params: ct.ConnectorWatch) -> ct.ConnectorProgress:
    name = _app(params.connector)
    key = params.connection_id
    if not key or key in {".", ".."}:
        raise Fail("invalid_params", "Missing account identifier.")
    with _session(_context(call)) as client:
        try:
            row = client.request("GET", "/accounts/" + quote(key, safe=""))
        except Failure as exc:
            if exc.status not in {404, 429, 502, 503, 504}:
                raise
            return ct.ConnectorProgress(state="pending", connection_id=key, retry_seconds=max(2, exc.retry_after))
        item = _account(row)
        if item.connector != name or item.connection_id != key:
            raise Fail("conflict", "The sign-in did not match the selected account.")
        if item.status == "active" and not item.retired:
            return ct.ConnectorProgress(state="connected", connection_id=key)
        if item.status in {"failed", "revoked", "inactive", "expired"} or item.retired:
            return ct.ConnectorProgress(state="failed", connection_id=key,
                                        detail=as_str(row.get("statusReason")) or "The sign-in expired or failed.")
        return ct.ConnectorProgress(state="pending", connection_id=key)


def rename(call: Call[Services], params: ct.RenameConnector) -> m.Ok:
    with _session(_context(call)) as client:
        if params.before.retired:
            raise Fail("invalid_params", "Retired accounts cannot be renamed.")
        managed.rename_account(client, _review(client, params.before), params.alias)
        return m.Ok()


def remove(call: Call[Services], params: ct.ConnectorAccountRef) -> m.Ok:
    with _session(_context(call)) as client:
        managed.disconnect(client, _review(client, params.before))
        return m.Ok()


def _policy(client: Client) -> tuple[str, JsonObject, JsonObject]:
    response = client.request("GET", "/policy", portal=True)
    active = as_object(response.get("effective")) or {}
    revision = as_str(active.get("revision"))
    members = [row for row in rows(response, "layers") if row.get("kind") == "member"]
    if not revision or len(members) > 1:
        raise Failure("The portal did not supply a valid policy revision.")
    member = as_object(members[0].get("body")) if members else {"mode": "unrestricted"}
    if not member:
        raise Failure("The account policy is unavailable.")
    return revision, member, active


def _rules(layer: JsonObject) -> tuple[str, tuple[str, ...]]:
    mode = layer.get("mode")
    if mode not in ("allow", "deny", "deny-all", "unrestricted"):
        raise Failure("Unrecognized connector policy.")
    key = "connectors" if mode in ("allow", "deny-all") else "disabledConnectors"
    members = as_strings(layer.get(key)) if mode in ("allow", "deny") else ()
    if members is None:
        raise Failure("Invalid connector list in the account policy.")
    return key, members


def _enabled(layer: JsonObject, app: str) -> bool:
    key, members = _rules(layer)
    return (app in members) == (key == "connectors")


def _disabled(layer: JsonObject, app: str) -> tuple[str, ...]:
    entries = as_object(layer.get("tools")) or {}
    rule = as_object(entries.get(app)) or {}
    return as_strings(rule.get("disable")) or ()


def tools(call: Call[Services], params: ct.ConnectorRef) -> ct.ConnectorTools:
    name = _app(params.connector)
    with _session(_context(call)) as client:
        revision, member, active = _policy(client)
        enabled = _enabled(member, name)
        locked = enabled and not _enabled(active, name)
        disabled = _disabled(member, name)
        blocked = _disabled(active, name)
        listing = client.request("GET", f"/{name}/tools", portal=True)
        if listing.get("connector") != name:
            raise Failure("The portal returned a different app's tools.")
        entries = tuple(ct.ConnectorTool(slug=slug, name=as_str(row.get("name")) or slug,
                                         description=as_str(row.get("description")) or "",
                                         facet=as_str(row.get("facet")) or "unclassified",
                                         disabled=slug in disabled, locked=slug in blocked and slug not in disabled)
                        for row in rows(listing, "tools") if (slug := as_str(row.get("slug"))))
        return ct.ConnectorTools(tools=entries, revision=revision, enabled=enabled, locked=locked, notice="")


def apply_policy(call: Call[Services], params: ct.ConnectorPolicy) -> m.Ok:
    name = _app(params.connector)
    with _session(_context(call)) as client:
        revision, member, active = _policy(client)
        if revision != params.revision:
            raise Fail("conflict", "The account policy changed. Review the current settings again.")
        key, values = _rules(member)
        body: JsonObject = {"scope": "member"}
        if isinstance(params.change, ct.ConnectorToggle):
            retained = [item for item in values if item != name]
            if params.change.enabled == (key == "connectors"):
                retained.append(name)
            body[key] = list(retained)
        else:
            if not _enabled(member, name) or not _enabled(active, name):
                raise Fail("conflict", "The app is disabled. Review the current policy.")
            if any(not item or len(item) > 256 for item in params.change.disabled):
                raise Fail("invalid_params", "A valid tool name is required.")
            body[key] = list(values)
            body["tools"] = {name: list(params.change.disabled)}
        result = client.request("PUT", "/policy", body, portal=True)
        if not as_str(result.get("revision")):
            raise Failure("The portal did not confirm the policy update. Refresh before retrying.")
        return m.Ok()
