"""Hosted app accounts in the selected profile. A sign-in watches only its own connection id."""

import shlex
import sys
import time
from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import quote

from hermes.cli.commands.config import effective
from hermes.core.json import JsonObject, as_str
from hermes.tools import ConversationState, ToolContext
from hermes.tools.approval import visible
from hermes.tools.connectors import managed
from hermes.tools.connectors.gateway import Client, Failure, rows
from hermes.tools.connectors.managed import Target, slug
from hermes.tools.preview import app_title

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.connectors import Accounts, Connect, Disconnect, Rename


def _command[T](ctx: Context[T], action: Callable[[Client, T], None], *, claim: bool = False) -> int:
    env = effective.secrets(ctx)
    config = effective.config(ctx, "hermes connectors", env)
    tools = ToolContext(ctx.home, ctx.home.path, env, config, "connectors", "cli", ConversationState())
    try:
        action(Client.open(tools, claim=claim), ctx.args)
    except Failure as exc:
        print(_text(str(exc)), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped waiting.")
        return 130
    return 0


def _text(value: object) -> str:
    return visible(as_str(value)).replace("\n", r"\n").replace("\t", r"\t")


def _app(row: JsonObject) -> str:
    return _text(row.get("connector"))


def _name(row: JsonObject) -> str:
    return _text(row.get("alias") or row.get("label") or row.get("connectionId"))


def _list(client: Client, _: object) -> None:
    apps = sorted(client.catalog(), key=_app)
    if not apps:
        print("No connectors are available.")
        return
    width = max(len(_app(item)) for item in apps)
    for item in apps:
        state = "connected" if item.get("connected") is True else "not connected"
        print(f"{_app(item).ljust(width)}  {state}")


def list_apps(ctx: Context[object]) -> int:
    return _command(ctx, _list, claim=True)


def _accounts(client: Client, args: Accounts) -> None:
    app = slug(args.app) if args.app else ""
    accounts = [r for r in client.accounts() if not app or _app(r).lower() == app]
    if not accounts:
        print(f"You have no {app} account." if app else "You have no connected accounts.")
        return
    table = []
    for row in sorted(accounts, key=lambda r: (_app(r), _name(r))):
        if row.get("disabled") and not args.all:
            continue
        name = _name(row) + ("" if row.get("alias") else " (unnamed)")
        state = _text(row.get("status")) + (" (retired)" if row.get("disabled") else "")
        table.append((_app(row), name, state))
    if table:
        width = max(len(item[0]) for item in table)
        name_width = max(len(item[1]) for item in table)
        for connector, name, state in table:
            print(f"{connector.ljust(width)}  {name.ljust(name_width)}  {state}")
    if len(accounts) > len(table):
        print(f"{len(accounts) - len(table)} retired (use --all to list)")


def accounts(ctx: Context[Accounts]) -> int:
    return _command(ctx, _accounts)


def _wait(client: Client, app: str, target: JsonObject) -> None:
    if target.get("state") == "connected":
        return
    if target.get("state") != "initiated":
        raise Failure(_text(target.get("detail")) or f"{app_title(app)} did not finish connecting.")
    print(_text(target.get("connect_url")), flush=True)
    print("Open this link in your browser to finish.", flush=True)
    key = as_str(target.get("connection_id"))
    if not key or key in {".", ".."}:
        raise Failure("The portal did not supply an account identifier. Check the account list after sign-in.")
    path = "/accounts/" + quote(key, safe="")
    deadline = time.monotonic() + 600
    while (remaining := deadline - time.monotonic()) > 0:
        delay = 2.0
        try:
            row = client.request("GET", path, timeout=min(remaining, client.http.timeout))
        except Failure as exc:
            if exc.status not in {404, 429, 502, 503, 504}:
                raise
            delay = max(delay, exc.retry_after)
        else:
            if managed.account_key(row) != key or _app(row).lower() != app:
                raise Failure("The sign-in response did not match the requested account.")
            if row.get("status") == "active" and not row.get("disabled"):
                return
            if row.get("status") in ("failed", "revoked", "inactive", "expired") or row.get("disabled"):
                raise Failure(_text(row.get("statusReason")) or f"{app_title(app)} did not finish connecting.")
        time.sleep(max(0, min(delay, deadline - time.monotonic())))
    raise Failure(f"Timed out waiting for {app_title(app)}. Check the account list before retrying.")


def _connect(client: Client, args: Connect) -> None:
    app = slug(args.app)
    name = args.alias
    repair_id = None
    if args.reconnect:
        current = managed.account(client, Target(app, args.alias))
        name = _name(current)
        if current.get("status") == "active" and not args.force:
            print(f"{app} account {name} is connected. Nothing to repair; pass --force to sign in again.")
            return
        repair_id = managed.account_key(current)
    result = managed.connect(client, [Target(app, args.alias)], reconnect=args.reconnect, force=args.force,
                             agent=False, repair_id=repair_id)
    _wait(client, app, rows(result, "targets")[0])
    if name:
        print(f"{app_title(app)} account {name} is connected. "
              f"Rename it anytime: hermes connectors rename {app} {shlex.quote(name)} --to <new-name>")
    else:
        print(f"{app_title(app)} is connected.")


def connect(ctx: Context[Connect]) -> int:
    return _command(ctx, _connect, claim=not ctx.args.reconnect)


def _rename(client: Client, args: Rename) -> None:
    app = slug(args.app)
    if not args.name:
        raise Failure("Specify the current account name or label.")
    managed.rename(client, Target(app, args.name, args.to))
    print(f"Renamed {app} account {_text(args.name)} to {args.to}.")


def rename(ctx: Context[Rename]) -> int:
    return _command(ctx, _rename)


def _disconnect(client: Client, args: Disconnect) -> None:
    app = slug(args.app)
    row = managed.account(client, Target(app, args.alias), retired=True)
    name = _name(row)
    if not args.yes:
        if not sys.stdin.isatty():
            raise Failure("Refusing to remove an account without confirmation. Pass --yes to confirm.")
        try:
            answer = input(f"Remove {app} account {name}? This signs Hermes out of it. [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Nothing removed.")
            return
    managed.disconnect(client, row)
    print(f"Removed {app} account {name}.")


def disconnect(ctx: Context[Disconnect]) -> int:
    return _command(ctx, _disconnect)
