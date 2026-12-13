"""`hermes egress install | setup | start | stop | restart | reload | status | disable | config`: the iron-proxy
egress firewall (`hermes.tools.exec.egress`), worded and laid out as `main`'s `hermes_cli/proxy_cli.py`.

Text from outside (an exception, a path, Bitwarden's error) is escaped before Rich renders it, so a `[...]` in
it is shown, not read as markup (`main` 1fcaeb0ab3, 41e93c0100).
"""

import shutil
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from hermes.cli.commands.config import effective
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import ProxySection, SecretsBitwardenSection
from hermes.core.config.yaml import MISSING, Document
from hermes.core.redact.vocab import mask_secret
from hermes.tools.exec.egress import bitwarden, daemon, providers, state
from hermes.tools.exec.egress.daemon import Status
from hermes.tools.exec.egress.providers import TokenMapping
from hermes.tools.exec.egress.state import EgressError, ProxyState
from pm import InstallError

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.egress import Setup, StatusArgs
    from hermes.core.config.store import Config

_FAILURES = (EgressError, InstallError, OSError)


def _proxy(config: Config) -> ProxySection:
    return config.view(ProxySection)


def _bitwarden(config: Config) -> SecretsBitwardenSection:
    return config.view(SecretsBitwardenSection)


def _store(ctx: Context[object]) -> ConfigStore:
    return ConfigStore(ctx.home.path)


def install(ctx: Context[object]) -> int:
    console = Console()
    try:
        binary = daemon.install(ctx.home.path, ctx.environ)
    except _FAILURES as error:
        console.print(f"[red]✗ install failed:[/red] {escape(str(error))}")
        console.print("  Manual install: https://github.com/ironsh/iron-proxy/releases")
        return 1
    console.print(f"[green]✓[/green] installed {escape(str(binary))}  "
                  f"{escape(daemon.version(binary, ctx.environ) or '(version unknown)')}")
    return 0


# -- setup ----------------------------------------------------------------------------------------------


def setup(ctx: Context[Setup]) -> int:
    """Four steps; each prints its own and returns None to stop the wizard."""
    console = Console()
    console.print(Panel.fit(
        "[bold]iron-proxy setup[/bold]\n\n"
        "Routes outbound sandbox traffic through a local TLS-intercepting\n"
        "proxy so prompt-injected agents never see real provider API keys.\n\n"
        "[dim]Project: https://github.com/ironsh/iron-proxy  (Apache-2.0)[/dim]",
        border_style="cyan",
    ))
    home, environ = ctx.home.path, ctx.environ
    proxy_state = ProxyState.of(home)
    if not _setup_binary(console, home, environ):
        return 1
    ca = _setup_ca(console, proxy_state)
    if ca is None:
        return 1
    mappings = _setup_tokens(console, ctx, proxy_state)
    if mappings is None:
        return 1
    if not _setup_config(console, ctx, proxy_state, mappings, ca):
        return 1
    _setup_restart(console, ctx)
    console.print()
    console.print("[green]✓ iron-proxy is configured.[/green]  Sandboxes will route outbound traffic through it.")
    console.print(
        "  Start:   [cyan]hermes egress start[/cyan]\n"
        "  Restart: [cyan]hermes egress restart[/cyan]  (after any re-setup)\n"
        "  Reload:  [cyan]hermes egress reload[/cyan]   (apply ruleset edits in-place, no restart)\n"
        "  Status:  [cyan]hermes egress status[/cyan]\n"
        "  Stop:    [cyan]hermes egress stop[/cyan]\n"
        "  Disable: [cyan]hermes egress disable[/cyan]"
    )
    return 0


def _step(console: Console, number: int, title: str) -> None:
    console.print()
    console.print(f"[bold]Step {number}[/bold]  {title}")


def _setup_binary(console: Console, home: Path, environ: Mapping[str, str]) -> bool:
    _step(console, 1, "Install the iron-proxy binary")
    try:
        binary = daemon.find_binary(home, environ)
        if binary is None:
            console.print("  No iron-proxy on PATH — downloading…")
            binary = daemon.install(home, environ)
    except _FAILURES as error:
        console.print(f"  [red]✗ install failed: {escape(str(error))}[/red]")
        return False
    console.print(f"  [green]✓[/green] {escape(str(binary))}  "
                  f"{escape(daemon.version(binary, environ) or '(version unknown)')}")
    return True


def _setup_ca(console: Console, proxy_state: ProxyState) -> tuple[Path, Path] | None:
    _step(console, 2, "Generate a CA cert")
    try:
        ca = state.ensure_ca(proxy_state)
    except _FAILURES as error:
        console.print(f"  [red]✗ CA generation failed: {escape(str(error))}[/red]")
        return None
    console.print(f"  [green]✓[/green] {escape(str(ca[0]))}")
    return ca


def _bitwarden_names(console: Console, ctx: Context[object], secrets: Mapping[str, str]) -> list[str] | None:
    """The secret names Bitwarden holds, for `--from-bitwarden`; None (after saying why) on any failure, so the
    wizard stops instead of quietly reading the host's environment."""
    bw = _bitwarden(effective.config(ctx, "hermes egress setup"))
    if not bw.enabled:
        console.print("  [red]✗ --from-bitwarden requested but secrets.bitwarden.enabled is false.[/red]")
        console.print("  Run `hermes secrets bitwarden setup` first, or omit --from-bitwarden.")
        return None
    token_env = bw.access_token_env or "BWS_ACCESS_TOKEN"
    token = secrets.get(token_env, "").strip()
    if not token:
        console.print(f"  [red]✗ --from-bitwarden requested but {escape(token_env)} is not set in the "
                      "environment.[/red]")
        return None
    try:
        names = list(bitwarden.fetch(ctx.home.path, ctx.environ, access_token=token,
                                     project=bitwarden.project(bw.project_id or ""), server_url=bw.server_url or ""))
    except _FAILURES as error:
        console.print(f"  [red]✗ Could not enumerate Bitwarden secrets: {escape(str(error))}[/red]")
        console.print("  Either fix the Bitwarden config and retry, or rerun setup without --from-bitwarden (the "
                      "proxy will read secrets from the host process env at start time).")
        return None
    if not names:
        console.print("  [red]✗ Bitwarden returned an empty secrets list.[/red]\n"
                      "  Check the project_id in secrets.bitwarden and the BWS access-token's project scope.")
        return None
    console.print(f"  Pulled {len(names)} env names from Bitwarden.")
    return names


def _prompt(text: str) -> str:
    """`input()` lowered and stripped; a closed stdin reads as an empty answer."""
    try:
        return input(text).strip().lower()
    except EOFError:
        return ""


def _setup_tokens(console: Console, ctx: Context[Setup], proxy_state: ProxyState) -> list[TokenMapping] | None:
    """Discover the providers, keep existing tokens unless rotating, show the table."""
    _step(console, 3, "Mint proxy tokens for known providers")
    names: list[str]
    if ctx.args.from_bitwarden:
        found = _bitwarden_names(console, ctx, effective.secrets(ctx))
        if found is None:
            return None
        names = found
    else:
        # The launch environment with the profile's .env over it, as `main`'s process has it after boot loads .env.
        names = [n for n, v in effective.secrets(ctx).items() if v]
    discovered = providers.discover(names)
    existing = state.read_mappings(proxy_state)
    rotate = ctx.args.rotate_tokens
    if rotate and existing:
        # Rotation cannot be undone for running sandboxes: confirm on a terminal.
        if sys.stdin.isatty():
            console.print("[yellow]⚠[/yellow]  --rotate-tokens will invalidate proxy tokens in every running Hermes "
                          "sandbox.  They will start 401-ing against upstreams until restarted.")
            if _prompt("Type 'rotate' to confirm: ") != "rotate":
                console.print("[yellow]Cancelled.[/yellow]")
                return None
        try:
            if proxy_state.mappings.exists():
                backup = proxy_state.root / f"mappings.json.rotated-{datetime.now().strftime('%Y%m%dT%H%M%S')}"
                shutil.copy2(proxy_state.mappings, backup)
                console.print(f"  [dim]backup: {escape(str(backup))}[/dim]")
        except OSError as error:
            console.print(f"  [yellow]Could not back up mappings before rotation: {escape(str(error))}[/yellow]")
    elif rotate:
        console.print("[dim]Note: --rotate-tokens is a no-op on first-time setup (no existing tokens to rotate).[/dim]")
    mappings = providers.merge(existing, discovered, rotate=rotate)
    if not mappings:
        console.print("  [yellow]No known provider API keys found in env/Bitwarden.[/yellow]")
        console.print("  Set at least one of these and rerun setup:")
        for name in sorted(providers.BEARER_NAMES):
            console.print(f"    - {name}")
        return None
    # Recognized providers the proxy cannot swap still work; they just bypass the isolation, so say so.
    if missed := providers.uncovered(names):
        console.print()
        console.print("  [yellow]⚠[/yellow]  Detected provider env vars that the proxy does not yet cover:")
        for name in missed:
            console.print(f"    - {name}")
        console.print("  [dim]These providers use request signing or SDK-minted OAuth (SigV4, service-account "
                      "files) and will hold real credentials inside the sandbox.  Egress isolation is INCOMPLETE for "
                      "these.[/dim]")
    console.print(_mappings_table(mappings, "Provider env", "Upstream hosts", show_tokens=False))
    return mappings


def _setup_config(console: Console, ctx: Context[Setup], proxy_state: ProxyState, mappings: list[TokenMapping],
                  ca: tuple[Path, Path]) -> bool:
    """proxy.yaml and mappings.json, then the `proxy` settings in config.yaml."""
    _step(console, 4, "Write config and persist mappings")
    proxy = _proxy(effective.config(ctx, "hermes egress setup"))
    requested = ctx.args.tunnel_port
    if requested is not None and not 1 <= requested <= 65534:
        # 0 is no listener, and port+1 is the plain-HTTP one: an error, never a quiet default.
        console.print("  [red]✗ --tunnel-port must be between 1 and 65534 (the plain-HTTP listener uses port+1).[/red]")
        return False
    tunnel_port = requested if requested is not None else proxy.tunnel_port
    extra = [h for h in proxy.extra_allowed_hosts if isinstance(h, str)]
    allowed = [*providers.DEFAULT_ALLOWED_HOSTS, *(h for h in extra if h not in providers.DEFAULT_ALLOWED_HOSTS)]
    audit_ok = True
    try:
        state.ensure_audit_log(proxy_state)
    except EgressError as error:  # v0.39 never writes it: a warning, not a stop
        audit_ok = False
        console.print(f"  [yellow]⚠ {escape(str(error))}[/yellow]")
    deny = proxy.upstream_deny_cidrs
    listen = state.listen_address(tunnel_port, linux=daemon.linux(), bridge=state.docker_bridge_ip())
    config = state.build_config(mappings, ca_cert=ca[0], ca_key=ca[1], listen=listen, tunnel_port=tunnel_port,
                                allowed_hosts=allowed,
                                deny_cidrs=[c for c in deny if isinstance(c, str)] if isinstance(deny, list) else None)
    config_path = state.write_config(proxy_state, config)
    mappings_path = state.write_mappings(proxy_state, mappings)
    # The config enables the loopback management listener (`egress reload`), whose key must exist at start.
    state.ensure_management_token(proxy_state)
    console.print(f"  [green]✓[/green] config:   {escape(str(config_path))}")
    console.print(f"  [green]✓[/green] mappings: {escape(str(mappings_path))}")
    if audit_ok:
        console.print(f"  [green]✓[/green] audit log: {escape(str(proxy_state.audit_log))} [dim](reserved — not "
                      "written by iron-proxy v0.39; per-request records land in iron-proxy.log)[/dim]")
    previous = _store(ctx).user().get("proxy")
    source = previous.get("credential_source") if isinstance(previous, dict) else None
    # Never downgrade credential_source on a re-run: bitwarden stays unless --no-bitwarden says otherwise.
    if ctx.args.from_bitwarden:
        source = "bitwarden"
    elif ctx.args.no_bitwarden:
        if source == "bitwarden":
            console.print("[yellow]Switched credential_source from bitwarden to env.[/yellow]")
        source = "env"
    elif source == "bitwarden":
        console.print("[dim]Keeping credential_source=bitwarden from existing config. Pass --no-bitwarden to switch "
                      "to env-based credentials.[/dim]")
    else:
        source = "env"

    def change(doc: Document) -> None:
        # Only what setup decides; a default (credential_source env) is written only over an explicit value.
        doc.set(("proxy", "enabled"), True)
        doc.set(("proxy", "tunnel_port"), tunnel_port)
        if source != "env" or doc.get(("proxy", "credential_source")) is not MISSING:
            doc.set(("proxy", "credential_source"), source)

    _store(ctx).update(change)
    return True


def _setup_restart(console: Console, ctx: Context[Setup]) -> None:
    """A running daemon is stopped (its config or tokens changed); --restart starts it again, --no-restart never
    does, neither asks on a terminal and restarts otherwise. First-time setup never starts one."""
    home, environ = ctx.home.path, ctx.environ
    was_running = daemon.status(home, environ).pid is not None
    if was_running:
        daemon.stop(home)
    wanted = ctx.args.restart
    if wanted is not None:
        restart = wanted
    elif was_running:
        restart = (_prompt("  Restart the running proxy now with the new config? [Y/n] ") in ("", "y", "yes")
                   if sys.stdin.isatty() else True)
    else:
        restart = False
    if restart:
        proxy = _proxy(effective.config(ctx, "hermes egress setup"))
        try:
            started = _start(ctx, proxy)
        except _FAILURES as error:
            console.print(f"  [yellow]⚠ could not start iron-proxy with the new config: {escape(str(error))}[/yellow]")
            console.print("  Run [cyan]hermes egress start[/cyan] manually before launching new Docker sandboxes.")
            return
        heard = "listening" if started.listening else "not yet listening"
        verb = "restarted" if was_running else "started"
        console.print(f"  [green]✓[/green] {verb} iron-proxy with the new config (pid={started.pid}, "
                      f"port={started.tunnel_port}, {heard})")
    elif was_running:
        console.print("  [yellow]⚠ stopped the running iron-proxy; config or tokens changed.  Run [cyan]hermes egress "
                      "restart[/cyan] (or [cyan]start[/cyan]) before launching new Docker sandboxes.[/yellow]")


# -- start, stop, restart, reload -------------------------------------------------------------------------


def _refuse(console: Console, reason: str, hint: str) -> int:
    console.print(f"[red]✗ Refusing to start: {escape(reason)}[/red]")
    console.print(f"  {escape(hint)}")
    return 1


def _daemon_sources(ctx: Context[object], proxy: ProxySection) -> tuple[dict[str, str], dict[str, str]]:
    """(where the daemon's mapped credentials are read: the launch environment with the profile's .env over it,
    as `main`'s process has them; Bitwarden's fresh values for the mapped names under `credential_source:
    bitwarden`, which win)."""
    environ = effective.secrets(ctx)
    bw = _bitwarden(effective.config(ctx, "hermes egress start"))
    if proxy.credential_source != "bitwarden" or not bw.enabled:
        return environ, {}
    needed = {m.real_env_name for m in state.read_mappings(ProxyState.of(ctx.home.path))}
    token = environ.get(bw.access_token_env or "BWS_ACCESS_TOKEN", "").strip()
    fallback = proxy.allow_env_fallback
    if not (token and bw.project_id):
        if fallback:
            return environ, {}
        raise EgressError("credential_source=bitwarden but the access-token env or project_id is empty.  Either set "
                          "both, switch to credential_source: env, or set `proxy.allow_env_fallback: true` to opt "
                          "into the legacy fallback behaviour.")
    fresh = bitwarden.fetch(ctx.home.path, ctx.environ, access_token=token, project=bitwarden.project(bw.project_id),
                            server_url=bw.server_url or "")
    missing = sorted(needed - set(fresh))
    if missing and not fallback:
        raise EgressError(f"Bitwarden refresh did not return secrets for {missing}.  Either add the secrets to your "
                          "BWS project, switch to credential_source: env via `hermes egress setup --no-bitwarden`, or "
                          "set `proxy.allow_env_fallback: true` in config.yaml to opt into the legacy host-env "
                          "fallback.")
    return environ, {n: fresh[n] for n in needed if n in fresh}


def _start(ctx: Context[object], proxy: ProxySection) -> Status:
    environ, fresh = _daemon_sources(ctx, proxy)
    return daemon.start(ctx.home.path, environ, install_if_missing=proxy.auto_install, secrets=fresh)


def start(ctx: Context[object]) -> int:
    console = Console()
    config = effective.config(ctx, "hermes egress start")
    proxy = _proxy(config)
    if not proxy.enabled:
        console.print("[yellow]proxy.enabled is false — run `hermes egress setup` first.[/yellow]")
        return 1
    bw = _bitwarden(config)
    bitwarden_mode = proxy.credential_source == "bitwarden"
    refresh = bitwarden_mode and bw.enabled
    # Bitwarden chosen but switched off: quietly starting on the host's environment is the failure that mode
    # exists to prevent, so refuse unless the documented escape hatch is set.
    if bitwarden_mode and not refresh:
        if not proxy.allow_env_fallback:
            return _refuse(console, "proxy.credential_source is 'bitwarden' but secrets.bitwarden is disabled or "
                                    "missing.",
                           "Re-enable it (`secrets.bitwarden.enabled: true`), switch back to env credentials with "
                           "`hermes egress setup --no-bitwarden`, or set `proxy.allow_env_fallback: true` to opt into "
                           "the host-env fallback.")
        console.print("[yellow]⚠ credential_source=bitwarden but secrets.bitwarden is disabled or missing — falling "
                      "back to host-env secrets (allow_env_fallback=true).  Rotated Bitwarden keys will NOT "
                      "propagate.[/yellow]")
    if refresh:
        token_env = bw.access_token_env or "BWS_ACCESS_TOKEN"
        if not effective.secrets(ctx).get(token_env, "").strip():
            return _refuse(console, f"credential_source=bitwarden but {token_env} is not set in the environment.",
                           "Either export the access token, or run `hermes egress setup --no-bitwarden` to switch "
                           "back to env-based credentials.")
        if not bw.project_id:
            return _refuse(console, "credential_source=bitwarden but secrets.bitwarden.project_id is empty.",
                           "Run `hermes secrets bitwarden setup` to configure the project, or switch back via "
                           "`hermes egress setup --no-bitwarden`.")
    try:
        started = _start(ctx, proxy)
    except _FAILURES as error:
        console.print(f"[red]✗ failed to start iron-proxy:[/red] {escape(str(error))}")
        return 1
    if not started.pid:
        console.print("[red]✗ iron-proxy did not come up cleanly[/red]")
        return 1
    heard = "[green]listening[/green]" if started.listening else "[yellow]not yet listening[/yellow]"
    console.print(f"[green]✓[/green] iron-proxy running  pid={started.pid}  port={started.tunnel_port}  {heard}")
    return 0


def stop(ctx: Context[object]) -> int:
    console = Console()
    if daemon.stop(ctx.home.path):
        console.print("[green]✓[/green] iron-proxy stopped")
    else:
        console.print("[dim]iron-proxy was not running[/dim]")
    return 0


def restart(ctx: Context[object]) -> int:
    """Stop (when running), then `start`, so every credential-source check runs again."""
    if daemon.stop(ctx.home.path):
        Console().print("[dim]stopped the running iron-proxy[/dim]")
    return start(ctx)


def reload(ctx: Context[object]) -> int:
    console = Console()
    try:
        daemon.reload(ctx.home.path)
    except _FAILURES as error:
        console.print(f"[red]✗ reload failed:[/red] {escape(str(error))}")
        return 1
    console.print("[green]✓[/green] iron-proxy ruleset reloaded in-place (no restart, connections preserved)")
    console.print("[dim]Note: new upstream secrets (rotated keys, new providers) still need `hermes egress restart` "
                  "— the daemon reads real credentials from its environment at spawn time.[/dim]")
    return 0


# -- status, disable, config ----------------------------------------------------------------------------


def _rows(proxy: ProxySection, found: Status, yes_no: Callable[[bool], str],
          dim: Callable[[str], str]) -> list[tuple[str, str]]:
    return [
        ("Enabled", yes_no(proxy.enabled)),
        ("Binary", escape(str(found.binary)) if found.binary else dim("(missing)")),
        ("Binary version", escape(found.binary_version) if found.binary_version else dim("(unknown)")),
        ("Config", escape(str(found.config)) if found.config else dim("(not generated)")),
        ("CA cert", escape(str(found.ca_cert)) if found.ca_cert else dim("(not generated)")),
        ("Tunnel port", str(found.tunnel_port)),
        ("Process", f"pid {found.pid}" if found.pid else dim("(stopped)")),
        ("Listening", yes_no(found.listening)),
        ("Credential src", escape(proxy.credential_source)),
        ("Docker enforce", yes_no(proxy.enforce_on_docker)),
    ]


def _mappings_table(mappings: Sequence[TokenMapping], env_header: str, hosts_header: str, *,
                    show_tokens: bool) -> Table:
    table = Table(show_header=True, header_style="bold")
    table.add_column(env_header, style="cyan")
    table.add_column(hosts_header, style="dim")
    table.add_column("Proxy token", style="green")
    for m in mappings:
        token = m.proxy_token if show_tokens else mask_secret(m.proxy_token)
        table.add_row(escape(m.real_env_name), escape(", ".join(m.upstream_hosts)), escape(token))
    return table


def status(ctx: Context[StatusArgs]) -> int:
    console = Console()
    proxy = _proxy(effective.config(ctx, "hermes egress status"))
    found = daemon.status(ctx.home.path, ctx.environ, with_version=True)
    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column("", style="bold")
    table.add_column("")
    for label, value in _rows(proxy, found, lambda v: "[green]yes[/green]" if v else "[dim]no[/dim]",
                              lambda t: f"[dim]{t}[/dim]"):
        table.add_row(label, value)
    console.print(table)
    mappings = state.read_mappings(ProxyState.of(ctx.home.path))
    if mappings:
        console.print()
        console.print("[bold]Token mappings[/bold]")
        console.print(_mappings_table(mappings, "Real env", "Upstream", show_tokens=ctx.args.show_tokens))
        if ctx.args.show_tokens:
            console.print("[yellow]⚠[/yellow]  proxy tokens just printed in full — they may persist in your shell "
                          "history.  Consider clearing it after this command.")
    if missed := providers.uncovered(n for n, v in effective.secrets(ctx).items() if v):
        console.print()
        console.print("[yellow]Uncovered providers[/yellow] (real credentials still visible inside the sandbox):")
        for name in missed:
            console.print(f"  - {name}")
    return 0


def disable(ctx: Context[object]) -> int:
    console = Console()
    if not _proxy(effective.config(ctx, "hermes egress disable")).enabled:
        console.print("[dim]proxy.enabled was already false.[/dim]")
        return 0
    _store(ctx).set(("proxy", "enabled"), False)
    console.print("[green]✓[/green] proxy.enabled set to false")
    # status() checks liveness: a stale pidfile from a crash must not claim the daemon is up.
    if daemon.status(ctx.home.path, ctx.environ).pid is not None:
        console.print("  iron-proxy is still running — stop it with [cyan]hermes egress stop[/cyan] if you want it "
                      "down too.")
    return 0


def config(ctx: Context[object]) -> int:
    console = Console()
    found = daemon.status(ctx.home.path, ctx.environ)
    if found.config is None:
        console.print("[yellow](no config generated — run `hermes egress setup`)[/yellow]")
        return 1
    console.print(escape(str(found.config)))
    return 0
