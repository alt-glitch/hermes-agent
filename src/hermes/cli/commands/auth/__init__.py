"""`hermes auth`, `hermes login` and `hermes logout`: the credential pool and sign-ins as users manage them.

`auth add` adds a key or signs in (`auth.add`); `list`, `remove`, `reset` and `priority` work on one
provider's pool (`auth.manage`); `refresh`, `status`, `logout` and `disconnect` on its sign-in
(`auth.status`). `hermes auth` alone shows every pool and offers the same actions as a menu (`auth.menu`).
Each command path has its handler here, given that path's typed arguments.
"""

from collections.abc import Callable

from hermes.cli.commands.auth import add, manage, menu, status
from hermes.cli.commands.auth import pool as pool
from hermes.cli.context import Context
from hermes.cli.table.auth import (
    Auth,
    AuthAdd,
    AuthDisconnect,
    AuthList,
    AuthLogout,
    AuthPriority,
    AuthRefresh,
    AuthRemove,
    AuthReset,
    AuthStatus,
    AuthUpgrade,
)
from hermes.cli.table.logout import Logout


def login(ctx: Context[object]) -> int:
    print(
        "The 'hermes login' command has been removed.\nUse 'hermes auth' to manage credentials,\n"
        "'hermes model' to select a provider, or 'hermes setup' for full setup."
    )
    return 0


def logout(ctx: Context[Logout]) -> int:
    opened = pool.open_auth(ctx)
    return pool.run(lambda: status.logout(opened, ctx.args.provider))


def _run[T](ctx: Context[T], body: Callable[[pool.Auth, T], None]) -> int:
    opened = pool.open_auth(ctx)
    return pool.run(lambda: body(opened, ctx.args))


def auth(ctx: Context[Auth]) -> int:
    opened = pool.open_auth(ctx)
    return pool.run(lambda: menu.menu(opened))


def auth_add(ctx: Context[AuthAdd]) -> int:
    return _run(ctx, add.add)


def auth_list(ctx: Context[AuthList]) -> int:
    return _run(ctx, manage.list_pools)


def auth_remove(ctx: Context[AuthRemove]) -> int:
    return _run(ctx, manage.remove)


def auth_reset(ctx: Context[AuthReset]) -> int:
    return _run(ctx, manage.reset)


def auth_priority(ctx: Context[AuthPriority]) -> int:
    return _run(ctx, manage.priority)


def auth_refresh(ctx: Context[AuthRefresh]) -> int:
    return _run(ctx, status.refresh)


def auth_status(ctx: Context[AuthStatus]) -> int:
    return _run(ctx, status.status)


def auth_logout(ctx: Context[AuthLogout]) -> int:
    return _run(ctx, status.auth_logout)


def auth_disconnect(ctx: Context[AuthDisconnect]) -> int:
    return _run(ctx, status.disconnect)


def auth_upgrade(ctx: Context[AuthUpgrade]) -> int:
    return _run(ctx, status.upgrade)
