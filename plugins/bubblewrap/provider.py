"""The Bubblewrap terminal backend as Hermes reads it: the factory, the availability check, the doctor rows and the
system prompt note.

    hermes config set terminal.backend bubblewrap

Every `terminal` and `execute_code` command (and the file tools) runs in its own bwrap sandbox on this machine, at
the same paths: read-only root, writable working directory, credential directories hidden, private /tmp and /proc,
resource limits. The sandbox itself is `sandbox.py`.
"""

import shutil
import subprocess
import sys
from collections.abc import Mapping

from hermes_plugin import Plugin, PromptFacts
from hermes_plugin.terminal import Backend, BackendError, DoctorRow, TerminalSetup

from . import home as bubblewrap_home
from . import sandbox

SETTING_KEYS = ("profile", "binds", "memory_mb", "cpu_seconds", "max_procs", "home_allow", "hide",
                "home_default_deny")
HIDDEN_ROW = DoctorRow(True, "hidden from commands",
                       "(credential stores, agent sockets and HERMES_HOME are hidden; not an exhaustive list)")


def setup(plugin: Plugin) -> sandbox.Host:
    """What this process learns about bwrap, kept per profile (`plugin.state`)."""
    return sandbox.Host()


def _host(plugin: Plugin) -> sandbox.Host:
    state = plugin.state
    return state if isinstance(state, sandbox.Host) else sandbox.Host()


def settings(plugin: Plugin) -> Mapping[str, object]:
    """The plugin's settings, read now so each profile gets its own. A value of the wrong type is refused with its
    key (strict settings: a typo never widens the sandbox)."""
    current = plugin.settings
    return {key: current[key] for key in SETTING_KEYS}


def load_config(plugin: Plugin, home_mode: str) -> sandbox.BubblewrapConfig:
    """Raises ValueError (or the host's `SettingError`) naming the setting to fix."""
    return sandbox.load_bubblewrap_config(settings(plugin), home_mode)


def create(setup: TerminalSetup, plugin: Plugin) -> Backend:
    """One sandboxing backend for a conversation. A setting or host layout the backend refuses is the command's
    error, naming what to fix; nothing runs unsandboxed."""
    try:
        config = load_config(plugin, setup.home_mode)
        return sandbox.BubblewrapBackend(setup, config, _host(plugin))
    except ValueError as exc:
        raise BackendError(str(exc)) from None


def check(plugin: Plugin) -> str | None:
    """Why the backend cannot run here (main's `is_available`: Linux, bwrap and prlimit on PATH), else None."""
    if not sys.platform.startswith("linux"):
        return "Bubblewrap needs Linux."
    if not shutil.which("bwrap"):
        return "bwrap not found on PATH: install the bubblewrap package."
    if not shutil.which("prlimit"):
        return "prlimit (util-linux) is not on PATH."
    return None


def doctor(plugin: Plugin) -> list[DoctorRow]:
    """main's `doctor_checks`: bwrap and its version, the probe, the settings, what stays hidden."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return [DoctorRow(False, "bwrap", "(not found: install the bubblewrap package, apt/dnf/pacman: bubblewrap)"),
                HIDDEN_ROW]
    try:
        ver = subprocess.run([bwrap, "--version"], capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=5, check=False)
        version = (ver.stdout or ver.stderr).strip() or "version unknown"
    except (OSError, subprocess.TimeoutExpired):
        version = "version unknown"
    rows = [DoctorRow(True, "bwrap", f"(found: {version})")]
    _path, failure = sandbox.run_probe()
    probe = "(ok)" if failure is None else f"({failure}; allow unprivileged user namespaces for this user)"
    rows.append(DoctorRow(failure is None, "bwrap sandbox probe", probe))
    if failure is None:
        refusal = _settings_refusal(plugin)
        rows.append(DoctorRow(refusal is None, "bubblewrap settings", "(ok)" if refusal is None else f"({refusal})"))
    rows.append(HIDDEN_ROW)
    return rows


def _settings_refusal(plugin: Plugin) -> str | None:
    """Why a sandbox built from this profile's settings would be refused (a setting, a bind), else None. Without a
    conversation the checks use the profile's own directories."""
    from hermes_plugin import PluginError

    try:
        sandbox.resolve_profile(load_config(plugin, "").profile)
    except (ValueError, PluginError) as exc:
        return str(exc)
    return None


def note(facts: PromptFacts, plugin: Plugin) -> str:
    """Confinement notice for a new session on this backend; empty on any other backend.

    Without it a `Read-only file system` refusal or a missing `~/.ssh` reads as a broken host, and the model detours
    (sudo, another path, another tool) instead of reporting the boundary.
    """
    if facts.terminal_backend != sandbox.BACKEND_NAME:
        return ""
    from hermes_plugin import PluginError

    try:
        config: sandbox.BubblewrapConfig | None = load_config(plugin, facts.terminal_home_mode)
        profile = sandbox.resolve_profile(config.profile)
    except (ValueError, PluginError):
        config, profile = None, sandbox.resolve_profile(sandbox.DEFAULT_PROFILE)
    extra = []
    if config is not None:
        extra += [bind.dest for bind in config.binds if not bind.readonly]
        if config.home_mode in sandbox.PROFILE_HOME_MODES:
            extra.append("the profile home ($HOME)")
    if profile.writable_cwd:
        writable = ", ".join(["the working directory", "the scratch directory ($TMPDIR)", *extra])
    elif extra:
        writable = ", ".join(extra) + " (the working directory is read-only under this profile)"
    else:
        writable = "nothing (the working directory is read-only under this profile)"
    network = "the host network" if profile.share_net else "no network (loopback only)"
    dot_only = config is None or config.home_default_deny == bubblewrap_home.DENY_DOT
    entries = "dot entries" if dot_only else "entries"
    file_tools = (
        "`read_file`, `write_file`, `patch` and `search_files` run through this sandbox too, so the same paths "
        "are hidden and read-only for them, and they share the commands' scratch directory ($TMPDIR)."
    )
    return (
        f"Terminal sandbox: bubblewrap, profile `{profile.name}`. Every `terminal` and `execute_code` call runs "
        f"in its own bwrap sandbox on this host with the same paths: the filesystem is read-only except {writable}; "
        f"{entries} of the home directory that are not on the allowlist do not exist, the Hermes home is hidden, "
        "and credential paths below a visible entry appear empty; the Hermes scratch directory ($TMPDIR) is this "
        "sandbox's own and shows none of the files other sessions keep there; /tmp and /proc are private to "
        f"each command; it has {network}. A `Read-only file system` error, a missing or empty credential path or a "
        "refused connection is that boundary, not a broken host: report it instead of working around it. "
        "Background processes are not available on this backend: each command's sandbox ends with it. "
        f"{file_tools}"
    )
