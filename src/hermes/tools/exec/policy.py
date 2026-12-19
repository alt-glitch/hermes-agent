"""Where commands run: the `terminal.*` settings parsed once into a frozen `TerminalPolicy`, and one
`BackendSpec` row per backend name.

Each setting `terminal.<key>` has an environment twin `TERMINAL_<KEY>` (`backend` <-> `TERMINAL_ENV`).
A key written in config.yaml beats the variable, which beats the default. Reading a policy is pure:
no subprocess, no import of a backend module or a third-party SDK."""

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Any, Protocol

from hermes.core.config.views import ProxySection
from hermes.core.scalars import FALSE_WORDS, TRUE_WORDS
from hermes.tools.exec.grants import permitted

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.tools.registry.types import PluginTerminals

SANDBOX_IMAGE = "nousresearch/hermes-sandbox:desktop"
VERCEL_IMAGE = "vercel/sandbox/universal:latest"
VERCEL_RUNTIMES = ("node24", "node22", "python3.13")
MODAL_MODES = ("auto", "direct", "managed")
_CWD_PLACEHOLDERS = frozenset((".", "auto", "cwd", ""))


class PolicyError(ValueError):
    """A `TERMINAL_*` value that does not parse; the message is the one `main` shows."""


@dataclass(frozen=True, slots=True)
class TerminalPolicy:
    backend: str = "local"
    modal_mode: str = "auto"
    degraded_mode: str = "warn"
    cwd: str = ""                                   # "" = the backend's default directory
    temp_dir: str = ""
    timeout: int = 180
    lifetime_seconds: int = 300                     # an environment unused this long is closed (`main`'s reaper)
    max_foreground_timeout: int = 600
    background_on_timeout: bool = False             # a foreground command still running at its timeout goes on in
                                                    # the background instead of being cut (harness 53; not in main)
    daemon_term_grace_seconds: float = 2.0
    env_passthrough: tuple[str, ...] = ()
    local_persistent: bool = True
    docker_image: str = SANDBOX_IMAGE
    modal_image: str = SANDBOX_IMAGE
    daytona_image: str = SANDBOX_IMAGE
    vercel_image: str = VERCEL_IMAGE
    vercel_runtime: str = ""
    singularity_image: str = f"docker://{SANDBOX_IMAGE}"
    container_cpu: float = 1.0
    container_memory: int = 5120
    container_disk: int = 51200
    container_persistent: bool = True
    docker_forward_env: tuple[str, ...] = ()
    docker_env: tuple[tuple[str, str], ...] = ()
    docker_volumes: tuple[str, ...] = ()
    docker_extra_args: tuple[str, ...] = ()
    docker_mount_cwd_to_workspace: bool = False
    docker_network: bool = True
    docker_shm_size: str = "1g"
    docker_run_as_host_user: bool = False
    docker_snap_compat: bool = False
    docker_shared_container_key: str = ""           # trusted profiles sharing one container (`main` #84671)
    docker_persist_across_processes: bool = True    # False: a conversation never reuses an earlier one's container
    sync_back_max_bytes: int = 2147483648           # the largest archive a remote sandbox's copy brings back
    shell_init_files: tuple[str, ...] = ()          # sourced into the login snapshot (local); none: the defaults
    auto_source_bashrc: bool = True                 # the defaults: ~/.profile, ~/.bash_profile, ~/.bashrc
    ssh_host: str = ""
    ssh_user: str = ""
    ssh_port: int = 22
    ssh_key: str = ""
    persistent_shell: bool = True
    home_mode: str = "auto"                         # HOME for host tool subprocesses (auto, real, profile)
    sandbox_dir: str = ""                           # where a sandboxing backend keeps per-environment state
    # From `proxy.*`, not `terminal.*`: the egress firewall the Docker backend routes a sandbox through.
    egress_enabled: bool = False
    egress_enforce: bool = True

    @property
    def image(self) -> str:
        return {"docker": self.docker_image, "modal": self.modal_image, "daytona": self.daytona_image,
                "vercel_sandbox": self.vercel_image, "singularity": self.singularity_image}.get(self.backend, "")

    @property
    def persists_env(self) -> bool:
        return self.local_persistent if self.backend == "local" else \
            self.persistent_shell if self.backend == "ssh" else True


# Settings read only from the environment, with no config.yaml key.
_ENV_ONLY = {"max_foreground_timeout": "TERMINAL_MAX_FOREGROUND_TIMEOUT",
             "local_persistent": "TERMINAL_LOCAL_PERSISTENT"}
_ENV_NAME = {"backend": "TERMINAL_ENV"}
_FROM_PROXY = frozenset({"egress_enabled", "egress_enforce"})
_LABELS = {int: "integer", float: "number", tuple: "valid JSON", dict: "valid JSON"}


def _env_name(key: str) -> str:
    return _ENV_ONLY.get(key) or _ENV_NAME.get(key) or f"TERMINAL_{key.upper()}"


def _coerce(value: Any, default: Any, name: str, *, from_env: bool) -> Any:
    kind = type(default)
    raw = value
    try:
        if kind is bool:
            text = str(value).strip().lower()
            return True if text in TRUE_WORDS else False if text in FALSE_WORDS else default
        if kind in (int, float):
            return kind(float(value)) if kind is int and not from_env else kind(value)
        if kind is tuple:
            if isinstance(value, str):
                value = json.loads(value) if value.strip() else []
            if isinstance(value, dict):
                return tuple((str(k), str(v)) for k, v in value.items())
            return tuple(str(v) for v in value) if isinstance(value, (list, tuple)) else default
        return str(value).strip()
    except (TypeError, ValueError) as exc:
        if not from_env:
            return default
        raise PolicyError(f"Invalid value for {name}: {raw!r} (expected {_LABELS.get(kind, 'text')}). Check "
                          "~/.hermes/.env or environment variables.") from exc


def policy(config: Config, environ: Mapping[str, str]) -> TerminalPolicy:
    """Parse the terminal settings once. Raises `PolicyError` on a `TERMINAL_*` value that does not parse."""
    written = config.user.get("terminal")
    written = written if isinstance(written, dict) else {}
    merged = config.get("terminal")
    merged = merged if isinstance(merged, dict) else {}
    values: dict[str, Any] = {}
    for f in fields(TerminalPolicy):
        if f.name in _FROM_PROXY:
            continue
        default, env = f.default, _env_name(f.name)
        if f.name not in _ENV_ONLY and written.get(f.name) not in (None, ""):
            values[f.name] = _coerce(written[f.name], default, env, from_env=False)
        elif (environ.get(env) or "").strip():
            values[f.name] = _coerce(environ[env], default, env, from_env=True)
        elif f.name == "persistent_shell" and (environ.get("TERMINAL_SSH_PERSISTENT") or "").strip():
            values[f.name] = _coerce(environ["TERMINAL_SSH_PERSISTENT"], default, "TERMINAL_SSH_PERSISTENT",
                                     from_env=True)
        elif f.name not in _ENV_ONLY and merged.get(f.name) not in (None, ""):
            values[f.name] = _coerce(merged[f.name], default, env, from_env=False)
    for key in ("env_passthrough", "docker_forward_env"):
        if names := values.get(key):
            values[key] = permitted(names, config)
    if "docker_env" in values and isinstance(values["docker_env"], tuple):
        values["docker_env"] = tuple(p for p in values["docker_env"] if isinstance(p, tuple))
    values["backend"] = str(values.get("backend") or "local").strip().lower()
    values["modal_mode"] = values.get("modal_mode", "auto") if values.get("modal_mode") in MODAL_MODES else "auto"
    values["cwd"] = "" if str(values.get("cwd", "")).strip() in _CWD_PLACEHOLDERS else values["cwd"]
    values["home_mode"] = str(values.get("home_mode") or "auto").strip().lower()
    proxy = config.view(ProxySection)
    values["egress_enabled"], values["egress_enforce"] = proxy.enabled, proxy.enforce_on_docker
    return TerminalPolicy(**values)


# --- the backend table -------------------------------------------------------------------------


class Packages(Protocol):
    def available(self, name: str) -> bool: ...

    def supported(self, name: str) -> bool: ...


Which = Callable[[str], str | None]


@dataclass(frozen=True, slots=True)
class BackendSpec:
    """One backend. `check` answers why it cannot run here (None when it can) from configuration,
    PATH and the package provisioner only. `default_cwd` "" means the conversation's directory."""

    name: str
    module: str                     # the module whose `create(policy, setup)` builds it
    default_cwd: str
    isolated: Callable[[TerminalPolicy], bool]
    check: Callable[[TerminalPolicy, Mapping[str, str], Packages, Which], str | None]


def _ok(*_: Any) -> str | None:
    return None


def docker_binary(environ: Mapping[str, str], which: Which) -> str | None:
    explicit = (environ.get("HERMES_DOCKER_BINARY") or "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    return which("docker") or which("podman") or next(
        (p for p in ("/usr/local/bin/docker", "/opt/homebrew/bin/docker",
                     "/Applications/Docker.app/Contents/Resources/bin/docker") if os.access(p, os.X_OK)), None)


def _docker_check(_p: TerminalPolicy, environ: Mapping[str, str], _k: Packages, which: Which) -> str | None:
    if docker_binary(environ, which) is None:
        return "Docker is not installed — no docker executable in PATH or the usual install locations"
    return None


def docker_host_access(p: TerminalPolicy) -> bool:
    """The container sees host files: the cwd is mounted, or a volume names a host path."""
    if p.docker_mount_cwd_to_workspace:
        return True
    for volume in p.docker_volumes:
        source = volume.split(":", 1)[0] if not (len(volume) > 2 and volume[1] == ":") else volume
        if source.startswith(("/", "~", "./", "../")) or (len(source) > 2 and source[1] == ":" and source[2] in "\\/"):
            return True
    return False


def _ssh_check(p: TerminalPolicy, _e: Mapping[str, str], _k: Packages, which: Which) -> str | None:
    if not p.ssh_host or not p.ssh_user:
        return ("the SSH host and user are not configured (TERMINAL_SSH_HOST / TERMINAL_SSH_USER); run `hermes setup "
                "terminal` to enter them or pick the 'local' backend")
    if which("ssh") is None:
        return "SSH is not installed or not in PATH. Install OpenSSH client: apt install openssh-client"
    return None


def _singularity_check(_p: TerminalPolicy, _e: Mapping[str, str], _k: Packages, which: Which) -> str | None:
    if which("apptainer") or which("singularity"):
        return None
    return ("Neither 'apptainer' nor 'singularity' was found in PATH. Install Apptainer "
            "(https://apptainer.org/docs/admin/main/installation.html) or Singularity and ensure the CLI is available.")


def modal_route(p: TerminalPolicy, environ: Mapping[str, str]) -> str | None:
    """"managed", "direct", or None when neither can run."""
    managed = bool((environ.get("TOOL_GATEWAY_USER_TOKEN") or "").strip())
    direct = bool((environ.get("MODAL_TOKEN_ID") or "").strip() and (environ.get("MODAL_TOKEN_SECRET") or "").strip())
    if p.modal_mode == "managed":
        return "managed" if managed else None
    if p.modal_mode == "direct":
        return "direct" if direct else None
    return "managed" if managed else "direct" if direct else None


def _modal_check(p: TerminalPolicy, environ: Mapping[str, str], packages: Packages, _w: Which) -> str | None:
    route = modal_route(p, environ)
    if route == "managed":
        return None
    if route == "direct":
        return None if _sdk(packages, "modal") else \
            "modal is required for direct modal terminal backend. Run hermes setup terminal and select Modal."
    if p.modal_mode == "direct":
        return ("Modal backend selected with TERMINAL_MODAL_MODE=direct, but no direct Modal credentials/config were "
                "found. Configure Modal or choose TERMINAL_MODAL_MODE=auto.")
    if p.modal_mode == "managed":
        return ("Modal backend selected with TERMINAL_MODAL_MODE=managed, but Nous Tool Gateway access is not "
                "currently available and no direct Modal credentials/config were found. Log in to Nous Portal to use "
                "managed Modal execution: run `hermes model`. Billing and credits are managed at "
                "https://portal.nousresearch.com/billing. Choose TERMINAL_MODAL_MODE=direct/auto to use direct Modal "
                "credentials.")
    return ("Modal backend selected but no direct Modal credentials/config was found. Configure Modal or choose a "
            "different TERMINAL_ENV.")


def _daytona_check(_p: TerminalPolicy, environ: Mapping[str, str], packages: Packages, _w: Which) -> str | None:
    if not (environ.get("DAYTONA_API_KEY") or "").strip() or not _sdk(packages, "daytona"):
        return "the 'daytona' backend is missing its API key or SDK"
    return None


def _vercel_check(p: TerminalPolicy, environ: Mapping[str, str], packages: Packages, _w: Which) -> str | None:
    if p.vercel_runtime and p.vercel_runtime not in VERCEL_RUNTIMES:
        return (f"Vercel Sandbox runtime '{p.vercel_runtime}' is not supported. Set TERMINAL_VERCEL_RUNTIME to one of: "
                f"{', '.join(VERCEL_RUNTIMES)}.")
    if p.container_disk != 51200:
        return (f"Vercel Sandbox does not support custom TERMINAL_CONTAINER_DISK={p.container_disk}. Use the default "
                "shared setting (51200 MB).")
    if not _sdk(packages, "vercel"):
        return ("vercel is required for the Vercel Sandbox terminal backend. Run hermes setup terminal and select "
                "Vercel Sandbox.")
    token = [bool((environ.get(n) or "").strip()) for n in ("VERCEL_TOKEN", "VERCEL_PROJECT_ID", "VERCEL_TEAM_ID")]
    if all(token) or (not any(token) and (environ.get("VERCEL_OIDC_TOKEN") or "").strip()):
        return None
    if any(token):
        return ("Vercel Sandbox backend selected with token auth, but VERCEL_TOKEN, VERCEL_PROJECT_ID, and "
                "VERCEL_TEAM_ID must all be set together. VERCEL_OIDC_TOKEN is supported for one-off local development "
                "only.")
    return ("Vercel Sandbox backend selected but no supported auth configuration was found. Set VERCEL_TOKEN, "
            "VERCEL_PROJECT_ID, and VERCEL_TEAM_ID for normal use. VERCEL_OIDC_TOKEN is supported for one-off local "
            "development only.")


def _sdk(packages: Packages, extra: str) -> bool:
    return packages.available(extra) or packages.supported(extra)


def _always(_p: TerminalPolicy) -> bool:
    return True


def _never(_p: TerminalPolicy) -> bool:
    return False


_M = "hermes.tools.exec.backends."
BACKENDS: Mapping[str, BackendSpec] = {s.name: s for s in (
    BackendSpec("local", _M + "local", "", _never, _ok),
    BackendSpec("docker", _M + "docker", "/root", lambda p: not docker_host_access(p), _docker_check),
    BackendSpec("ssh", _M + "ssh", "~", _never, _ssh_check),
    BackendSpec("singularity", _M + "singularity", "/root", _always, _singularity_check),
    BackendSpec("modal", _M + "modal", "/root", _always, _modal_check),
    BackendSpec("daytona", _M + "daytona", "/root", _always, _daytona_check),
    BackendSpec("vercel_sandbox", _M + "vercel", "/vercel/sandbox", _always, _vercel_check),
)}


def unknown_backend(name: str, terminals: PluginTerminals | None = None) -> str:
    """Why *name* is no backend: an installed plugin's that cannot serve now says so; any other name lists them."""
    if terminals is not None and (refused := terminals.refused.get(name)):
        return refused
    names = (*BACKENDS, *(row.name for row in terminals.rows)) if terminals is not None else tuple(BACKENDS)
    return f"Unknown TERMINAL_ENV '{name}'. Use one of: {', '.join(names)}"


def unavailable(p: TerminalPolicy, environ: Mapping[str, str], packages: Packages, which: Which,
                terminals: PluginTerminals | None = None) -> str | None:
    """Why the configured backend cannot run here, or None. A plugin's backend answers through its own check."""
    spec = BACKENDS.get(p.backend)
    if spec is not None:
        return spec.check(p, environ, packages, which)
    row = terminals.get(p.backend) if terminals is not None else None
    return row.unavailable() if row is not None else unknown_backend(p.backend, terminals)


def isolated(config: Config, environ: Mapping[str, str], *, backend: str | None = None) -> bool:
    """True when commands cannot touch this host: a container or cloud sandbox without host bind
    mounts. A policy that does not parse is not isolated."""
    try:
        p = policy(config, environ)
    except PolicyError:
        return False
    spec = BACKENDS.get(backend if backend is not None else p.backend)
    return spec is not None and spec.isolated(p)
