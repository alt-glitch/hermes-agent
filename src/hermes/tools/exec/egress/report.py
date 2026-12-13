"""The egress firewall's status as words: the rows `hermes egress status` lays out in a table, and the plain text
`/status` appends (`main`'s `proxy_cli.format_status_text` and `egress_status_section`).

`/status` shows the section only where the proxy is enabled or set up, so the many users who never set egress up
see no extra noise; the checks for that are file and config reads, before the binary is asked its version.
"""

from collections.abc import Callable, Mapping
from pathlib import Path

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import ProxySection
from hermes.core.redact.vocab import mask_secret
from hermes.tools.exec.egress import daemon, providers
from hermes.tools.exec.egress.daemon import Status
from hermes.tools.exec.egress.state import ProxyState, read_mappings


def rows(proxy: ProxySection, found: Status, *, yes_no: Callable[[bool], str], dim: Callable[[str], str],
         text: Callable[[str], str] = str) -> list[tuple[str, str]]:
    """`(label, value)` in `main`'s order; *text* wraps outside text (paths, versions), *dim* the placeholders."""
    return [
        ("Enabled", yes_no(proxy.enabled)),
        ("Binary", text(str(found.binary)) if found.binary else dim("(missing)")),
        ("Binary version", text(found.binary_version) if found.binary_version else dim("(unknown)")),
        ("Config", text(str(found.config)) if found.config else dim("(not generated)")),
        ("CA cert", text(str(found.ca_cert)) if found.ca_cert else dim("(not generated)")),
        ("Tunnel port", str(found.tunnel_port)),
        ("Process", f"pid {found.pid}" if found.pid else dim("(stopped)")),
        ("Listening", yes_no(found.listening)),
        ("Credential src", text(proxy.credential_source)),
        ("Docker enforce", yes_no(proxy.enforce_on_docker)),
    ]


def settings(home: Path, environ: Mapping[str, str], started: Mapping[str, object]) -> ProxySection:
    """`proxy.*` as config.yaml says now (`hermes egress setup` may have run since the session started); the
    config the session *started* with when config.yaml cannot be read."""
    try:
        return ConfigStore(home).load(lookup=environ.get).view(ProxySection)
    except Unreadable:
        return ProxySection.of(started)


def status_text(home: Path, environ: Mapping[str, str], started: Mapping[str, object], *,
                show_tokens: bool = False) -> str:
    """The plain-text status: rows, scope, token mappings, providers the proxy cannot cover (credentials set in
    *environ*) and what to do next."""
    proxy = settings(home, environ, started)
    found = daemon.status(home, environ, with_version=True)
    lines = ["Egress proxy status", ""]
    lines += [f"{label}: {value}" for label, value in
              rows(proxy, found, yes_no=lambda v: "yes" if v else "no", dim=lambda t: t)]
    lines.append("Scope: Docker backend only in this release")
    if mappings := read_mappings(ProxyState.of(home)):
        lines += ["", "Token mappings:"]
        for m in mappings:
            token = m.proxy_token if show_tokens else mask_secret(m.proxy_token)
            lines.append(f"  - {m.real_env_name}: {token} ({', '.join(m.upstream_hosts)})")
    if missed := providers.uncovered(name for name, value in environ.items() if value):
        lines += ["", "Uncovered providers (real credentials still visible inside the sandbox):"]
        lines += [f"  - {name}" for name in missed]
    if proxy.enabled and not found.configured:
        lines += ["", "Next: run `hermes egress setup` to mint tokens and write proxy.yaml."]
    elif proxy.enabled and not (found.pid and found.listening):
        lines += ["", "Next: run `hermes egress start` before launching Docker sandboxes."]
    return "\n".join(lines)


def status_section(home: Path, environ: Mapping[str, str], started: Mapping[str, object]) -> list[str]:
    """`/status`'s trailing egress lines (a blank line first), or none when egress is neither enabled nor set up."""
    files = ProxyState.of(home)
    if not ((files.config.exists() and files.ca_cert.exists()) or settings(home, environ, started).enabled):
        return []
    return ["", *status_text(home, environ, started).splitlines()]
