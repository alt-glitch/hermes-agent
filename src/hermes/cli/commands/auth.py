"""`hermes auth`, `hermes login` and `hermes logout`: the credential pool and sign-ins as users manage them.

`auth add` adds a key or signs in (`_auth_add`); `list`, `remove`, `reset`, `priority` and `refresh`
work on one provider's pool; `status`, `logout` and `disconnect` on its sign-in (`_auth_status`).
`hermes auth` alone shows every pool and offers the same actions as a menu (`_auth_menu`).
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from hermes.cli.commands import _auth_pool as pool
from hermes.cli.commands._auth_pool import Exit

if TYPE_CHECKING:

    from hermes.cli.context import Context


def login(ctx: Context) -> int:
    print(
        "The 'hermes login' command has been removed.\nUse 'hermes auth' to manage credentials,\n"
        "'hermes model' to select a provider, or 'hermes setup' for full setup."
    )
    return 0


def logout(ctx: Context) -> int:
    from hermes.cli.commands import _auth_status

    auth = pool.open_auth(ctx)
    return pool.run(lambda: _auth_status.logout(auth, getattr(ctx.args, "provider", None)))


def auth(ctx: Context) -> int:
    from hermes.cli.commands import _auth_add, _auth_menu, _auth_status

    args = ctx.args
    actions = {
        "add": _auth_add.add,
        "list": list_pools,
        "remove": remove,
        "reset": reset,
        "priority": priority,
        "refresh": refresh,
        "status": _auth_status.status,
        "logout": _auth_status.auth_logout,
        "disconnect": _auth_status.disconnect,
        "upgrade": _auth_status.upgrade,
    }
    action = actions.get(getattr(args, "auth_action", None) or "", _auth_menu.menu)
    auth_ = pool.open_auth(ctx)
    return pool.run(lambda: action(auth_, args))


def _pools_to_list(auth: pool.Auth) -> list[str]:
    from hermes.model.credentials import providers as known

    stored = pool.stored_keys(auth)
    keyed = [k for k in stored if k.startswith(known.CUSTOM_PREFIX)]
    return sorted({*known.auth_ids(), "openrouter", *keyed, *stored})


def list_pools(auth: pool.Auth, args: pool.Args) -> None:
    wanted = pool.typed(auth, getattr(args, "provider", "") or "", listed=True)
    now = time.time()
    for provider in [wanted] if wanted else _pools_to_list(auth):
        rows = pool.load(auth, provider)
        if not rows:
            continue
        if provider == "nous" and all(r.raw.get("auth_method") == "anonymous" for r in rows):
            print(f"{provider}: {pool.FREE_TIER[0]}\n  {pool.FREE_TIER[1]}\n")
            continue
        current = pool.peek(rows, now)
        print(f"{provider} ({len(rows)} credentials):")
        for index, row in enumerate(rows, start=1):
            marker = "← " if current is not None and row.id == current.id else "  "
            line = (
                f"  #{index}  {row.raw.get('label') or row.source!s:<20} {pool.auth_type(row):<7} "
                f"id={row.id} priority={row.priority} {pool.display_source(row.source)}"
                f"{pool.format_status(row, now)} {marker}"
            )
            print(line.rstrip())
            for model, left in pool.model_cooldowns(row, now):
                print(f"        cooling down for {model} ({pool.format_wait(left)} left)")
        if any(pool.model_cooldowns(r, now) for r in rows):
            print(f"  Model cooldowns expire on their own; `hermes auth reset {provider}` clears them now.")
        print()
    if (not wanted or wanted in pool.EXTERNAL_LOGIN_PROVIDERS) and not auth.sources.adopt_external:
        print(pool.ADOPT_NOTICE)


def remove(auth: pool.Auth, args: pool.Args) -> None:
    from hermes.cli.commands import _auth_status
    from hermes.model.credentials import providers as known

    provider = pool.typed(auth, getattr(args, "provider", ""), listed=True)
    target = getattr(args, "target", None)
    rows = pool.load(auth, provider)
    index, row = pool.target_or_exit(rows, target, provider)
    if not pool.remove_row(auth, provider, row.id):
        raise Exit(f'No credential matching "{target}" for provider {provider}.')
    print(f"Removed {provider} credential #{index} ({row.raw.get('label') or row.source})")
    canonical = known.normalize(provider, auth.config)
    if canonical != provider:
        if _auth_status.removal_step(canonical, row.source) is not None:
            pool.suppress(auth, provider, row.source)
            print(f"Left {row.source} in place: {canonical} still reads it.")
        return
    step = _auth_status.removal_step(provider, row.source)
    if step is not None:
        step(auth, provider, row)


def reset(auth: pool.Auth, args: pool.Args) -> None:
    provider = pool.typed(auth, getattr(args, "provider", ""), listed=True)
    target = getattr(args, "target", None)
    rows = pool.load(auth, provider)
    if target is None or not str(target).strip():
        print(f"Reset status on {len(pool.reset_rows(auth, provider, None))} {provider} credentials")
        return
    index, row = pool.target_or_exit(rows, target, provider)
    if not pool.reset_rows(auth, provider, {row.id}):
        raise Exit(f'No credential matching "{target}" for provider {provider}.')
    print(f"Reset status on {provider} credential #{index} ({row.raw.get('label') or row.source})")


def report_priority(auth: pool.Auth, provider: str, moved: pool.PoolRow, requested: int, verb: str, prep: str) -> None:
    import sys

    from hermes.model.credentials import providers as known

    print(
        f'{verb} {provider} credential "{moved.raw.get("label") or moved.source}" {prep} priority {moved.priority} '
        f"(#{moved.priority + 1} in `hermes auth list {provider}`)"
    )
    size = len(pool.load(auth, provider))
    sys.stdout.flush()
    if moved.priority != requested:
        reason = (
            f"the pool has {size} credentials, so it was clamped"
            if requested < 0 or requested >= size
            else "anthropic keeps manually added credentials ahead of seeded ones"
        )
        sys.stderr.write(
            f"note: requested priority {requested}; effective priority is {moved.priority} because {reason}.\n"
        )
    strategy = known.strategy(auth.config, provider)
    if strategy != "fill_first":
        sys.stderr.write(f"note: {provider} uses the {strategy} strategy; priority only orders fill_first selection.\n")


def priority(auth: pool.Auth, args: pool.Args) -> None:
    provider = pool.typed(auth, getattr(args, "provider", ""), listed=True)
    rows = pool.load(auth, provider)
    _, row = pool.target_or_exit(rows, getattr(args, "target", None), provider)
    requested = int(args.priority)
    moved = pool.move_row(auth, provider, row.id, requested)
    if moved is None:
        raise Exit(f'No credential matching "{getattr(args, "target", None)}" for provider {provider}.')
    report_priority(auth, provider, moved, requested, "Set", "to")


def refresh(auth: pool.Auth, args: pool.Args) -> None:
    from hermes.cli.commands import _auth_status

    _auth_status.refresh(auth, args)
