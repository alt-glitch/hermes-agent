"""`hermes secrets bitwarden|onepassword ...`: the settings of the external secret sources (`hermes.secrets`), worded
and laid out as `main`'s hermes_cli/secrets_cli.py, onepassword_secrets_cli.py and _secrets_common.py.

Every command first refuses a profile a plugin runs elsewhere (main's `_on_this_host`): that backend owns its
config.yaml. Text from outside (a reference, an error) is escaped before Rich renders it, so a `[...]` in it is
shown, not read as markup.
"""

import re
import sys
from typing import TYPE_CHECKING

from rich.console import Console
from rich.markup import escape

from hermes.core.config.store import ConfigStore
from hermes.core.profiles.ownership import marker

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.secrets import OpRemove, OpSet

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _safe(text: str) -> str:
    """main's console_safe: control characters stripped, Rich markup escaped."""
    return escape(_CONTROL.sub("", text))


def _elsewhere(ctx: Context[object]) -> bool:
    if owner := marker(ctx.home):
        print(owner.message(), file=sys.stderr)
        return True
    return False


def _own(ctx: Context[object], section: str) -> dict[str, object]:
    """`secrets.<section>` of the user's own file (what a write edits), or {}."""
    secrets = ConfigStore(ctx.home.path).user().get("secrets")
    found = secrets.get(section) if isinstance(secrets, dict) else None
    return found if isinstance(found, dict) else {}


def _onepassword(ctx: Context[object]) -> dict[str, object]:
    return _own(ctx, "onepassword")


def _disable(ctx: Context[object], section: str, message: str) -> int:
    if _elsewhere(ctx):
        return 1
    # Off is the default: a file that never named `enabled` is left as it is (main's save keeps only what the
    # file had or what differs from the default).
    if "enabled" in _own(ctx, section):
        ConfigStore(ctx.home.path).set(("secrets", section, "enabled"), False)
    Console().print(message)
    return 0


def bitwarden_disable(ctx: Context[object]) -> int:
    return _disable(ctx, "bitwarden",
                    "[green]Disabled.[/green]  Bitwarden secrets will NOT be pulled on the next Hermes invocation.\n"
                    "  Your access token is left in .env — remove it manually if you also want to revoke the "
                    "credential.")


def onepassword_disable(ctx: Context[object]) -> int:
    return _disable(ctx, "onepassword",
                    "[green]Disabled.[/green]  1Password references will NOT be resolved on the next Hermes "
                    "invocation.\n  Your reference mappings are left in config.yaml — remove them with "
                    "[cyan]hermes secrets onepassword remove ENV_VAR[/cyan] if you no longer need them.")


def onepassword_set(ctx: Context[OpSet]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    name, reference = ctx.args.env_var, ctx.args.reference
    if not _NAME.match(name):
        console.print(f"[red]{_safe(f'Skipping {name!r}: not a valid env-var name')}[/red]")
        return 1
    if not reference.strip().startswith("op://"):
        console.print(f"[red]{_safe(f'Skipping {name!r}: {reference!r} is not an op:// secret reference')}[/red]")
        return 1
    ConfigStore(ctx.home.path).set(("secrets", "onepassword", "env", name), reference.strip())
    console.print(f"[green]✓[/green] mapped [cyan]{name}[/cyan] → {reference.strip()}")
    if not _onepassword(ctx).get("enabled"):
        console.print("  [yellow]Note: the integration is disabled — run [cyan]hermes secrets onepassword "
                      "setup[/cyan] to turn it on.[/yellow]")
    return 0


def onepassword_remove(ctx: Context[OpRemove]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    name = ctx.args.env_var
    mapped = _onepassword(ctx).get("env")
    if not isinstance(mapped, dict) or name not in mapped:
        console.print(f"[yellow]{name} is not mapped.[/yellow]")
        return 1
    ConfigStore(ctx.home.path).delete(("secrets", "onepassword", "env", name))
    console.print(f"[green]✓[/green] removed mapping for [cyan]{name}[/cyan]")
    return 0
