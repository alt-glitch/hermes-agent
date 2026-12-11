"""One profile's configuration as the `config` commands read it: `load(ctx) -> Profile`.

Every value is read from the files of `ctx.home` and from `ctx.environ`, never from `os.environ`
or another profile. Loading the profile's `.env` over the launch environment is a pure function
(`_apply_dotenv`) whose result only these commands see: the process environment is never changed.
"""

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core import paths
from hermes.core.config import backups, layers
from hermes.core.config.env import EnvFile
from hermes.core.config.store import ConfigStore, Unreadable

TYPE_CHECKING = False
if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home

RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
RED, GREEN, YELLOW, CYAN = "\033[31m", "\033[32m", "\033[33m", "\033[36m"

# Names only the launch environment may set; a `.env` line naming one is ignored.
_LAUNCH_ONLY = frozenset(
    {
        "GATEWAY_STATUS_REPORT_URL",
        "HERMES_HOME",
        "HERMES_INSTALL_STATE_DIR",
        "HERMES_MANAGED_DIR",
        "HERMES_POOL_CLAIM_SECRET",
    }
)
# Provider-routing names a parent process injects; dropped when the profile's `.env` lacks them,
# so a child launched from another profile does not inherit its provider path.
_PROFILE_ROUTING = frozenset(
    {
        "COPILOT_ACP_BASE_URL",
        "COPILOT_CLI_PATH",
        "HERMES_ACP_AUTH_METHOD",
        "HERMES_ACP_AUTO_APPROVE",
        "HERMES_COPILOT_ACP_ARGS",
        "HERMES_COPILOT_ACP_COMMAND",
    }
)
# `terminal.<key>` -> the variable the terminal tools read; `config get TERMINAL_*` sees the bridge.
_TERMINAL_ENV = {
    k: "TERMINAL_" + k.upper()
    for k in (
        "modal_mode",
        "degraded_mode",
        "cwd",
        "temp_dir",
        "timeout",
        "lifetime_seconds",
        "docker_image",
        "docker_forward_env",
        "modal_image",
        "daytona_image",
        "vercel_runtime",
        "vercel_image",
        "ssh_host",
        "ssh_user",
        "ssh_port",
        "ssh_key",
        "container_cpu",
        "container_memory",
        "container_disk",
        "container_persistent",
        "docker_volumes",
        "docker_env",
        "docker_mount_cwd_to_workspace",
        "docker_network",
        "docker_extra_args",
        "docker_shm_size",
        "docker_run_as_host_user",
        "docker_snap_compat",
        "docker_persist_across_processes",
        "docker_shared_container_key",
        "docker_orphan_reaper",
        "sandbox_dir",
        "persistent_shell",
        "home_mode",
    )
} | {"backend": "TERMINAL_ENV"}


@dataclass(frozen=True, slots=True)
class Profile:
    """One profile's configuration as these commands read it."""

    home: Home
    env: dict[str, str]  # the environment after the profile's `.env` and the terminal bridge
    dotenv: dict[str, str]  # `.env` as written (`${VAR}` unexpanded)
    user: dict[str, Any]  # config.yaml's own tree, or its last good copy when it does not parse
    written: dict[str, Any]  # config.yaml's own tree, `{}` when it does not parse
    config: dict[str, Any]  # the effective config
    managed_dir: Path | None
    managed: dict[str, Any]
    managed_env: dict[str, str]
    redact: bool
    color: bool

    def env_value(self, name: str) -> str | None:
        value = self.env.get(name)
        return self.dotenv.get(name) if value is None else value

    def paint(self, text: str, *codes: str) -> str:
        return "".join(codes) + text + RESET if self.color else text


# --- reading --------------------------------------------------------------------------------


def load(ctx: Context[object], *, keep_good: bool = False) -> Profile:
    """*keep_good*: a file that parses is kept as the profile's last good copy (`config show`/`get`,
    as `main` keeps it there); other readers leave the home as they found it."""
    home, environ = ctx.home, ctx.environ
    store = ConfigStore(home.path)
    # A profile a plugin runs elsewhere has its home written by that backend: its .env is not read.
    env_file = store.env() if store.env_path.exists() and not runs_elsewhere(home) else None
    managed_dir = _managed_dir(environ)
    managed, managed_env_file = _managed_files(managed_dir)
    env, notes = _apply_dotenv(
        dict(environ), (store.env_path, env_file), (managed_dir / ".env" if managed_dir else None, managed_env_file)
    )
    if env_file or managed_env_file:
        notes += _strip_non_ascii_credentials(env)
    sys.stderr.write("".join(notes))
    user, failed = _user_tree(store)
    if keep_good and not failed:
        store.keep_good()
    config = layers.effective(user, lookup=env.get, managed=managed)
    redact = _redact_enabled(env, None if failed or not store.config_path.exists() else config)
    written = {} if failed else user
    _bridge_terminal(env, written, config)
    color = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()
    return Profile(
        home,
        env,
        env_file.raw if env_file else {},
        user,
        written,
        config,
        managed_dir,
        managed,
        managed_env_file.raw if managed_env_file else {},
        redact,
        color,
    )


def _apply_dotenv(
    env: dict[str, str], own: tuple[Path, EnvFile | None], managed: tuple[Path | None, EnvFile | None]
) -> tuple[dict[str, str], list[str]]:
    """The environment a command of this profile sees after its dotenv pass (the profile's `.env`
    overrides the launch values, then the administrator's managed `.env` overrides both), and the
    warnings that pass printed."""
    launch, notes = dict(env), []
    for (path, layer), base in ((own, launch), (managed, env)):
        if layer is None:
            continue
        for name, value in layer.resolve(dict(base)).items():
            if name.upper() not in _LAUNCH_ONLY:
                env[name] = value
            else:
                notes.append(
                    f"dotenv {path}: ignoring launch-only key {name} — only the launch environment may set it\n"
                )
    env_file = own[1]
    if env_file is not None:
        defined = {a.name for a in env_file.assignments if a.value is not None}
        for name in _PROFILE_ROUTING - defined:
            env.pop(name, None)
    return env, notes


def _user_tree(store: ConfigStore) -> tuple[dict[str, Any], bool]:
    """config.yaml's tree; for a file that does not parse, a warning and the newest good backup
    left in `backups/config` (else nothing). True as second item when the file failed."""
    try:
        return dict(store.user()), False
    except Unreadable as error:
        _warn_unreadable(store.config_path, error.error)
    newest = backups.newest(store.config_path, "good")
    try:
        good = ConfigStore.file(newest).user() if newest is not None else {}
    except OSError, Unreadable:
        good = {}
    return dict(good), True


def _warn_unreadable(path: Path, error: BaseException) -> None:
    cause = error.__cause__ or error
    mark = getattr(cause, "problem_mark", None) or getattr(cause, "context_mark", None)
    line = getattr(mark, "line", None)
    where = f"line {line + 1}" if isinstance(line, int) else ""
    problem = getattr(cause, "problem", None)
    details = " ".join((f"{problem}" if problem else str(cause).strip()).split())
    defaults = "Hermes is running on default settings until it is fixed, so none of your saved settings are applied."
    if isinstance(error, OSError):
        fix = (
            "Fix the file permissions or move it aside first."
            if isinstance(error, PermissionError)
            else "Try again; run `hermes config check` if it keeps failing."
        )
        message = f"Your settings file ({path}) could not be read. {defaults} {fix}"
    else:
        message = (
            f"Your settings file ({path}) has a formatting error{f' at {where}' if where else ''}. "
            f"{defaults} Open it with `hermes config edit`, fix {where or 'the problem'}, then run "
            "`hermes config check`."
        )
    sys.stderr.write(f"{message} Details: {details}\n⚠️  hermes config: {message}\n    Details: {details}\n")


def _managed_dir(environ: Mapping[str, str]) -> Path | None:
    override = environ.get("HERMES_MANAGED_DIR", "").strip()
    path = Path(override) if override else (None if os.name == "nt" else Path("/etc/hermes"))
    return path if path is not None and path.is_dir() else None


def _managed_files(managed_dir: Path | None) -> tuple[dict[str, Any], EnvFile | None]:
    """The administrator's config tree and `.env`; an unreadable or malformed one is ignored, as
    a broken administrator file must not stop the profile's own commands."""
    if managed_dir is None:
        return {}, None
    try:
        managed = dict(ConfigStore(managed_dir).user())
    except Unreadable:
        managed = {}
    env_path = managed_dir / ".env"
    try:
        env_file = EnvFile.parse(env_path.read_bytes()) if env_path.exists() else None
    except OSError:
        env_file = None
    return managed, env_file


def _redact_enabled(env: Mapping[str, str], config: Mapping[str, Any] | None) -> bool:
    """`HERMES_REDACT_SECRETS` from the environment, else `security.redact_secrets` of an existing
    config file, else on."""
    raw = env.get("HERMES_REDACT_SECRETS")
    if raw is None and config is not None:
        security = config.get("security")
        value = security.get("redact_secrets") if isinstance(security, dict) else None
        raw = None if value is None else str(value).lower()
    return (raw or "true").lower() in {"1", "true", "yes", "on"}


def _bridge_terminal(env: dict[str, str], user: Mapping[str, Any], config: Mapping[str, Any]) -> None:
    """Mirror `terminal.*` into the variables the terminal tools read: keys written in the file win
    over the environment, defaults only fill gaps."""
    raw = user.get("terminal")
    written = raw if isinstance(raw, dict) else {}
    terminal = config.get("terminal")
    if not isinstance(terminal, dict):
        return
    sources = (terminal.get("backend"), env.get("TERMINAL_ENV"))
    first, second = sources if "backend" in written else sources[::-1]
    backend = str(first or second or "")
    if isinstance(raw, dict) and "docker_image" in written:
        env["TERMINAL_DOCKER_IMAGE_PINNED"] = "1"
    elif "TERMINAL_DOCKER_IMAGE_PINNED" not in env:
        env["TERMINAL_DOCKER_IMAGE_PINNED"] = "1" if "TERMINAL_DOCKER_IMAGE" in env else "0"
    for key, name in _TERMINAL_ENV.items():
        if key not in terminal:
            continue
        value = terminal[key]
        if key == "cwd":
            text = str(value or "").strip()
            if text in {".", "auto", "cwd"}:
                continue
            ssh_tilde = backend.strip().lower() == "ssh" and (text == "~" or text.startswith("~/"))
            if isinstance(value, str) and not ssh_tilde:
                value = paths.expand_user(value, env)
        if (isinstance(raw, dict) and key in written) or name not in env:
            env[name] = json.dumps(value) if isinstance(value, (list, dict)) else str(value)


def install_root() -> Path:
    """The folder that holds `src/hermes/` (what `Install:` shows)."""
    return Path(os.path.realpath(__file__)).parents[5]


def runs_elsewhere(home: Home) -> bool:
    """A plugin runs this profile's backend on another host: `<root>/profiles_run_elsewhere/<name>.json`
    names a profile whose home is this directory (an unreadable folder counts for every profile)."""
    folder = home.root / "profiles_run_elsewhere"
    try:
        names = [entry.name.removesuffix(".json") for entry in os.scandir(folder) if entry.name.endswith(".json")]
    except FileNotFoundError:
        return False
    except OSError:
        return True
    here = os.path.realpath(home.path)
    return any(
        os.path.realpath(home.root if name == "default" else home.root / "profiles" / name) == here for name in names
    )


_CREDENTIAL_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_KEY")


def _strip_non_ascii_credentials(env: dict[str, str]) -> list[str]:
    """Credentials travel in HTTP headers, which are ASCII: strip what a copy from a PDF or a web page
    put in (lookalike glyphs, zero-width spaces) and say so, since a silent strip reads later as a
    bad key."""
    notes = []
    for name, value in list(env.items()):
        if value.isascii() or not name.endswith(_CREDENTIAL_SUFFIXES):
            continue
        cleaned = value.encode("ascii", errors="ignore").decode("ascii")
        env[name] = cleaned
        stripped = len(value) - len(cleaned)
        shown: list[str] = []
        for char in value:
            label = f"U+{ord(char):04X}" + (f" ({char!r})" if char.isprintable() else "")
            if ord(char) > 127 and label not in shown and len(shown) < 3:
                shown.append(label)
        notes.append(
            f"  Warning: {name} contained {stripped} non-ASCII character{'s' if stripped != 1 else ''} "
            f"({', '.join(shown) or 'non-printable'}) — stripped so the key can be sent as an HTTP header.\n"
            "  This usually means the key was copy-pasted from a PDF, rich-text editor, or web page that "
            'substituted lookalike\n  Unicode glyphs for ASCII letters. If authentication fails (e.g. "API '
            "key not valid\"), re-copy the key from the\n  provider's dashboard and run `hermes setup` (or "
            "edit the .env file in a plain-text editor).\n"
        )
    return notes
