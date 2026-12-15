"""The environment of every child the tools start: built from an allowlist, never by subtracting a
list of known credentials from Hermes's own environment (TS12).

What passes: names a user's shell tools rely on (paths, locale, terminal, display, agents, proxies,
toolchain homes, cloud profile selectors), names under toolchain prefixes unless the name is
credential-shaped, and the names the user or a skill grants (`terminal.env_passthrough`). A
credential Hermes reads (`ANTHROPIC_AUTH_TOKEN`, a provider key, a bot token) is none of these, so it
never reaches a child unless granted by name."""

import os
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

_EXACT = frozenset((
    "PATH", "HOME", "USER", "LOGNAME", "SHELL", "HOSTNAME", "TERM", "COLORTERM", "TERM_PROGRAM",
    "TERM_PROGRAM_VERSION", "TMPDIR", "TMP", "TEMP", "TZ", "LANG", "LANGUAGE", "EDITOR", "VISUAL", "GIT_EDITOR",
    "LESS", "LESSOPEN", "LESSCLOSE", "LS_COLORS", "CLICOLOR", "NO_COLOR", "FORCE_COLOR", "MANPATH", "INFOPATH",
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK", "SSH_AGENT_PID",
    "GPG_TTY", "GNUPGHOME", "PYTHONPATH", "PYTHONIOENCODING", "PYTHONUTF8", "GOPATH", "GOROOT", "GOBIN",
    "GOFLAGS", "GOPROXY", "GOPRIVATE", "CARGO_HOME", "RUSTUP_HOME", "RUSTUP_TOOLCHAIN", "JAVA_HOME", "MAVEN_HOME",
    "GRADLE_HOME", "GRADLE_USER_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT", "RBENV_ROOT", "GEM_HOME", "GEM_PATH",
    "BUN_INSTALL", "DENO_DIR", "DENO_INSTALL", "PNPM_HOME", "VOLTA_HOME", "ASDF_DIR", "ASDF_DATA_DIR",
    "HOMEBREW_PREFIX", "HOMEBREW_CELLAR", "HOMEBREW_REPOSITORY", "PKG_CONFIG_PATH", "LD_LIBRARY_PATH", "CC",
    "CXX", "KUBECONFIG", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "CONTAINER_HOST", "AWS_PROFILE",
    "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_CONFIG_FILE", "AWS_SHARED_CREDENTIALS_FILE", "CLOUDSDK_CONFIG",
    "GOOGLE_CLOUD_PROJECT", "AZURE_CONFIG_DIR", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE",
    "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "PLAYWRIGHT_BROWSERS_PATH", "HERMES_HOME", "HERMES_SCRATCH_DIR",
    "PIPX_HOME", "PIPX_BIN_DIR", "POETRY_HOME", "PYENV_ROOT", "NVM_DIR", "CONDA_DEFAULT_ENV", "CONDA_EXE",
    "WSLENV", "WSL_DISTRO_NAME", "WSL_INTEROP", "WSL2_GUI_APPS_ENABLED", "PULSE_SERVER",
))
_PREFIXES = ("LC_", "XDG_", "CONDA_", "NODE_", "NVM_", "PYENV_", "UV_", "NPM_CONFIG_", "MISE_")
# A name under a prefix still never passes when it is shaped like a credential (`UV_PUBLISH_TOKEN`).
_SECRET_SHAPED = re.compile(r"(TOKEN|SECRET|PASSW|PASSPHRASE|CREDENTIAL|API_?KEY|PRIVATE|_KEY$|_AUTH$|COOKIE|SESSION)",
                            re.IGNORECASE)
_PROXIES = frozenset(f"{n}_PROXY" for n in ("HTTP", "HTTPS", "FTP", "ALL", "NO"))
# The environment of Hermes's own interpreter, not the user's project.
_NEVER = frozenset(("VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONHOME", "NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID"))
# A secret source's machine token unlocks every other secret; no child needs it (each source hands it to its own
# CLI), so not even a grant passes it (main's Tier 1, local_env_policy._secret_source_bootstrap_env). A renamed one
# is refused where grants are read from config (`hermes.tools.exec.grants.permitted`).
_NEVER_GRANTED = frozenset(("BWS_ACCESS_TOKEN", "OP_SERVICE_ACCOUNT_TOKEN"))
_SANE_PATH = ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin")


def allowed(name: str) -> bool:
    """Whether *name* passes to a child without a grant."""
    if name in _NEVER:
        return False
    if name in _EXACT or name.upper() in _PROXIES:
        return True
    return name.startswith(_PREFIXES) and not _SECRET_SHAPED.search(name)


def child_environ(environ: Mapping[str, str], grants: Iterable[str] = ()) -> dict[str, str]:
    """The environment for a child: allowed names, granted names, a PATH that still finds the
    system tools, and the temp variables agreeing with TMPDIR."""
    granted = {g for g in grants if isinstance(g, str) and g and g.upper() not in _NEVER_GRANTED}
    env = {k: v for k, v in environ.items() if (k in granted or allowed(k)) and "\0" not in v and "=" not in k}
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    if os.name == "posix":
        parts += [p for p in _SANE_PATH if p not in parts]
    env["PATH"] = os.pathsep.join(dict.fromkeys(parts))
    if "PYTHONPATH" in env and "PYTHONPATH" not in granted:
        mine = (os.path.realpath(sys.prefix), str(Path(__file__).resolve().parents[3]))
        kept = [p for p in env["PYTHONPATH"].split(os.pathsep)
                if p and not any(os.path.realpath(p).startswith(m) for m in mine)]
        env["PYTHONPATH"] = os.pathsep.join(kept)
        if not kept:
            del env["PYTHONPATH"]
    if tmp := env.get("TMPDIR"):
        env.setdefault("TMP", tmp)
        env.setdefault("TEMP", tmp)
    return env
