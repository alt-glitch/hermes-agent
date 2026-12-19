"""`hermes secrets bitwarden|onepassword ...`: the settings of the external secret sources (`hermes.secrets`), worded
and laid out as `main`'s hermes_cli/secrets_cli.py, onepassword_secrets_cli.py and _secrets_common.py.

Every command first refuses a profile a plugin runs elsewhere (main's `_on_this_host`): that backend owns its
config.yaml. Text from outside (a reference, an error) is escaped before Rich renders it, so a `[...]` in it is
shown, not read as markup.
"""

import functools
import getpass
import io
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from hermes import secrets as sources
from hermes.cli.commands.config import effective
from hermes.core.config import layers
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import SecretsSection
from hermes.core.config.yaml import Document
from hermes.core.profiles.ownership import marker
from hermes.secrets import bitwarden as bws
from hermes.secrets import sealed

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.secrets import (
        BwInstall,
        BwSetup,
        BwSync,
        BwToken,
        OpRemove,
        OpSet,
        OpSetup,
        OpSync,
        OpToken,
    )

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _asking[C](command: Callable[[C], int]) -> Callable[[C], int]:
    """A command that asks at the terminal: Ctrl-C at a prompt ends it with nothing written and exit 130, not the
    traceback `main` prints (its masked prompt raises KeyboardInterrupt to the top)."""
    @functools.wraps(command)
    def run(ctx: C) -> int:
        try:
            return command(ctx)
        except KeyboardInterrupt:
            print()
            return 130
    return run


def _secret(prompt: str) -> str:
    """A token typed at the terminal: one `*` per key, never the text (`main`'s masked_secret_prompt)."""
    return getpass.getpass(prompt, echo_char="*").strip()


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


# -- status and sync (main's cmd_status / cmd_sync in secrets_cli.py and onepassword_secrets_cli.py) --

_NOT_BSM_TOKEN_CONTINUING = ("  [yellow]Warning: token doesn't start with '0.' — usually that means you pasted "
                             "something other than a BSM access token.  Continuing anyway.[/yellow]")
# (substrings of the lowercased bws error, the follow-up hint): the first match wins.
_PROJECT_LIST_HINTS = (
    (("invalid_client", "400 bad request"),
     "  [yellow]'invalid_client' from the US identity endpoint usually means the token is for a different Bitwarden "
     "region.  Re-run [cyan]hermes secrets bitwarden setup[/cyan] and pick EU or self-hosted at the region prompt, "
     "or set [cyan]secrets.bitwarden.server_url[/cyan] in config.yaml.[/yellow]"),
    (("authorization", "invalid"),
     "  [yellow]This usually means the access token is wrong or revoked. Double-check it in the Bitwarden web "
     "app.[/yellow]"),
)


_NO_OP = ("op CLI not found.  Install the 1Password CLI (https://developer.1password.com/docs/cli/get-started/) or set "
          "secrets.onepassword.binary_path to its absolute location.")


def _yn(value: bool) -> str:
    return "[green]yes[/green]" if value else "[dim]no[/dim]"


def _panel(console: Console, title: str, rows: Iterable[tuple[str, str]]) -> None:
    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column("", style="bold")
    table.add_column("")
    for label, value in rows:
        table.add_row(label, value)
    console.print(Panel(table, title=title, border_style="cyan"))


def _table(console: Console, columns: Sequence[str], rows: Iterable[tuple[str, str]],
           warnings: Iterable[str] = ()) -> None:
    table = Table(show_header=True, header_style="bold")
    table.add_column(columns[0], style="cyan")
    for header in columns[1:]:
        table.add_column(header)
    for row in rows:
        table.add_row(*row)
    console.print(table)
    for warning in warnings:
        console.print(f"[yellow]warning:[/yellow] {_safe(warning)}")


def _settings(ctx: Context[object], environ: Mapping[str, str]) -> SecretsSection:
    return effective.config(ctx, "hermes secrets", dict(environ)).view(SecretsSection)


def _probe(console: Console, found: bws.Projects) -> None:
    if found.dropped:
        console.print(f"  [yellow]{found.dropped}[/yellow]")
    if found.found is not None:
        return
    console.print(f"  [red]{_safe(found.problem)}[/red]")
    lowered = found.output.lower()
    hint = next((text for needles, text in _PROJECT_LIST_HINTS if any(n in lowered for n in needles)), None)
    if hint is not None:
        console.print(hint)


def bitwarden_status(ctx: Context[object]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    section = _settings(ctx, environ).bitwarden
    token_env = section.access_token_env or "BWS_ACCESS_TOKEN"
    token = environ.get(token_env, "").strip()
    binary = bws.find(ctx.home.path, environ)
    messages: list[str] = []
    skipped = next((why for off, why in ((not section.enabled, "integration disabled"), (not token, "token missing"),
                                         (binary is None, "bws not installed")) if off), None)
    if skipped is not None or binary is None:
        validation = f"[dim]not checked[/dim] ({skipped})"
    else:
        if not token.startswith("0."):
            messages.append(_NOT_BSM_TOKEN_CONTINUING)
        found = bws.projects(binary, token, environ, section.server_url.strip())
        # The probe stays quiet unless something is wrong; a dropped endpoint is reported even when the probe then
        # passes against bws's default, so a silent fallback never goes unnoticed.
        probe = Console(record=True, width=200, file=io.StringIO())
        _probe(probe, found)
        messages += [_safe(line.rstrip()) for line in probe.export_text(styles=False).strip().splitlines()]
        validation = "[red]failed[/red]" if found.found is None else "[green]passed[/green]"
    _panel(console, "Bitwarden Secrets Manager", (
        ("Enabled", _yn(section.enabled)),
        ("Token env var", token_env),
        ("Token in env", _yn(bool(token))),
        ("Token validation", validation),
        ("Project ID", section.project_id or "[dim](unset)[/dim]"),
        ("Server URL", section.server_url.strip() or "[dim]default (US Cloud, https://vault.bitwarden.com)[/dim]"),
        ("Override existing", _yn(section.override_existing)),
        ("Cache TTL (s)", str(section.cache_ttl_seconds)),
        ("Auto-install", _yn(section.auto_install)),
        ("bws binary", f"{binary} ({sources.helper_version(binary, environ)})" if binary
         else "[yellow]not installed[/yellow]"),
    ))
    for message in messages:
        console.print(message)
    if not section.enabled:
        console.print("\n  Run [cyan]hermes secrets bitwarden setup[/cyan] to enable.")
        return 0
    if not token:
        console.print(f"\n  [yellow]Enabled but {token_env} is not set — Hermes will skip BSM and warn on next "
                      "startup.[/yellow]")
    if not section.project_id:
        console.print("\n  [yellow]Enabled but no project_id — nothing to fetch.[/yellow]")
    return 0


def onepassword_status(ctx: Context[object]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    section = _settings(ctx, environ).onepassword
    token_env = section.service_account_token_env or "OP_SERVICE_ACCOUNT_TOKEN"
    token_set = bool(environ.get(token_env))
    references = dict(section.env)
    op = sources.op_binary(section.binary_path, environ)
    _panel(console, "1Password secret source", (
        ("Enabled", _yn(section.enabled)),
        ("Account", section.account or "[dim]default[/dim]"),
        ("Token env var", token_env),
        ("Token in env", _yn(token_set)),
        ("Override existing", _yn(section.override_existing)),
        ("Cache TTL (s)", str(section.cache_ttl_seconds)),
        ("op binary", f"{op} ({sources.helper_version(op, environ)})" if op else "[yellow]not found[/yellow]"),
        ("References", str(len(references))),
    ))
    if references:
        _table(console, ("Env var", "Reference"), ((name, str(references[name])) for name in sorted(references)))
    if not section.enabled:
        console.print("\n  Run [cyan]hermes secrets onepassword setup[/cyan] to enable.")
        return 0
    if op and not token_set:
        who = sources.whoami(op, section.account, environ).identity
        if who:
            console.print(f"\n  [green]Active op session:[/green] {_safe(who)}")
        else:
            console.print(f"\n  [yellow]No active op session and {token_env} is unset — Hermes will warn and skip "
                          "1Password on next startup.[/yellow]")
    if not references:
        console.print("\n  [yellow]No references mapped yet.[/yellow]  Add one: [cyan]hermes secrets onepassword "
                      "set ENV_VAR \"op://…\"[/cyan]")
    return 0


def _require(console: Console, enabled: bool, product: str, command: str) -> bool:
    if not enabled:
        console.print(f"[yellow]{product} integration is disabled.  Run `hermes secrets {command} setup` "
                      "first.[/yellow]")
    return enabled


def bitwarden_sync(ctx: Context[BwSync]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    settings = _settings(ctx, environ)
    section = settings.bitwarden
    if not _require(console, section.enabled, "Bitwarden", "bitwarden"):
        return 1
    token_env = section.access_token_env or "BWS_ACCESS_TOKEN"
    token = environ.get(token_env, "").strip()
    if not token:
        console.print(f"[red]{token_env} is not set.[/red]")
        return 1
    if not section.project_id:
        console.print("[red]No project_id configured.[/red]")
        return 1
    try:
        pulled = bws.pull(ctx.home.path, environ, access_token=token, project=bws.project(section.project_id),
                          server_url=section.server_url.strip())
    except bws.SecretsError as error:
        console.print(f"[red]Fetch failed: {_safe(str(error))}[/red]")
        return 1
    found = pulled.secrets
    if not found:
        console.print("[yellow]No secrets in project.[/yellow]")
        return 0
    preserve = sources.preserved(settings)
    rows = []
    applied = 0
    for name in sorted(found):
        already = bool(environ.get(name))
        if name == token_env:
            action = "[dim]skip (bootstrap token)[/dim]"
        elif sources.launch_only(name):
            action = "[dim]skip (launch-only)[/dim]"
        elif already and not (section.override_existing and name not in preserve):
            action = "[dim]skip (already set)[/dim]"
        elif ctx.args.apply:
            applied += 1
            action = "[green]exported[/green]" + (" (overrode)" if already else "")
        else:
            action = "[green]would export[/green]" + (" (overrides)" if already else "")
        rows.append((_safe(name), action))
    _table(console, ("Name", "Action"), rows, pulled.warnings)
    if not ctx.args.apply:
        console.print("\n  This was a dry-run — secrets are picked up automatically on the next [cyan]hermes[/cyan] "
                      "invocation.  Re-run with [cyan]--apply[/cyan] to export into the current shell instead.")
    else:
        console.print(f"\n  [green]Exported {applied} secret(s) into current process.[/green]")
    return 0


def onepassword_sync(ctx: Context[OpSync]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    settings = _settings(ctx, environ)
    section = settings.onepassword
    if not _require(console, section.enabled, "1Password", "onepassword"):
        return 1
    references = dict(section.env)
    if not references:
        console.print("[yellow]No op:// references configured.  Add one with `hermes secrets onepassword set ENV_VAR "
                      "\"op://…\"`.[/yellow]")
        return 0
    token_env = section.service_account_token_env or "OP_SERVICE_ACCOUNT_TOKEN"
    preserve = sources.preserved(settings)
    skips = {name: sources.skip_reason(name, token_env=token_env, override=section.override_existing,
                                       preserve=preserve, environ=environ) for name in references}
    valid, warnings = sources.op_references(section)
    wanted = {name: ref for name, ref in valid.items() if not skips[name]}
    found: dict[str, str] = {}
    if wanted:
        op = sources.op_binary(section.binary_path, environ)
        if op is None:  # --apply words it as start-up does; the dry-run as main's fetch helper does
            console.print(f"[red]{_safe(sources.missing_op(section.binary_path) if ctx.args.apply else _NO_OP)}[/red]")
            return 1
        found, failed = sources.resolve_op(op, wanted, section, environ)
        warnings += failed
    if ctx.args.apply:
        skipped = [name for name in valid if skips[name]]
        _table(console, ("Env var", "Action"),
               [(name, "[green]exported[/green]") for name in sorted(found)]
               + [(name, "[dim]skipped (already set / token var)[/dim]") for name in sorted(skipped)], warnings)
        console.print(f"\n  [green]Exported {len(found)} secret(s) into current process.[/green]")
        return 0

    def action(name: str) -> str:
        if skips[name]:
            return f"[dim]skip ({skips[name]})[/dim]"
        if name not in found:
            return "[red]unresolved (see warnings)[/red]"
        return "[green]would export[/green]" + (" (overrides)" if environ.get(name) else "")

    _table(console, ("Env var", "Action"), ((name, action(name)) for name in sorted(references)), warnings)
    console.print("\n  This was a dry-run — references resolve automatically on the next [cyan]hermes[/cyan] "
                  "invocation.  Re-run with [cyan]--apply[/cyan] to export into the current shell instead.")
    return 0



# -- token and install (main's cmd_token / cmd_install, _secrets_common.rotate_token) --

_NOT_BSM_TOKEN = ("[yellow]Warning: token doesn't start with '0.' — usually that means you pasted something other "
                  "than a BSM access token.[/yellow]")
_OP_DOCS = "https://developer.1password.com/docs/cli/get-started/"


def _rotate(ctx: Context[object], console: Console, given: str | None, token_env: str, *, flag: str, intro: str,
            verify: Callable[[str], bool] | None, caches: tuple[str, ...], disabled_note: str | None) -> int:
    """Ask for the token (or take *given*), check it unless *verify* is None, and only then store it in `.env` and
    forget the old token's cached pulls: a bad paste never replaces a working token."""
    token = (given or "").strip()
    if not token:
        if not sys.stdin.isatty():
            console.print(f"[red]No TTY — pass the token with {flag}.[/red]")
            return 1
        console.print(intro)
        token = _secret(f"Paste new token ({token_env}): " if flag == "--token"
                        else f"Paste new access token ({token_env}): ")
    if not token:
        console.print("[red]Empty token, aborting.[/red]")
        return 1
    if verify is not None and not verify(token):
        return 1
    store = ConfigStore(ctx.home.path)
    store.set_secret(token_env, token)
    for cache in caches:   # memory and disk, plain and sealed (main's clear_caches)
        sources.CACHE.clear(ctx.home.path, cache)
    console.print(f"[green]✓[/green] stored in {store.env_path} as {token_env}.  Takes effect on the next Hermes "
                  "invocation.")
    if disabled_note:
        console.print(disabled_note)
    return 0


@_asking
def bitwarden_token(ctx: Context[BwToken]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    section = _settings(ctx, environ).bitwarden
    token_env = section.access_token_env or "BWS_ACCESS_TOKEN"

    def verify(token: str) -> bool:
        if not token.startswith("0."):
            console.print(_NOT_BSM_TOKEN)
        if ctx.args.no_verify:
            return True
        try:
            binary = bws.find(ctx.home.path, environ) or bws.install(ctx.home.path, environ)
        except bws.SecretsError:
            console.print("[red]bws binary not available — cannot verify.  Re-run with --no-verify to store "
                          "anyway.[/red]")
            return False
        console.print("Verifying against Bitwarden…")
        found = bws.projects(binary, token, environ, section.server_url.strip())
        _probe(console, found)
        if found.found is None:
            console.print("[red]✗ Token verification failed (see above) — nothing was changed.[/red]")
            return False
        count = len(found.found)
        console.print(f"[green]✓ Token accepted[/green] ({count} project{'s' if count != 1 else ''} visible).")
        if section.project_id and found.found and section.project_id not in {p.get("id") for p in found.found}:
            console.print(f"[yellow]Warning: configured project {section.project_id} is not visible to this machine "
                          "account.  Grant it access in the Bitwarden web app or re-run `hermes secrets bitwarden "
                          "setup` to pick a different project.[/yellow]")
        return True

    return _rotate(ctx, console, ctx.args.access_token, token_env, flag="--access-token",
                   intro="Create a new token in the Bitwarden web app:\n  Secrets Manager → Machine accounts → "
                         "[your account] → Access tokens → Create access token\n",
                   verify=verify, caches=(sealed.PLAIN, sealed.BASENAME),
                   disabled_note=None if section.enabled else (
                       "[yellow]Note: the Bitwarden integration is currently disabled — run `hermes secrets "
                       "bitwarden setup` (or set secrets.bitwarden.enabled: true) to turn it on.[/yellow]"))


@_asking
def onepassword_token(ctx: Context[OpToken]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    section = _settings(ctx, environ).onepassword
    token_env = section.service_account_token_env or "OP_SERVICE_ACCOUNT_TOKEN"

    def verify(token: str) -> bool:
        op = sources.op_binary(section.binary_path, environ)
        if op is None:
            console.print(f"[red]op CLI not found — install it ({_OP_DOCS}) or re-run with --no-verify to store "
                          "anyway.[/red]")
            return False
        console.print("Verifying with `op whoami`…")
        probe = sources.whoami(op, section.account, environ, token=token)
        if not probe.identity:
            failure = (f"Could not verify the token: op did not run ({_safe(probe.detail)})" if not probe.ran
                       else f"op did not accept the token: {_safe(probe.detail)}")
            console.print(f"[red]✗ {failure} — nothing was changed.[/red]")
            if not probe.ran:
                console.print("  Re-run with --no-verify to store it anyway.")
            return False
        console.print(f"[green]✓ Token accepted[/green] ({_safe(probe.identity)}).")
        return True

    return _rotate(ctx, console, ctx.args.token, token_env, flag="--token",
                   intro="Create a new service-account token at https://my.1password.com → Developer → Service "
                         "Accounts.\n",
                   verify=None if ctx.args.no_verify else verify, caches=("op_cache.json",),
                   disabled_note=None if section.enabled else (
                       "[yellow]Note: the 1Password integration is currently disabled — run `hermes secrets "
                       "onepassword setup` to turn it on.[/yellow]"))


def bitwarden_install(ctx: Context[BwInstall]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    environ = effective.secrets(ctx)
    try:
        path = bws.install(ctx.home.path, environ, verify=True)
    except bws.SecretsError as error:
        console.print(f"[red]Install failed: {_safe(str(error))}[/red]")
        return 1
    console.print(f"[green]✓[/green] {path}  ({sources.helper_version(path, environ)})")
    return 0


# -- setup (main's cmd_setup in secrets_cli.py and onepassword_secrets_cli.py) --

_REGIONS = (("US Cloud  (https://vault.bitwarden.com — bws default)", ""),
            ("EU Cloud  (https://vault.bitwarden.eu)", "https://vault.bitwarden.eu"))


def _step(console: Console, n: int, title: str) -> None:
    console.print()
    console.print(f"[bold]Step {n}[/bold]  {title}")


def _pick(console: Console, prompt: str, count: int, *, allow_empty: bool = False,
          empty_message: str | None = None) -> int:
    """A number in 1..count typed at the prompt; 0 for an empty answer when *allow_empty* (`main`'s prompt_index)."""
    while True:
        choice = console.input(prompt).strip()
        if not choice:
            if allow_empty:
                return 0
            if empty_message:
                console.print(empty_message)
            continue
        if not choice.isdigit():
            console.print("  [red]Enter a number.[/red]")
            continue
        if 1 <= int(choice) <= count:
            return int(choice)
        console.print(f"  [red]Out of range — pick 1-{count}.[/red]")


def _checked(console: Console, candidate: str, origin: str) -> str | None:
    try:
        return bws.endpoint(candidate)
    except bws.SecretsError as error:
        console.print(f"  [red]✗ {origin}: {error}[/red]")
        return None


def _region(console: Console, given: str | None, environ: Mapping[str, str], stored: str) -> str | None:
    """`--server-url`, then `BWS_SERVER_URL`, then the stored `server_url`, then the US / EU / self-hosted menu; None
    (after printing) for an empty custom URL or a value the token may not be sent to (`main`'s _resolve_server_url)."""
    if given and given.strip():
        return _checked(console, given.strip(), "--server-url")
    if inherited := environ.get("BWS_SERVER_URL", "").strip():
        console.print(f"  Detected [cyan]BWS_SERVER_URL[/cyan]={inherited} in your shell — using it.")
        return _checked(console, inherited, "BWS_SERVER_URL")
    existing = stored.strip()
    if existing:
        try:
            bws.endpoint(existing)
        except bws.SecretsError as error:  # a stored bad value must not dead-end setup: fixing it is why they came
            console.print(f"  [yellow]Ignoring stored server_url: {error}[/yellow]")
            existing = ""
        else:
            console.print(f"  Existing config: [cyan]{existing}[/cyan]. Press Enter to keep, or pick a different "
                          "option below.")
    table = Table(show_header=True, header_style="bold", box=None, padding=(0, 2))
    table.add_column("#", style="cyan", width=4)
    table.add_column("Region / endpoint")
    for i, (label, _url) in enumerate(_REGIONS, 1):
        table.add_row(str(i), label)
    custom = len(_REGIONS) + 1
    table.add_row(str(custom), "Self-hosted / custom URL")
    console.print(table)
    prompt = f"  Select region [1-{custom}]" + (" (Enter to keep current)" if existing else "")
    index = _pick(console, prompt + ": ", custom, allow_empty=bool(existing),
                  empty_message="  [red]Enter a number.[/red]")
    if index == 0:
        return existing
    if index <= len(_REGIONS):
        return _REGIONS[index - 1][1]
    while True:
        typed = console.input("  Enter your Bitwarden server URL (e.g. https://vault.example.com): ").strip()
        if not typed:
            console.print("  [red]Empty URL, aborting.[/red]")
            return None
        try:
            return bws.endpoint(typed)
        except bws.SecretsError as error:  # typed: try again rather than abort setup
            console.print(f"  [red]{error}[/red]")


def _fetch_status(name: str, token_env: str, overrides: bool, environ: Mapping[str, str]) -> str:
    if name == token_env:
        return "[dim]bootstrap token — never overrides itself[/dim]"
    if environ.get(name):
        return ("[yellow]already set in env (will be overwritten)[/yellow]" if overrides
                else "[yellow]already set in env (will be kept)[/yellow]")
    return "[green]new[/green]"


def _save(ctx: Context[object], section: str, values: Mapping[str, object]) -> None:
    """Write `secrets.<section>` keys as `main`'s save leaves them: a key the file already names is set; a new one only
    when it differs from the default (its wizard fills in defaults it never writes)."""
    own = _own(ctx, section)
    defaults = _defaults().get("secrets", {})
    default = defaults.get(section, {}) if isinstance(defaults, dict) else {}
    keep = {key: value for key, value in values.items()
            if key in own or not isinstance(default, dict) or default.get(key) != value}

    def write(doc: Document) -> None:
        for key, value in keep.items():
            doc.set(("secrets", section, key), value)

    ConfigStore(ctx.home.path).update(write)


def _defaults() -> dict[str, object]:
    return layers.effective({}, lookup=lambda _name: None)


@_asking
def bitwarden_setup(ctx: Context[BwSetup]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    args = ctx.args
    environ = effective.secrets(ctx)
    console.print(Panel.fit(
        "[bold]Bitwarden Secrets Manager setup[/bold]\n\n"
        "Need an access token? In the Bitwarden web app:\n"
        "  Secrets Manager → Machine accounts → [your account] →\n"
        "  Access tokens → Create access token\n\n"
        "Copy the token (starts with [cyan]0.[/cyan]…) — it cannot be retrieved later.",
        border_style="cyan"))
    if not sys.stdin.isatty():
        provided = {"--access-token": args.access_token,
                    "--server-url": (args.server_url or "").strip() or environ.get("BWS_SERVER_URL", ""),
                    "--project-id": args.project_id}
        missing = [flag for flag, value in provided.items() if not (value and value.strip())]
        if missing:
            console.print(
                f"  [red]Non-interactive mode (no TTY) requires all setup flags.[/red]\n"
                f"  Missing: {', '.join(missing)}\n\n"
                "  Usage:\n"
                "    hermes secrets bitwarden setup \\\n"
                "      --access-token '0.xxx' \\\n"
                "      --server-url 'https://vault.bitwarden.com' \\\n"
                "      --project-id 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx'")
            return 1
    _step(console, 1, "Install the bws CLI")
    try:
        binary = bws.find(ctx.home.path, environ)
        if binary is None:
            console.print("  No bws on PATH — downloading…")
            binary = bws.install(ctx.home.path, environ, verify=True)
    except bws.SecretsError as error:
        console.print(f"  [red]✗ Could not install bws: {_safe(str(error))}[/red]")
        console.print("  Manual install: https://github.com/bitwarden/sdk-sm/releases")
        return 1
    console.print(f"  [green]✓[/green] {binary}  ({sources.helper_version(binary, environ)})")
    settings = _settings(ctx, environ)
    section = settings.bitwarden
    token_env = section.access_token_env or "BWS_ACCESS_TOKEN"
    _step(console, 2, "Provide your access token")
    token = (args.access_token or "").strip() or _secret(f"  Paste access token ({token_env}): ")
    if not token:
        console.print("  [red]Empty token, aborting.[/red]")
        return 1
    if not token.startswith("0."):
        console.print(_NOT_BSM_TOKEN_CONTINUING)
    _step(console, 3, "Pick a Bitwarden region")
    server = _region(console, args.server_url, environ, section.server_url)
    if server is None:
        return 1
    console.print(f"  [green]✓[/green] using {server}" if server
                  else "  [green]✓[/green] using bws default (US Cloud, https://vault.bitwarden.com)")
    project_id = (args.project_id or "").strip()
    given = bool(project_id)
    if not given:
        _step(console, 4, "Pick a project")
        found = bws.projects(binary, token, environ, server)
        _probe(console, found)
        if found.found is None:
            return 1
        if not found.found:
            console.print("  [yellow]No projects visible to this machine account.[/yellow]")
            console.print("  In the Bitwarden web app, open the machine account → Projects tab and grant it access to "
                          "at least one project.")
            return 1
        table = Table(show_header=True, header_style="bold")
        table.add_column("#", style="cyan", width=4)
        table.add_column("Name")
        table.add_column("ID", style="dim")
        for i, project in enumerate(found.found, 1):
            table.add_row(str(i), _safe(str(project.get("name", "?"))), _safe(str(project.get("id", "?"))))
        console.print(table)
        project_id = str(found.found[_pick(console, f"  Select project [1-{len(found.found)}]: ",
                                           len(found.found)) - 1]["id"])
    _step(console, 4 if given else 5, "Test fetch")
    try:
        pulled = bws.pull(ctx.home.path, environ, access_token=token, project=bws.project(project_id),
                          server_url=server)
    except bws.SecretsError as error:
        console.print(f"  [red]✗ Fetch failed: {_safe(str(error))}[/red]")
        return 1
    if not pulled.secrets:
        console.print("  [yellow]Fetch succeeded but the project has no secrets.[/yellow]")
    else:
        preserve = sources.preserved(settings)
        table = Table(show_header=True, header_style="bold")
        table.add_column("Name", style="cyan")
        table.add_column("Status")
        for name in sorted(pulled.secrets):
            overrides = section.override_existing and name not in preserve
            table.add_row(_safe(name), _fetch_status(name, token_env, overrides, environ))
        console.print(table)
    for warning in pulled.warnings:
        console.print(f"  [yellow]warning:[/yellow] {_safe(warning)}")
    store = ConfigStore(ctx.home.path)
    store.set_secret(token_env, token)
    console.print(f"  [green]✓[/green] access token stored in {store.env_path} as {token_env}")
    _save(ctx, "bitwarden", {"enabled": True, "project_id": project_id, "server_url": server})
    console.print()
    console.print("[green]✓ Bitwarden Secrets Manager is enabled.[/green]  Secrets will be pulled at the start of "
                  "every Hermes process.")
    console.print("  Status:  [cyan]hermes secrets bitwarden status[/cyan]\n"
                  "  Refresh: [cyan]hermes secrets bitwarden sync[/cyan]\n"
                  "  Disable: [cyan]hermes secrets bitwarden disable[/cyan]")
    return 0


def onepassword_setup(ctx: Context[OpSetup]) -> int:
    if _elsewhere(ctx):
        return 1
    console = Console()
    args = ctx.args
    environ = effective.secrets(ctx)
    console.print(Panel.fit(
        "[bold]1Password secret source setup[/bold]\n\n"
        "Hermes resolves [cyan]op://vault/item/field[/cyan] references through your\n"
        "already-installed, already-authenticated 1Password CLI (`op`).\n\n"
        f"Don't have it yet? Install + sign in: [cyan]{_OP_DOCS}[/cyan]",
        border_style="cyan"))
    section = _settings(ctx, environ).onepassword
    writes: dict[str, object] = {}
    console.print()
    console.print("[bold]Step 1[/bold]  Locate the op CLI")
    pinned = (args.binary_path or section.binary_path or "").strip()
    op = sources.op_binary(pinned, environ)
    if op is None:
        console.print(f"  [red]✗ {pinned} is not an executable op binary.[/red]" if pinned
                      else "  [red]✗ op not found on PATH.[/red]")
        console.print(f"  Install the 1Password CLI: {_OP_DOCS}")
        return 1
    console.print(f"  [green]✓[/green] {op}  ({sources.helper_version(op, environ)})")
    if pinned:
        writes["binary_path"] = pinned
    account = section.account
    if args.account and args.account.strip():
        account = writes["account"] = args.account.strip()
        console.print(f"  Account: [cyan]{account}[/cyan]")
    console.print()
    console.print("[bold]Step 2[/bold]  Authentication")
    token_env = (args.token_env or section.service_account_token_env or "OP_SERVICE_ACCOUNT_TOKEN").strip()
    writes["service_account_token_env"] = token_env
    token = (args.token or "").strip()
    store = ConfigStore(ctx.home.path)
    if token:
        console.print("  Verifying service-account token with `op whoami`…")
        probe = sources.whoami(op, account, environ, token=token)
        if not probe.identity:
            failure = (f"Could not verify the token: op did not run ({_safe(probe.detail)})" if not probe.ran
                       else f"op did not accept the token: {_safe(probe.detail)}")
            console.print(f"  [red]✗ {failure} — nothing was changed.[/red]")
            return 1
        console.print(f"  [green]✓[/green] token accepted ({_safe(probe.identity)})")
        store.set_secret(token_env, token)
        console.print(f"  [green]✓[/green] service-account token stored in {store.env_path} as {token_env}")
    elif environ.get(token_env):
        console.print(f"  [green]✓[/green] using service-account token from {token_env}")
    elif who := sources.whoami(op, account, environ).identity:
        console.print(f"  [green]✓[/green] using existing op session ({_safe(who)})")
    else:
        console.print("  [yellow]No service-account token and no active op session detected.[/yellow]\n"
                      "  Either run [cyan]op signin[/cyan] (desktop/interactive) or set a service-account token in "
                      f"{token_env}, then re-run status.")
    writes["enabled"] = True
    _save(ctx, "onepassword", writes)
    console.print()
    console.print("[green]✓ 1Password secret source is enabled.[/green]")
    console.print("  Map credentials:  [cyan]hermes secrets onepassword set OPENAI_API_KEY \"op://Private/OpenAI/api "
                  "key\"[/cyan]\n"
                  "  Preview:          [cyan]hermes secrets onepassword sync[/cyan]\n"
                  "  Status:           [cyan]hermes secrets onepassword status[/cyan]")
    return 0
