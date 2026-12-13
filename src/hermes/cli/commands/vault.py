"""Manage local browser logins. Only metadata is printable, and the wizard never accepts secrets on argv."""

import getpass
import os
import shutil
from collections.abc import Callable, Iterator, Mapping
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from hermes.cli.commands.config import effective
from hermes.core.config.views import VaultSection
from hermes.services.setup.changes import DropValue, SetValue, Stamp
from hermes.services.setup.files import Files
from hermes.tools.browser.vault.keys import SERVICE, VaultError
from hermes.tools.browser.vault.store import (
    ADDRESS_FIELDS,
    IDENTIFIER_TYPES,
    KINDS,
    PAYMENT_FIELDS,
    REQUIRED_FIELDS,
    VaultStore,
)
from pm import Extras, InstallError, Layout

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.vault import Add, Migrate, Remove, Sources


class Manager(StrEnum):
    ONEPASSWORD = "onepassword"
    BITWARDEN = "bitwarden"

    @property
    def display_name(self) -> str:
        return "1Password" if self == Manager.ONEPASSWORD else "Bitwarden"


def _managers(settings: VaultSection, environ: Mapping[str, str]) -> Iterator[tuple[Manager, str]]:
    """Check the configured binary only when pinned. Discovery never executes a manager."""
    for manager, binary, section in ((Manager.ONEPASSWORD, "op", settings.onepassword),
                                     (Manager.BITWARDEN, "bw", settings.bitwarden)):
        if path := section.binary_path:
            installed = os.access(path, os.X_OK) if manager == Manager.ONEPASSWORD else Path(path).is_file()
        else:
            installed = shutil.which(binary, path=environ.get("PATH", "")) is not None
        yield manager, "not installed" if not installed else "detected" if section.enabled else "turned off"


def _settings(ctx: Context[object]) -> VaultSection:
    return effective.config(ctx, "hermes vault").view(VaultSection)


def _guarded(run: Callable[[Console], None]) -> int:
    """Main handles user-facing vault errors as messages, with exit 0."""
    console = Console()
    try:
        run(console)
    except VaultError as error:
        console.print(f"[red]Error:[/] {escape(str(error))}")
    except (KeyboardInterrupt, EOFError):
        console.print("\nCancelled.")
        return 1
    except OSError as error:
        console.print(f"[red]Error:[/] {escape(str(error))}")
        return 1
    return 0


def list_items(ctx: Context) -> int:
    def run(c: Console) -> None:
        items = VaultStore(ctx.home.path).items()
        detected = [m for m, state in _managers(_settings(ctx), ctx.environ) if state == "detected"]
        if not items and not detected:
            c.print("[dim]Vault is empty. Add an item with `hermes vault add`.[/]")
            return
        if items:
            table = Table(title=f"Vault items ({len(items)})")
            for column in ("Handle", "Source", "Kind", "Label", "Identifier", "Origin"):
                table.add_column(column, style="bold" if column == "Handle" else None)
            for item in items:
                shown = item.identifier.value if item.identifier else "-"
                row = (item.id, "Hermes vault", item.kind, item.label, shown, item.origin or "-")
                table.add_row(*(escape(value) for value in row))
            c.print(table)
            c.print("[dim]Passwords are never shown; the agent fills them server-side from the handle.[/]")
        for manager in detected:
            c.print(f"[yellow]{manager.display_name}[/] is installed, but this build fills logins from the local "
                    "vault only.")

    return _guarded(run)


def _ask_until(ask: Callable[[str], str], prompt: str, allowed: tuple[str, ...] = (), default: str = "") -> str:
    while True:
        value = ask(prompt).strip()
        if allowed:
            value = value.lower() or default
            if value in allowed:
                return value
        elif value:
            return value


def add(ctx: Context[Add]) -> int:
    def run(c: Console) -> None:
        c.print(
            "[bold]Add a vault item[/] (the password is encrypted at rest and the agent never sees it; the "
            "identifier is visible metadata the agent can type itself)"
        )
        kind = (ctx.args.kind or "").strip().lower()
        while kind not in KINDS:
            kind = input(f"Kind ({'/'.join(KINDS)}) [login]: ").strip().lower() or "login"
            if kind not in KINDS:
                c.print(f"[red]Unknown kind {escape(repr(kind))}[/]")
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
        store = VaultStore(ctx.home.path, storage=_settings(ctx).key_storage)
        item = store.add(kind, label, secret, origin)
        c.print(f"[green]Stored.[/] handle=[bold]{item.id}[/] kind={item.kind} origin={escape(item.origin or '-')}")

    return _guarded(run)


def remove(ctx: Context[Remove]) -> int:
    def run(c: Console) -> None:
        handle = ctx.args.handle
        if VaultStore(ctx.home.path).remove(handle):
            c.print(f"[green]Removed[/] {escape(handle)}")
        else:
            c.print(f"[red]No vault item with handle {escape(repr(handle))}[/]")

    return _guarded(run)


def _save(home: Path, change: DropValue | SetValue) -> None:
    files = Files(home)
    files.apply(change, Stamp())
    files.finish()


def sources(ctx: Context[Sources]) -> int:
    def run(c: Console) -> None:
        if wanted := ctx.args.enable or ctx.args.disable:
            if wanted not in Manager:
                c.print(f"[red]Unknown password manager {escape(repr(wanted))}[/] "
                        f"(expected one of {', '.join(Manager)})")
                return
            path = ("vault", wanted, "enabled")
            _save(ctx.home.path, DropValue(path, prune_empty=True) if ctx.args.enable else SetValue(path, False))
            state = "on" if ctx.args.enable else "off"
            c.print(f"[green]{Manager(wanted).display_name} {state}[/] for browser logins.")
            return
        for manager, state in _managers(_settings(ctx), ctx.environ):
            match state:
                case "detected":
                    status = "[green]detected[/] · this build fills logins from the local vault only"
                case "turned off":
                    status = f"[dim]turned off[/] (`hermes vault sources --enable {manager}` to use it)"
                case _:
                    status = "[dim]not installed[/]"
            c.print(f"  {manager.display_name:<10} {status}")
        c.print("[dim]Managers are picked up automatically when their CLI is installed and signed in.[/]")

    return _guarded(run)


def key(ctx: Context) -> int:
    def run(c: Console) -> None:
        store = VaultStore(ctx.home.path)
        location = store.location()
        if location.file:
            c.print(f"Vault key: [bold]file[/] {escape(str(location.file))} (0600, beside the encrypted vault)")
        elif location.entry:
            c.print(f"Vault key: [bold]OS keychain[/] service {SERVICE!r}, account {location.entry.account!r}")
        else:
            c.print("Vault key: [dim]none yet[/] (created with the first saved item)")
        c.print(f"New vaults use: vault.key_storage = {escape(_settings(ctx).key_storage.strip().lower())}")
        c.print(f"OS keychain here: {escape(store.keys.label())}")

    return _guarded(run)


def migrate(ctx: Context[Migrate]) -> int:
    def run(c: Console) -> None:
        store = VaultStore(ctx.home.path)
        target = ctx.args.to
        if target == "keychain":
            layout = Layout.resolve({**ctx.environ, "HERMES_HOME": str(ctx.home.path)})
            if (layout.checkout / "pyproject.toml").is_file():
                try:
                    Extras.load(layout).ensure("keychain")
                except InstallError as error:
                    c.print(f"[red]The keychain feature is not installed:[/] {escape(str(error))}")
                    return
        where = store.migrate_key(target)
        _save(ctx.home.path, SetValue(("vault", "key_storage"), target))
        if not where.file and not where.entry:
            name = "the OS keychain" if target == "keychain" else "vault.key"
            c.print(f"No vault key exists yet. The first saved item creates one in {name} "
                    f"(vault.key_storage = {target}).")
        elif where.file:
            c.print(f"[green]Vault key moved to[/] {escape(str(where.file))} (0600).")
            if where.entry:
                c.print(f"[yellow]The keychain copy ({where.entry.account}) could not be removed yet;[/] "
                        "run this command again when the keychain is reachable.")
            else:
                c.print("Keychain entry removed.")
        else:
            c.print(f"[green]Vault key moved to the OS keychain[/] ({escape(store.keys.label())}); "
                    "vault.key was removed after the keychain copy decrypted the vault.")
            c.print("[dim]Backups of this profile now hold the encrypted vault without its key; "
                    "`hermes vault key migrate --to file` before moving the profile to another machine.[/]")

    return _guarded(run)
