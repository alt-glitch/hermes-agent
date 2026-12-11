"""`hermes vault` verbs with `main`'s screens (`hermes_cli/vault.py`), drawn with rich as `main` draws them.

The password is read hidden (never echoed, never an argument); a login's identifier is metadata the agent may see
and is asked for normally. The managers `main` also lists logins from (1Password, Bitwarden) are reported as found;
the browser tool of this build fills from the local vault only, so a detected manager says so instead of offering
to unlock (REASONS row).
"""

import getpass
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol

from hermes.core.json import JsonValue
from hermes.services.vault.managers import Manager, State, found

if TYPE_CHECKING:
    from rich.console import Console

    from hermes.core.home import Home
    from hermes.services.setup.changes import Change, DropValue
    from hermes.tools.browser.vault.store import VaultStore

Ask = Callable[[str], str]


class Invocation[A](Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> A: ...


class AddArgs(Protocol):
    kind: str | None


class RmArgs(Protocol):
    handle: str


class SourcesArgs(Protocol):
    enable: str | None
    disable: str | None


class KeyArgs(Protocol):
    to: str | None


def _console() -> Console:
    from rich.console import Console

    return Console()


def _store(ctx: Invocation[object]) -> VaultStore:
    from hermes.tools.browser.vault.store import VaultStore

    return VaultStore(ctx.home.path)


def _vault_section(ctx: Invocation[object], *, own: bool = False) -> Mapping[str, JsonValue]:
    """`vault:` of the effective config, or of the user's own file (`own`); an unreadable file reads as empty."""
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        loaded = ConfigStore(ctx.home.path).load(lookup=ctx.environ.get)
    except Unreadable, OSError, ValueError:
        return {}
    section = (loaded.user if own else loaded.data).get("vault")
    return section if isinstance(section, dict) else {}


def _guarded(run: Callable[[Console], None]) -> int:
    """`main`'s `vault_command`: a vault error is one red line, exit 0."""
    from hermes.tools.browser.vault.store import VaultError

    console = _console()
    try:
        run(console)
    except VaultError as error:
        console.print(f"[red]Error:[/] {error}")
    return 0


def list_command(ctx: Invocation[object]) -> int:
    """`hermes vault` and `hermes vault list`: local items' metadata (never values), then the managers."""

    def run(c: Console) -> None:
        items = _store(ctx).items()
        detected = [f.manager for f in found(_vault_section(ctx), ctx.environ) if f.state is State.DETECTED]
        if not items and not detected:
            c.print("[dim]Vault is empty. Add an item with `hermes vault add`.[/]")
            return
        if items:
            from rich.table import Table

            table = Table(title=f"Vault items ({len(items)})")
            for column in ("Handle", "Source", "Kind", "Label", "Identifier", "Origin"):
                table.add_column(column, style="bold" if column == "Handle" else None)
            for item in items:
                row = (item.id, "Hermes vault", item.kind, item.label, item.identifier or "-", item.origin or "-")
                table.add_row(*row)
            c.print(table)
            c.print("[dim]Passwords are never shown; the agent fills them server-side from the handle.[/]")
        for manager in detected:
            c.print(f"[yellow]{manager.display_name}[/] is installed, but this build fills logins from the local "
                    "vault only.")

    return _guarded(run)


def _ask_until(ask: Ask, prompt: str, allowed: tuple[str, ...] = (), default: str = "") -> str:
    while True:
        value = ask(prompt).strip()
        if allowed:
            value = value.lower() or default
            if value in allowed:
                return value
        elif value:
            return value


def add_command(ctx: Invocation[AddArgs]) -> int:
    """`hermes vault add`: the wizard; hidden reads for the password, the authenticator key and card values."""
    from hermes.tools.browser.vault.store import (
        ADDRESS_FIELDS,
        IDENTIFIER_TYPES,
        KINDS,
        PAYMENT_FIELDS,
        REQUIRED_FIELDS,
    )

    def run(c: Console) -> None:
        c.print(
            "[bold]Add a vault item[/] (the password is encrypted at rest and the agent never sees it; the "
            "identifier is visible metadata the agent can type itself)"
        )
        kind = (ctx.args.kind or "").strip().lower()
        while kind not in KINDS:
            kind = input(f"Kind ({'/'.join(KINDS)}) [login]: ").strip().lower() or "login"
            if kind not in KINDS:
                c.print(f"[red]Unknown kind {kind!r}[/]")
                kind = ""
        label = _ask_until(input, "Label (e.g. 'GitHub work account'): ")
        secret: dict[str, str] = {}
        if kind == "login":
            origin = _ask_until(input, "Site origin (e.g. https://github.com): ")
            id_type = _ask_until(input, f"Identifier type ({'/'.join(IDENTIFIER_TYPES)}) [email]: ",
                                 IDENTIFIER_TYPES, "email")
            identifier = _ask_until(input, f"{id_type.capitalize()}: ")
            password = ""
            while not password:
                password = getpass.getpass("Password (hidden): ")
            otp = getpass.getpass(
                'Authenticator key (optional, hidden; the 2FA "setup key" or otpauth:// link — Enter to skip): ')
            secret = {"identifier_type": id_type, "identifier": identifier, "password": password,
                      **({"otp_secret": otp} if otp.strip() else {})}
        else:
            fields = PAYMENT_FIELDS if kind == "payment" else ADDRESS_FIELDS
            origin = _ask_until(input, "Site origin the item may be filled on (e.g. https://shop.example.com): ")
            c.print(f"[dim]{kind} fields are filled only on that origin; card values are read hidden.[/]")
            read = getpass.getpass if kind == "payment" else input
            for field in fields:
                required = field in REQUIRED_FIELDS[kind]
                prompt = f"{field.replace('_', ' ')}{'' if required else ' (optional)'}: "
                value = read(prompt).strip()
                while required and not value:
                    value = read(prompt).strip()
                if value:
                    secret[field] = value
        item = _store(ctx).add(kind, label, secret, origin)
        c.print(f"[green]Stored.[/] handle=[bold]{item.id}[/] kind={item.kind} origin={item.origin or '-'}")

    return _guarded(run)


def rm_command(ctx: Invocation[RmArgs]) -> int:
    """`hermes vault rm HANDLE`."""
    handle = ctx.args.handle

    def run(c: Console) -> None:
        from hermes.tools.browser.vault.store import Handle

        if _store(ctx).remove(Handle(handle)):
            c.print(f"[green]Removed[/] {handle}")
        else:
            c.print(f"[red]No vault item with handle {handle!r}[/]")

    return _guarded(run)


def sources_command(ctx: Invocation[SourcesArgs]) -> int:
    """`hermes vault sources [--enable NAME | --disable NAME]`: the managers found; flip one's opt-out."""
    c = _console()
    names = [m.value for m in Manager]
    wanted = ctx.args.enable or ctx.args.disable
    if wanted:
        if wanted not in names:
            c.print(f"[red]Unknown password manager {wanted!r}[/] (expected one of {', '.join(names)})")
            return 0
        from hermes.services.setup.changes import SetValue

        if ctx.args.enable:
            _save(ctx, _opt_out_removed(_vault_section(ctx, own=True), wanted))
        else:
            _save(ctx, SetValue(("vault", wanted, "enabled"), False))
        state = "on" if ctx.args.enable else "off"
        c.print(f"[green]{Manager(wanted).display_name} {state}[/] for browser logins.")
        return 0
    for one in found(_vault_section(ctx), ctx.environ):
        match one.state:
            case State.DETECTED:
                status = "[green]detected[/] · this build fills logins from the local vault only"
            case State.TURNED_OFF:
                status = f"[dim]turned off[/] (`hermes vault sources --enable {one.manager.value}` to use it)"
            case State.NOT_INSTALLED:
                status = "[dim]not installed[/]"
        c.print(f"  {one.manager.display_name:<10} {status}")
    c.print("[dim]Managers are picked up automatically when their CLI is installed and signed in.[/]")
    return 0


KEYCHAIN_MISSING = "the keychain feature is not installed (`hermes pm install --extra keychain`)"


def key_command(ctx: Invocation[KeyArgs]) -> int:
    """`hermes vault key` (where the key is) and `hermes vault key migrate --to file|keychain`."""

    def run(c: Console) -> None:
        store = _store(ctx)
        target = ctx.args.to
        if target == "keychain":
            c.print("[red]The keychain feature is not installed:[/] this build keeps the vault key in vault.key")
            return
        where = store.key_location()
        if target == "file":
            if where.storage == "keychain":
                c.print("[red]Error:[/] this build cannot read the OS keychain, so the key stays there; run "
                        "`hermes vault key migrate --to file` with the build that moved it.")
            elif where.storage == "none":
                c.print("No vault key exists yet. The first saved item creates one in vault.key "
                        "(vault.key_storage = file).")
                _set_key_storage(ctx)
            else:
                _set_key_storage(ctx)
                c.print(f"[green]Vault key moved to[/] {where.path} (0600).")
                c.print("Keychain entry removed." if not where.left else
                        f"[yellow]The keychain copy ({where.left}) could not be removed yet;[/] run this command "
                        "again when the keychain is reachable.")
            return
        match where.storage:
            case "file":
                c.print(f"Vault key: [bold]file[/] {where.path} (0600, beside the encrypted vault)")
            case "keychain":
                c.print(f"Vault key: [bold]OS keychain[/] service {where.service!r}, account {where.account!r}")
            case "none":
                c.print("Vault key: [dim]none yet[/] (created with the first saved item)")
        storage = _vault_section(ctx).get("key_storage")
        c.print(f"New vaults use: vault.key_storage = {str(storage or 'file').strip().lower()}")
        c.print(f"OS keychain here: unavailable: {KEYCHAIN_MISSING}")

    return _guarded(run)


def _opt_out_removed(vault: Mapping[str, JsonValue], name: str) -> DropValue:
    """The `enabled` opt-out goes, and with it a section (and a `vault:`) it leaves empty, as `main`'s save of
    the whole file drops empty sections."""
    from hermes.services.setup.changes import DropValue

    section = vault.get(name)
    if not isinstance(section, dict) or set(section) - {"enabled"}:
        return DropValue(("vault", name, "enabled"))
    return DropValue(("vault",) if set(vault) == {name} else ("vault", name))


def _save(ctx: Invocation[object], change: Change) -> None:
    """One change saved as `main` saves the whole file: `_config_version` stamped, and a file this creates
    ends with `main`'s commented tail."""
    from hermes.services.setup.changes import Stamp
    from hermes.services.setup.files import Files

    files = Files(ctx.home.path)
    files.apply(change, Stamp())
    files.finish()


def _set_key_storage(ctx: Invocation[object]) -> None:
    from hermes.services.setup.changes import SetValue

    _save(ctx, SetValue(("vault", "key_storage"), "file"))


__all__ = ["add_command", "key_command", "list_command", "rm_command", "sources_command"]
