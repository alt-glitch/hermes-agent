"""What the Docker backend adds to a container when the egress proxy is on, and what it refuses.

`plan` gives the CA mount, the proxy and CA-bundle variables, the proxy tokens under each provider's variable
names (and aliases) and the host-gateway mapping. Under `proxy.enforce_on_docker` (the default) a half-set-up
proxy refuses the sandbox rather than start it unprotected; with it off it warns and the sandbox runs direct.
The guards refuse the three settings that could undo the proxy inside a container: `docker_forward_env`,
`docker_env` and `docker_extra_args` naming a variable the proxy writes (`main` 578c7aeae4: every name it writes,
not a suffix heuristic), in any case (`main` b534f4b8c8: Windows resolves `-e name` case-insensitively), with
docker's pflag shorthand chains understood (`main` 10c30c8264: `-iteNAME=v` is `-i -t -e NAME=v`).
"""

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from hermes.tools.exec.egress.daemon import Status
from hermes.tools.exec.egress.providers import TokenMapping

log = logging.getLogger("hermes.tools.exec.egress")

LABEL: Final = "hermes-egress"
CONTAINER_CA: Final = "/etc/ssl/certs/hermes-egress-ca.crt"
NODE_OPTIONS_APPEND: Final = "--use-openssl-ca"
_CA_MODE_FLAGS: Final = frozenset({"--use-openssl-ca", "--use-bundled-ca"})
# Variables whose override would weaken or bypass the proxy.
PROXY_CONTROL: Final = frozenset({"HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy",
                                  "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"})
# `docker run` boolean shorthands that may come before a value-taking one in a single-dash chain.
_BOOL_SHORTHANDS: Final = frozenset("ditPq")


class Refused(RuntimeError):
    """The sandbox must not start: the proxy is required (`enforce_on_docker`) and something defeats it."""


@dataclass(frozen=True, slots=True)
class Plan:
    """The container's egress posture. `env` carries NODE_OPTIONS' addition apart (`node_options`), so it is
    appended to the operator's NODE_OPTIONS instead of replacing it."""

    volumes: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    hosts: tuple[str, ...] = ()
    node_options: str = ""
    enforce: bool = True

    @property
    def active(self) -> bool:
        return bool(self.volumes or self.env or self.hosts)

    @property
    def label(self) -> str:
        """The `hermes-egress` label value: a container is reused only under the same posture."""
        if not self.active:
            return "off"
        env = {**self.env, **({"_HERMES_EGRESS_NODE_OPTIONS_APPEND": self.node_options} if self.node_options else {})}
        payload = json.dumps({"volume_args": list(self.volumes), "env_overrides": env, "host_args": list(self.hosts)},
                             sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()[:24]


OFF: Final = Plan()


def plan(*, enabled: bool, enforce: bool, status: Status, mappings: Sequence[TokenMapping]) -> Plan:
    """The plan for a new container, or `Refused` (enforced) / `OFF` with a warning (not enforced) when the
    proxy is enabled but not usable."""
    if not enabled:
        return OFF

    def degraded(message: str) -> Plan:
        if enforce:
            raise Refused(message)
        log.warning("%s — continuing without proxy (enforce_on_docker=false).", message)
        return Plan(enforce=False)

    if not status.configured:
        return degraded("proxy.enabled is true but iron-proxy is not configured. Run `hermes egress setup` to mint "
                        "tokens and write proxy.yaml.")
    if not (status.pid and status.listening):
        return degraded(f"iron-proxy is enabled but not running on port {status.tunnel_port}. Start it with "
                        "`hermes egress start`.")
    if status.ca_cert is None or not status.ca_cert.exists():
        return degraded(f"iron-proxy CA cert vanished from {status.ca_cert}. Re-run `hermes egress setup` to "
                        "regenerate it.")
    if not mappings:
        # Empty or corrupt mappings look like an upstream outage from inside the sandbox (every request 403s).
        return degraded("iron-proxy is configured but mappings.json is empty or corrupt.  Re-run `hermes egress "
                        "setup` to mint provider tokens before starting a sandbox.")
    proxy = f"http://host.docker.internal:{status.tunnel_port}"
    plain = f"http://host.docker.internal:{status.tunnel_port + 1}"
    env = {
        "HTTPS_PROXY": proxy, "https_proxy": proxy, "HTTP_PROXY": plain, "http_proxy": plain,
        # Loopback only, so in-sandbox dev servers and local models bypass the proxy.
        "NO_PROXY": "127.0.0.1,localhost,::1", "no_proxy": "127.0.0.1,localhost,::1",
        # Python's and curl's variables REPLACE the trust store; NODE_EXTRA_CA_CERTS only adds to it.
        "REQUESTS_CA_BUNDLE": CONTAINER_CA, "SSL_CERT_FILE": CONTAINER_CA, "CURL_CA_BUNDLE": CONTAINER_CA,
        "NODE_EXTRA_CA_CERTS": CONTAINER_CA, "HERMES_EGRESS_PROXY": "1",
    }
    for mapping in mappings:
        env[mapping.real_env_name] = mapping.proxy_token
        env[f"HERMES_PROXY_TOKEN_{mapping.real_env_name}"] = mapping.proxy_token
        for alias in mapping.alias_env_names:
            env[alias] = mapping.proxy_token
    return Plan(volumes=("-v", f"{status.ca_cert}:{CONTAINER_CA}:ro"), env=env,
                hosts=("--add-host", "host.docker.internal:host-gateway"), node_options=NODE_OPTIONS_APPEND,
                enforce=enforce)


def critical_names(plan: Plan) -> frozenset[str]:
    """Every variable whose override would weaken the proxy: the control variables, NODE_OPTIONS and each name
    the plan writes (a mapped credential can have any name, AWS_SECRET_ACCESS_KEY included)."""
    return frozenset({*PROXY_CONTROL, "NODE_OPTIONS", *plan.env})


def _guard(message: str, *, enforce: bool, remedy: str, consequence: str) -> None:
    message = f"{message}; enforce_on_docker is {'enabled' if enforce else 'disabled'}."
    if enforce:
        raise Refused(f"{message}  {remedy}")
    log.warning("%s  %s", message, consequence)


def check_forward_env(plan: Plan, forward: Sequence[str]) -> None:
    folded = {n.upper() for n in critical_names(plan)}
    collisions = sorted(n for n in forward if n.upper() in folded)
    if collisions:
        _guard(f"docker_forward_env would inject real egress-protected variables {collisions}", enforce=plan.enforce,
               remedy="Remove these names from docker_forward_env or disable enforce_on_docker to opt out of egress "
                      "isolation.",
               consequence="Explicit docker_forward_env values will override egress tokens.")


def check_docker_env(plan: Plan, user: Mapping[str, str], providers: Sequence[str]) -> None:
    """docker_env may not override a control variable with another value, nor set a mapped provider's variable to
    anything but its token (a real key there bypasses the swap)."""
    def collides(name: str) -> bool:
        if name not in user:
            return False
        if name in providers:
            return name not in plan.env or user[name] != plan.env[name]
        return name in plan.env and user[name] != plan.env[name]

    collisions = sorted(n for n in {*PROXY_CONTROL, *providers} if collides(n))
    if collisions:
        _guard(f"docker_env in config.yaml overrides egress-proxy variables {collisions}", enforce=plan.enforce,
               remedy="Remove these keys from docker_env or disable enforce_on_docker to opt out of egress isolation.",
               consequence="Falling back to docker_env values; sandbox traffic will NOT route through the proxy.")


def _env_flag(arg: str) -> tuple[str, str | None] | None:
    """("env" | "env-file", the value given in the same word or None) when *arg* is a docker env flag under
    pflag parsing, else None."""
    if arg.startswith("--"):
        flag, sep, inline = arg.partition("=")
        return (flag[2:], inline if sep else None) if flag in ("--env", "--env-file") else None
    if not arg.startswith("-"):
        return None
    for position, letter in enumerate(arg[1:]):
        if letter in _BOOL_SHORTHANDS:
            continue
        if letter == "e":
            rest = arg[position + 2:].removeprefix("=")
            return "env", rest or None
        return None
    return None


def extra_args_collisions(args: Sequence[str], critical: frozenset[str]) -> list[str]:
    """The docker_extra_args entries that can override the proxy: an env flag naming a critical variable (any
    case), any --env-file, any --network/--net. pflag stops at `--`; bare words are scanned on, since a long
    flag before them may take them as its value and over-scanning errs toward enforcement."""
    folded = {n.upper() for n in critical}
    found: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break
        parsed = _env_flag(arg)
        if parsed is not None:
            kind, inline = parsed
            if kind == "env-file":
                found.append("--env-file")
            else:
                value = inline if inline is not None else (args[i + 1] if i + 1 < len(args) else "")
                name = value.split("=", 1)[0]
                if name.upper() in folded:
                    found.append(name)
            i += 1 if inline is not None else 2
            continue
        if arg.partition("=")[0] in ("--network", "--net"):
            found.append(arg)
        i += 1
    return sorted(set(found))


def check_extra_args(plan: Plan, args: Sequence[str]) -> None:
    collisions = extra_args_collisions(args, critical_names(plan))
    if collisions:
        _guard(f"docker_extra_args would override egress-proxy controls {collisions}", enforce=plan.enforce,
               remedy="Remove these args or disable enforce_on_docker to opt out of egress isolation.",
               consequence="Extra Docker args may bypass egress isolation.")


def merge_env(user: Mapping[str, str], plan: Plan) -> dict[str, str]:
    """docker_env with the plan's variables: the plan wins under enforcement, docker_env otherwise. The plan's
    NODE_OPTIONS flag is appended to the operator's NODE_OPTIONS, after dropping a conflicting CA-mode flag, so
    Node keeps using the proxy's CA."""
    merged = {**user, **plan.env} if plan.enforce and plan.env else {**plan.env, **user}
    if plan.node_options:
        tokens = merged.get("NODE_OPTIONS", "").split()
        if plan.node_options in _CA_MODE_FLAGS:
            dropped = [t for t in tokens if t in _CA_MODE_FLAGS and t != plan.node_options]
            if dropped:
                log.warning("Overriding conflicting NODE_OPTIONS CA-mode flag(s) %s with egress-required %s to keep "
                            "Node routed through the egress CA store.", dropped, plan.node_options)
            tokens = [t for t in tokens if t not in _CA_MODE_FLAGS or t == plan.node_options]
        if plan.node_options not in tokens:
            tokens.append(plan.node_options)
        merged["NODE_OPTIONS"] = " ".join(tokens).strip()
        if not merged["NODE_OPTIONS"]:
            merged.pop("NODE_OPTIONS")
    return merged
