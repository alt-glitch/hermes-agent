"""`<home>/proxy/`: what `hermes egress setup` writes and the daemon and the Docker backend read.

`ca.crt` (0644) and `ca.key` (0600), `proxy.yaml` (iron-proxy v0.39's schema, 0600: it holds the proxy tokens),
`mappings.json` (the sandbox-side tokens, 0600), `management.token` (the reload API's bearer key, 0600),
`iron-proxy.pid` and `iron-proxy.nonce`, `iron-proxy.log` and the reserved `audit.log`. The directory is 0700.
Every secret file is owner-only from its first byte and never written through a planted link.
"""

import io
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from hermes.core.fs import atomic_write, write_json, write_secret
from hermes.tools.exec.egress.providers import (
    DEFAULT_ALLOWED_HOSTS,
    DEFAULT_TUNNEL_PORT,
    MGMT_PORT_OFFSET,
    TokenMapping,
    mint_token,
)

MGMT_KEY_ENV: Final = "HERMES_IRON_PROXY_MGMT_KEY"
_O_NOFOLLOW: Final = 0 if sys.platform == "win32" else os.O_NOFOLLOW

# Upstream addresses refused whatever the allowlist says (the docs promise cloud metadata is never reachable).
DEFAULT_DENY_CIDRS: Final = (
    "127.0.0.0/8", "::1/128",                                       # loopback
    "169.254.0.0/16", "fe80::/10",                                  # link-local, AWS/GCP/Azure metadata
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",    # RFC1918, IPv6 ULA
    "::ffff:0:0/96",      # IPv4-mapped IPv6: else ::ffff:169.254.169.254 reaches the metadata service
    "100.64.0.0/10",      # RFC6598 CGNAT
    "198.18.0.0/15",      # RFC2544 benchmarking
)


class EgressError(RuntimeError):
    """A step of the egress setup or daemon that cannot go on; the message says what to do."""


@dataclass(frozen=True, slots=True)
class ProxyState:
    """The files of one profile's proxy directory."""

    root: Path

    @classmethod
    def of(cls, home: Path) -> ProxyState:
        return cls(home / "proxy")

    def ensure_dir(self) -> Path:
        """The directory, created 0700 (a pre-existing one is tightened)."""
        self.root.mkdir(parents=True, exist_ok=True)
        with suppress(OSError):
            self.root.chmod(0o700)
        return self.root

    @property
    def config(self) -> Path:
        return self.root / "proxy.yaml"

    @property
    def ca_cert(self) -> Path:
        return self.root / "ca.crt"

    @property
    def ca_key(self) -> Path:
        return self.root / "ca.key"

    @property
    def mappings(self) -> Path:
        return self.root / "mappings.json"

    @property
    def management_token(self) -> Path:
        return self.root / "management.token"

    @property
    def pidfile(self) -> Path:
        return self.root / "iron-proxy.pid"

    @property
    def nonce(self) -> Path:
        return self.root / "iron-proxy.nonce"

    @property
    def log(self) -> Path:
        return self.root / "iron-proxy.log"

    @property
    def audit_log(self) -> Path:
        return self.root / "audit.log"

    @property
    def configured(self) -> bool:
        return self.config.exists() and self.ca_cert.exists()


# -- mappings -----------------------------------------------------------------------------------------


def read_mappings(state: ProxyState) -> list[TokenMapping]:
    """mappings.json's tokens; an unreadable file or entry reads as none (an entry from before header auth gets
    the bearer defaults it was written under)."""
    try:
        payload = json.loads(state.mappings.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    tokens = payload.get("tokens") if isinstance(payload, dict) else None
    out = []
    for item in tokens if isinstance(tokens, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("proxy_token"), str) \
                or not isinstance(item.get("env_name"), str):
            continue
        out.append(TokenMapping(item["proxy_token"], item["env_name"], _strings(item.get("upstream_hosts")),
                                _strings(item.get("match_headers")) or ("Authorization",),
                                _strings(item.get("alias_env_names"))))
    return out


def _strings(value: object) -> tuple[str, ...]:
    return tuple(v for v in value if isinstance(v, str)) if isinstance(value, list) else ()


def write_mappings(state: ProxyState, mappings: Sequence[TokenMapping]) -> Path:
    state.ensure_dir()
    payload = {"version": 1, "tokens": [{
        "proxy_token": m.proxy_token, "env_name": m.real_env_name, "upstream_hosts": list(m.upstream_hosts),
        "match_headers": list(m.match_headers), "alias_env_names": list(m.alias_env_names),
    } for m in mappings]}
    write_json(state.mappings, payload, mode=0o600)
    return state.mappings


# -- small private files ------------------------------------------------------------------------------


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8-sig").strip() or None
    except OSError:
        return None


def ensure_management_token(state: ProxyState) -> str:
    """The management API's bearer key, minted on first use (the daemon refuses to start with it empty)."""
    state.ensure_dir()
    if existing := read_text(state.management_token):
        return existing
    token = mint_token("hermes-mgmt")
    write_secret(state.management_token, token)
    return token


def open_private_append(path: Path, *, strict_chmod: bool) -> int:
    """An append descriptor on *path*, created 0600, refusing a planted symlink; a looser existing file is
    tightened (a failure to tighten is fatal when *strict_chmod*). The caller owns the descriptor."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | _O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        if strict_chmod:
            os.close(fd)
            raise
    return fd


def ensure_audit_log(state: ProxyState) -> None:
    """Pre-create audit.log 0600 (forward compatibility: iron-proxy v0.39 never writes it)."""
    try:
        os.close(open_private_append(state.audit_log, strict_chmod=True))
    except OSError as error:
        raise EgressError(f"Refusing to start: could not pre-create audit log {state.audit_log} with restrictive "
                          f"permissions ({error}).  Move or chmod any existing file at that path and retry.") from error


def ensure_ca(state: ProxyState, *, which: str | None = None) -> tuple[Path, Path]:
    """The proxy's CA (10 years, RSA 4096) through the host's `openssl`, generated once."""
    if state.ca_cert.exists() and state.ca_key.exists():
        return state.ca_cert, state.ca_key
    openssl = which or shutil.which("openssl")
    if openssl is None:
        raise EgressError("openssl not found on PATH. Install OpenSSL (apt: `openssl`, brew: `openssl`) to generate "
                          "the iron-proxy CA cert.")
    state.ensure_dir()
    with tempfile.TemporaryDirectory(prefix="hermes-proxy-ca-") as tmp:
        key, cert = Path(tmp) / "ca.key", Path(tmp) / "ca.crt"
        for argv in ([openssl, "genrsa", "-out", str(key), "4096"],
                     [openssl, "req", "-x509", "-new", "-nodes", "-key", str(key), "-sha256", "-days", "3650",
                      "-subj", "/CN=hermes iron-proxy CA", "-addext", "basicConstraints=critical,CA:TRUE",
                      "-addext", "keyUsage=critical,keyCertSign", "-out", str(cert)]):
            done = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, check=False)
            if done.returncode != 0:
                raise EgressError(f"Command {argv[:2]} returned non-zero exit status {done.returncode}.")
        write_secret(state.ca_key, key.read_bytes())
        atomic_write(state.ca_cert, cert.read_bytes(), mode=0o644)
    return state.ca_cert, state.ca_key


# -- proxy.yaml -----------------------------------------------------------------------------------------


def docker_bridge_ip() -> str | None:
    """docker0's IPv4 address from `ip -4 -o addr show docker0`, validated: an `ip` that reports an unspecified,
    loopback, multicast, reserved, link-local or public address is not believed (a hostile shim must not make
    the proxy listen on 0.0.0.0 or a public interface)."""
    try:
        done = subprocess.run(["ip", "-4", "-o", "addr", "show", "docker0"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    rows = (line.split() for line in done.stdout.splitlines())
    candidate = next((parts[parts.index("inet") + 1].split("/")[0] for parts in rows if "inet" in parts[:-1]), None)
    try:
        address = ipaddress.IPv4Address(candidate or "")
    except ValueError:
        return None
    if (address.is_unspecified or address.is_loopback or address.is_multicast or address.is_reserved
            or address.is_link_local or address.is_global):
        return None
    return str(address)


def listen_address(tunnel_port: int, *, linux: bool, bridge: str | None) -> str:
    """One bind for the tunnel listener: the docker bridge on Linux (what `host.docker.internal` resolves to;
    loopback is unreachable from a container), loopback elsewhere (Docker Desktop forwards it). Never 0.0.0.0:
    a LAN peer holding a leaked sandbox token could spend the operator's quota."""
    if linux and bridge and bridge != "127.0.0.1":
        return f"{bridge}:{tunnel_port}"
    return f"127.0.0.1:{tunnel_port}"


def build_config(mappings: Sequence[TokenMapping], *, ca_cert: Path, ca_key: Path, listen: str,
                 tunnel_port: int = DEFAULT_TUNNEL_PORT, allowed_hosts: Sequence[str] = DEFAULT_ALLOWED_HOSTS,
                 deny_cidrs: Sequence[str] | None = None) -> dict[str, object]:
    """iron-proxy's config (v0.39). Real secrets come from iron-proxy's own environment (`source: env`); a
    request to an allowed host WITHOUT the proxy token is refused (`require`), so a real key sent directly cannot
    cross. Body inspection stays off; `?key=<token>` is swapped. `deny_cidrs` None is the default deny list,
    `[]` turns it off (hermetic tests only)."""
    hosts = list(allowed_hosts)
    for host in (h for m in mappings for h in m.upstream_hosts):
        if host not in hosts:
            hosts.append(host)
    rules = [{
        "source": {"type": "env", "var": m.real_env_name},
        "replace": {"proxy_value": m.proxy_token, "match_headers": list(m.match_headers or ("Authorization",)),
                    "match_query": True, "match_body": False, "require": True},
        "rules": [{"host": h} for h in m.upstream_hosts],
    } for m in mappings]
    bind = listen.rsplit(":", 1)[0] or "127.0.0.1"
    return {
        "dns": {"listen": "127.0.0.1:0", "proxy_ip": "127.0.0.1"},
        "proxy": {
            "tunnel_listen": listen, "http_listen": f"{bind}:{tunnel_port + 1}", "https_listen": "127.0.0.1:0",
            "max_request_body_bytes": 16 * 1024 * 1024, "max_response_body_bytes": 0,
            "upstream_response_header_timeout": "120s",
            "upstream_deny_cidrs": list(DEFAULT_DENY_CIDRS if deny_cidrs is None else deny_cidrs),
        },
        # v0.39 puts metrics on :9090 (the default tunnel port) unless told otherwise.
        "metrics": {"listen": "127.0.0.1:0"},
        # Loopback only: a sandbox must never reach the management surface.
        "management": {"listen": f"127.0.0.1:{tunnel_port + MGMT_PORT_OFFSET}", "api_key_env": MGMT_KEY_ENV},
        "tls": {"ca_cert": str(ca_cert), "ca_key": str(ca_key), "cert_cache_size": 1000, "leaf_cert_expiry_hours": 168},
        "transforms": [{"name": "allowlist", "config": {"domains": hosts}},
                       {"name": "secrets", "config": {"secrets": rules}}],
        "log": {"level": "info"},
    }


def _yaml() -> YAML:
    yaml = YAML(typ="safe", pure=True)
    yaml.default_flow_style = False
    yaml.allow_unicode = True
    yaml.sort_base_mapping_type_on_output = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def write_config(state: ProxyState, config: dict[str, object]) -> Path:
    """proxy.yaml, 0600 from creation (it holds the proxy tokens)."""
    state.ensure_dir()
    out = io.StringIO()
    _yaml().dump(config, out)
    write_secret(state.config, out.getvalue())
    return state.config


_LISTEN: Final = re.compile(r"^(?P<host>.*):(?P<port>\d+)$")


def config_listen(state: ProxyState, section: str, *keys: str) -> tuple[str, int] | None:
    """(host, port) of the first non-empty `proxy.yaml[section][key]`; an empty host is loopback. None when the
    file, the section or the key is missing or unreadable."""
    try:
        data = _yaml().load(state.config.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, YAMLError):
        return None
    block = data.get(section) if isinstance(data, dict) else None
    if not isinstance(block, dict):
        return None
    raw = next((block[k] for k in keys if block.get(k)), None)
    match = _LISTEN.match(raw) if isinstance(raw, str) else None
    return (match["host"] or "127.0.0.1", int(match["port"])) if match else None


def probe_target(state: ProxyState) -> tuple[str, int]:
    """Where a running daemon is probed: the configured tunnel listener (on Linux the docker bridge, where a
    loopback connect would call a healthy daemon down); `http_listen` for configs from before the split."""
    return config_listen(state, "proxy", "tunnel_listen", "http_listen") or ("127.0.0.1", DEFAULT_TUNNEL_PORT)
