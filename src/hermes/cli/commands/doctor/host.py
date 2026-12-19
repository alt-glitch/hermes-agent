"""The doctor's host sections: Security Advisories, Python Environment, SSL / CA Certificates,
Required Packages, Command Installation and External Tools. They describe this install, which is
not main's: the package rows are this build's own dependencies, the TLS rows its own trust.
"""

import os
import shutil
import sqlite3
import ssl
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from hermes.cli.commands.doctor.facts import Facts
from hermes.cli.commands.doctor.report import YELLOW, Report
from hermes.cli.context import NotBuilt
from hermes.core import tls
from hermes.core.config.store import Config
from hermes.core.paths import expand_user
from hermes.core.platform import container_in, is_termux
from hermes.gateway import commands as gateway
from hermes.plugins import BoundTerminal, Plugins, plugin_terminals
from hermes.services.install import NIX_METHODS, executing_root, install_method, method_update_command
from hermes.store.maintenance import SHARED_FS, fstype, wal_reset_vulnerable
from hermes.tools.exec import BACKENDS
from hermes.tools.exec.policy import policy
from hermes.tools.registry.types import ConversationState, ToolContext
from pm import InstallError, Layout, ensure_tool, find_tool

if TYPE_CHECKING:
    from hermes.core.platform import Search


class Advisory(NamedTuple):
    id: str
    title: str
    summary: str
    url: str
    package: str
    version: str
    remediation: tuple[str, ...]
    published: str
    severity: str


ADVISORY = Advisory(
    "shai-hulud-2026-05", "Mini Shai-Hulud worm — mistralai 2.4.6 compromised on PyPI",
    "PyPI quarantined the mistralai package on 2026-05-12 after a malicious 2.4.6 release. The worm steals "
    "credentials from environment variables and credential files (~/.npmrc, ~/.pypirc, ~/.aws/credentials, "
    "GitHub PATs, cloud SDK tokens) and exfils them to a hardcoded webhook. If you ran any Python process that "
    "imported mistralai 2.4.6 — including hermes when configured with provider=mistral for TTS or STT — assume "
    "those credentials are exposed. PyPI has since removed 2.4.6 and the project ships clean releases again "
    "(2.4.7, 2.4.8); this advisory only fires if the compromised 2.4.6 is still installed.",
    "https://socket.dev/blog/mini-shai-hulud-worm-pypi", "mistralai", "2.4.6",
    ("Run: pip uninstall -y mistralai  (or: uv pip uninstall mistralai)",
     "Rotate API keys in {hermes_home}/.env (OpenRouter, Anthropic, OpenAI, Nous, GitHub, AWS, Google, Mistral, "
     "etc.).",
     "Audit ~/.npmrc, ~/.pypirc, ~/.aws/credentials, ~/.config/gh/hosts.yml, and any other credential files for "
     "tokens that may have been read.",
     "Check GitHub for unexpected new SSH keys, deploy keys, or webhook additions on repos you have admin on.",
     "After cleanup: hermes doctor --ack shai-hulud-2026-05  to dismiss this warning."),
    "2026-05-12", "critical")
DATABASES = ("state.db", "cron/executions.db", "gateway/discord_message_recovery.db", "projects.db",
             "response_store.db", "memory_store.db", "verification_evidence.db", "kanban.db")
REPAIR = "Run `hermes pm repair`, then restart Hermes"
# Installs whose `hermes` command the packaging owns (`main`'s nix methods, the image, Termux's APT).
PACKAGED = NIX_METHODS | {"docker", "apt"}


def refuse_unbuilt(f: Facts) -> None:
    if sys.platform == "darwin":
        raise NotBuilt("hermes doctor (on macOS: the TCC and Full Disk Access rows)")
    if sys.platform == "win32":
        raise NotBuilt("hermes doctor (on Windows: the gateway autostart rows)")
    if wal_reset_vulnerable(sqlite3.sqlite_version_info):
        raise NotBuilt("hermes doctor (with a SQLite that has the WAL-reset bug: its repair hint)")
    backend = checked_backend(f)
    if backend not in ("local", "docker", "modal", "managed_modal", "ssh") and not _serves_terminal(f):
        raise NotBuilt(f"hermes doctor (with the {backend} terminal backend: its checks)")
    if _s6():
        raise NotBuilt("hermes doctor (under s6: its supervision rows)")


def terminal_backend(f: Facts) -> str:
    """The backend a turn runs commands in: `terminal.backend` written in config.yaml beats
    `TERMINAL_ENV`, which beats the default (main bridges the file's key over the variable)."""
    written = f.written.get("terminal")
    chosen = written.get("backend") if isinstance(written, Mapping) else None
    return str(chosen or f.env_value("TERMINAL_ENV") or f.section("terminal").get("backend") or "").strip() or "local"


def checked_backend(f: Facts) -> str:
    """The backend whose rows doctor shows: inside a container anything but docker is taken as local (`main`'s
    `_check_terminal_backend`: docker-in-docker is not set up by default)."""
    backend = terminal_backend(f)
    return "local" if backend != "docker" and container_in(f.environ) else backend


def _plugin_terminal_rows(r: Report, f: Facts) -> None:
    """main's `_check_plugin_backend`: the selected plugin backend's own doctor rows."""
    if checked_backend(f) in BACKENDS or checked_backend(f) == "managed_modal":
        return
    plugins = Plugins.open(f.home, f.env)
    try:
        row = plugin_terminals(plugins).get(terminal_backend(f))
        lines = row.doctor() if isinstance(row, BoundTerminal) else ()
        label = row.label if row is not None else ""
    finally:
        plugins.close()
    for line in lines:
        if line.ok:
            r.ok(line.label, line.detail)
        else:
            r.fail(line.label, line.detail, issue=line.detail.strip("()") or f"Fix the {label} terminal backend")


def _serves_terminal(f: Facts) -> bool:
    """An enabled plugin provides the configured terminal backend (its doctor rows are shown, not refused)."""
    plugins = Plugins.open(f.home, f.env)
    try:
        return plugin_terminals(plugins).get(terminal_backend(f)) is not None
    finally:
        plugins.close()


def gateway_service(r: Report, f: Facts) -> None:
    """`main`'s `_check_gateway_service_linger`: on Linux, with this profile's or the host gateway's systemd user
    unit installed, whether the account lingers (a user unit stops at logout without it)."""
    if sys.platform != "linux" or not gateway.unit_installed(f.home, f.environ):
        return
    r.section("Gateway Service")
    lingers, detail = _linger(f)
    if lingers is None:
        r.warn("Could not verify systemd linger", f"({detail})")
        return
    if not r.check(lingers, ("Systemd linger enabled", "(gateway service survives logout)"),
                   ("Systemd linger disabled", "(gateway may stop after logout)")):
        r.info("Run: sudo loginctl enable-linger $USER")
        r.issues.append("Enable linger for the gateway user service: sudo loginctl enable-linger $USER")


def _linger(f: Facts) -> tuple[bool | None, str]:
    """`main`'s `get_systemd_linger_status`: `loginctl show-user <user> --property=Linger --value`."""
    if is_termux(f.environ):
        return None, "not supported in Termux"
    loginctl = shutil.which("loginctl", path=f.environ.get("PATH"))
    if loginctl is None:
        return None, "loginctl not found"
    user = f.environ.get("USER") or f.environ.get("LOGNAME") or ""
    if not user:
        try:
            import pwd  # POSIX only: this check runs on Linux

            user = pwd.getpwuid(os.getuid()).pw_name
        except (ImportError, KeyError):
            return None, "could not determine current user"
    try:
        done = subprocess.run([loginctl, "show-user", user, "--property=Linger", "--value"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=10, check=False,
                              stdin=subprocess.DEVNULL, env=dict(f.environ))
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, str(error)
    if done.returncode != 0:
        return None, (done.stderr or done.stdout or f"exit {done.returncode}").strip() or "loginctl query failed"
    value = done.stdout.strip().lower()
    if value in ("yes", "true", "1"):
        return True, ""
    if value in ("no", "false", "0"):
        return False, ""
    return None, f"unexpected loginctl output: {value or '<empty>'}"


def _unit_dir(f: Facts) -> Path:
    xdg = f.environ.get("XDG_CONFIG_HOME", "").strip()
    return (Path(xdg) if os.path.isabs(xdg) else f.account / ".config") / "systemd" / "user"


def _s6() -> bool:
    try:
        return Path("/proc/1/comm").read_text().strip() == "s6-svscan"
    except OSError:
        return False


def security_advisories(r: Report, f: Facts) -> None:
    from importlib.metadata import PackageNotFoundError, version

    r.section("Security Advisories")
    a = ADVISORY
    try:
        installed = version(a.package)
    except PackageNotFoundError:
        installed = None
    acked = f.section("security").get("acked_advisories")
    acked = {str(x).strip() for x in acked if str(x).strip()} if isinstance(acked, list) else set()
    if installed != a.version or a.id in acked:
        r.ok("No active security advisories")
        return
    found = f"{a.package}=={a.version}"
    r.fail(a.title, f"({found})", manual=f"Resolve security advisory {a.id}: uninstall {found} and rotate "
                                         f"credentials, then run `hermes doctor --ack {a.id}`.")
    text = [f"=== {a.title} ===", f"ID:        {a.id}    Severity: {a.severity}    Published: {a.published}",
            f"Detected:  {found}", f"Reference: {a.url}", "", a.summary, "", "Remediation:",
            *(f"  {i}. {step.format(hermes_home=f.shown)}" for i, step in enumerate(a.remediation, 1))]
    for line in text:
        r.raw(f"    {line}" if line else "", YELLOW if line else "")


def python_environment(r: Report, f: Facts) -> None:
    r.section("Python Environment")
    v = sys.version_info
    r.ok(f"Python {v.major}.{v.minor}.{v.micro}")
    r.ok(f"SQLite {sqlite3.sqlite_version}")
    source = _source_id()
    if source:
        r.info(f"SQLite source id: {(source[:48] + '…') if len(source) > 48 else source}")
    _journal_modes(r, f)
    r.check(sys.prefix != sys.base_prefix, "Virtual environment active",
            ("Not in virtual environment", "(recommended)"))


def _source_id() -> str:
    try:
        connection = sqlite3.connect(":memory:")
        try:
            row = connection.execute("SELECT sqlite_source_id()").fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return ""
    return str(row[0]) if row and row[0] is not None else ""


def _journal_modes(r: Report, f: Facts) -> None:
    """Each existing database's journal mode, from header byte 18 (opening the database, even
    read-only, would create its -wal/-shm sidecars)."""
    database = f.section("database").get("journal_mode", "wal")
    configured = database.strip().lower() if isinstance(database, str) else "wal"
    paths = [(name, f.path / name) for name in DATABASES]
    paths += [(str(p.relative_to(f.path)), p) for p in sorted((f.path / "kanban" / "boards").glob("*/kanban.db"))]
    for name, path in paths:
        if not path.is_file():
            continue
        mode, error = _header_mode(path)
        size = _size(path)
        if error is not None:
            r.info(f"{name}: journal mode could not be read ({error})")
        elif mode == "wal" and (configured == "delete" or fstype(path) in SHARED_FS):
            raise NotBuilt("hermes doctor (a WAL database that must be converted: its holder scan)")
        elif mode == "wal":
            r.info(f"{name}: WAL journal mode ({size})")
        else:
            r.info(f"{name}: rollback journal mode ({size})")


def _header_mode(path: Path) -> tuple[str | None, str | None]:
    try:
        with path.open("rb") as handle:
            header = handle.read(20)
    except PermissionError:
        return None, f"permission denied: {path}"
    except OSError as error:
        return None, str(error)
    if not header:
        return None, "file is empty"
    if len(header) < 20 or not header.startswith(b"SQLite format 3\x00"):
        return None, "file is not a database"
    mode = {2: "wal", 1: "rollback"}.get(header[18])
    return (mode, None) if mode else (None, f"unrecognized file-format version {header[18]}")


def human_bytes(size: float) -> str:
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024.0
        if size < 1024:
            return f"{size:.1f} {unit}"
    return f"{size / 1024.0:.1f} TB"


def _size(path: Path) -> str:
    try:
        return human_bytes(path.stat().st_size)
    except OSError:
        return "size unknown"


def certificates(r: Report, f: Facts) -> None:
    """The TLS policy is usable before the first HTTPS call: the OS store in force, a default context."""
    r.section("SSL / CA Certificates")
    platform_store = tls.install()
    if not platform_store:
        r.warn("TLS platform trust store unavailable",
               "OpenSSL default trust paths are in use; certificates trusted only by the OS store (a corporate root) "
               "will not verify")
    try:
        ssl.create_default_context()
    except Exception as error:
        r.fail("TLS default SSL context cannot be constructed", str(error),
               manual=repair_hint(f) + "; if TLS still fails, repair Python through the installation owner.")
        return
    if platform_store:
        r.ok("TLS platform trust store configured; default SSL context available")
    else:
        r.ok("TLS default SSL context available (OpenSSL trust paths)")


def required_packages(r: Report, f: Facts) -> None:
    """This build's own runtime dependencies (main's rows name main's)."""
    from importlib.metadata import PackageNotFoundError, requires, version

    r.section("Required Packages")
    try:
        declared = requires("hermes-agent") or []
    except PackageNotFoundError:
        declared = []
    for requirement in declared:
        name, _, marker = requirement.partition(";")
        name = name.split("==")[0].strip()
        if "extra ==" in marker:
            continue
        try:
            version(name)
            r.ok(name)
        except PackageNotFoundError:
            if not marker.strip():  # a platform-gated one may simply not apply here
                r.fail(name, "(missing)", issue=f"Repair {name}: {repair_hint(f)}")
    r.warn("Dashboard web surface", "(optional web extra not installed)")


def install_kind(f: Facts) -> str:
    """How this Hermes was installed (`main`'s `detect_install_method` for the running code)."""
    return install_method(executing_root(), f.home, f.environ)


def repair_hint(f: Facts) -> str:
    """`main`'s `_python_repair_hint`: what repairs this install's Python environment."""
    method = install_kind(f)
    if method in NIX_METHODS:
        return method_update_command(method)
    if method in ("docker", "apt"):
        return f"Run `{method_update_command(method)}`" + (", then recreate the Hermes container"
                                                            if method == "docker" else "")
    return REPAIR


def command_installation(r: Report, f: Facts) -> None:
    r.section("Command Installation")
    if (method := install_kind(f)) in PACKAGED:
        # The packaging publishes `hermes` (the image, Nix, Termux): no launcher of ours to check or relink.
        from hermes.core.platform import Search, which

        command = which("hermes", Search.parse(f.environ.get("PATH", ""), f.environ.get("PATHEXT")))
        if command:
            r.ok(f"Hermes command managed by {method} ({command})")
        else:
            r.warn(f"Hermes command not on PATH ({method}-managed)")
            r.manual.append(repair_hint(f))
        return
    entry = Path(sys.executable).parent / "hermes"
    if not entry.is_file():
        r.warn("Hermes entry point not found", f"({entry})")
        r.manual.append("Repair or reinstall the Hermes launcher through the installation owner")
        return
    r.ok(f"Hermes entry point exists ({entry})")
    prefix = f.environ.get("PREFIX", "")
    termux = bool(prefix and (f.environ.get("TERMUX_VERSION") or "com.termux/files/usr" in prefix))
    link_dir, display = (Path(prefix) / "bin", "$PREFIX/bin") if termux else (f.account / ".local" / "bin",
                                                                              "~/.local/bin")
    link, expected = link_dir / "hermes", entry.resolve()
    if link.is_symlink():
        target = link.resolve()
        if target == expected:
            r.ok(f"{display}/hermes → correct target")
        else:
            r.warn(f"{display}/hermes points to wrong target", f"(→ {target}, expected → {expected})")
            tree = _checkout()
            owned = tree is not None and target in {(tree / n / "bin" / "hermes").resolve() for n in ("venv", ".venv")}
            if not owned:
                r.manual.append(f"Review {display}/hermes manually; its target is user-managed and was not changed")
            elif f.fix:
                _relink(link, entry)
                r.repaired(f"Fixed symlink: {display}/hermes → {entry}")
            else:
                r.issues.append(f"Broken symlink at {display}/hermes — run 'hermes doctor --fix'")
    elif link.exists():
        r.ok(f"{display}/hermes exists (non-symlink)")
    else:
        r.fail(f"{display}/hermes not found", "(hermes command may not work outside the venv)")
        if not f.fix:
            r.issues.append(f"Missing {display}/hermes symlink — run 'hermes doctor --fix'")
        else:
            link_dir.mkdir(parents=True, exist_ok=True)
            try:
                link.symlink_to(entry)
            except FileExistsError:   # something published the command after the check: not ours to replace
                r.warn(f"{display}/hermes appeared while doctor was creating it", "(left unchanged)")
                r.manual.append(f"Rerun 'hermes doctor' to check {display}/hermes")
            else:
                r.repaired(f"Created symlink: {display}/hermes → {entry}")
    _on_path(r, f, (link_dir, display), entry, termux)


def _relink(link: Path, target: Path) -> None:
    """Point the symlink *link* at *target* in one rename: no moment without a `hermes` command."""
    staged = link.with_name(f".{link.name}.{os.getpid()}.tmp")
    staged.unlink(missing_ok=True)
    staged.symlink_to(target)
    os.replace(staged, link)


def _checkout() -> Path | None:
    tree = Path(__file__).resolve().parents[5]
    return tree if (tree / "pyproject.toml").is_file() else None


def _on_path(r: Report, f: Facts, link: tuple[Path, str], entry: Path, termux: bool) -> None:
    """A new terminal finds `hermes`: its directory is on PATH, or PATH's `hermes` is this one; else
    main's advice for the user's shell. Only startup files that never name the directory are read
    here: whether a line that does name it really sets PATH needs main's shell-word reading."""
    from hermes.core.platform import Search, which

    link_dir, display = link
    path = f.environ.get("PATH", "")
    target = _resolved(link_dir)
    if any(item and _resolved(Path(item)) == target for item in path.split(os.pathsep)):
        return
    found = which("hermes", Search.parse(path, f.environ.get("PATHEXT")))
    if found and _resolved(Path(found)) == entry.resolve():
        return
    shell, startup, advice = _startup_files(f)
    named = (link_dir.parent.name if termux else ".local", str(link_dir))
    for file in startup:
        try:
            text = file.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if any(word in text for word in named):
            raise NotBuilt(f"hermes doctor (with {display} off PATH and named in {file.name})")
    variable = "$PREFIX/bin" if termux else "$HOME/.local/bin"
    command = f'fish_add_path "{variable}"' if shell == "fish" else f'export PATH="{variable}:$PATH"'
    r.warn(f"{display} is not on your PATH", f"(add to {advice}: {command})")
    r.manual.append(f"Add {display} to your PATH (in {advice}: {command})")


def _startup_files(f: Facts) -> tuple[str, list[Path], str]:
    """The user's shell, every startup file it may read, and where main advises the PATH line."""
    shell = Path(f.environ.get("SHELL") or ("/bin/zsh" if sys.platform == "darwin" else "/bin/bash")).name
    home = f.account
    if shell == "zsh":
        zdotdir = f.environ.get("ZDOTDIR", "").strip()
        base = Path(str(home) + zdotdir[1:]) if zdotdir.startswith("~") else Path(zdotdir) if zdotdir else home
        return shell, [base / ".zprofile", base / ".zshrc"], (f"{zdotdir.rstrip('/')}/.zprofile" if zdotdir
                                                              else "~/.zprofile")
    if shell == "fish":
        xdg = f.environ.get("XDG_CONFIG_HOME", "").strip()
        if os.path.isabs(xdg):
            return shell, [Path(xdg) / "fish" / "config.fish"], f"{xdg.rstrip('/')}/fish/config.fish"
        return shell, [home / ".config" / "fish" / "config.fish"], "~/.config/fish/config.fish"
    *logins, bashrc = startup = [home / ".bash_profile", home / ".bash_login", home / ".profile", home / ".bashrc"]
    if shell != "bash":
        return shell, startup, "~/.bash_profile" if logins[0].is_file() and not bashrc.is_file() else "~/.bashrc"
    login = next((p for p in logins if p.is_file() and os.access(p, os.R_OK)), None)
    return shell, startup, f"~/.bashrc and ~/{login.name if login else '.profile'}"


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return Path(os.path.normpath(path))


def external_tools(r: Report, f: Facts) -> None:
    from hermes.core.platform import Search, which

    r.section("External Tools")
    search = Search.parse(f.environ.get("PATH", ""), f.environ.get("PATHEXT"))
    git = _pm_tool(f, "git")
    git_path, git_detail = (git, "(pm store)") if git else (which("git", search), "")
    r.check(git_path, ("git", git_detail), ("git not found", "(optional)"))
    rg = _pm_tool(f, "ripgrep")
    rg_path, rg_detail = (rg, "(pm store)") if rg else (which("rg", search), "")
    if not r.check(rg_path, ("ripgrep (rg)", f"{rg_detail} (faster file search)".strip()),
                   ("ripgrep (rg) not found", "(file search uses grep fallback)")):
        installer = "pkg" if _termux(f) else "sudo apt"
        r.info(f"Install for faster search: {installer} install ripgrep")
    _docker(r, f, search)
    _ssh(r, f, search)
    _plugin_terminal_rows(r, f)
    if _pm_tool(f, "node"):
        r.ok("Node.js")
    elif _termux(f):
        r.info("Node.js not found (optional; install on Termux with: pkg install nodejs)")
    else:
        r.warn("Node.js not found", "(optional; run: hermes pm install node)")
    _chromium(r, f, search)
    _lightpanda(r, f)


# A cloud provider's name as main's provider plugins label it.
_CLOUD_LABELS = {"browser-use": "Browser Use", "browserbase": "Browserbase", "firecrawl": "Firecrawl"}


def _lightpanda(r: Report, f: Facts) -> None:
    """`main`'s `_check_lightpanda`: with `browser.engine: lightpanda`, what shadows it (in the order a browser
    session is made: a CDP override, the real-profile consent, a cloud provider), else whether the binary is
    found. Config-only: nothing is launched or asked."""
    from hermes.tools import browser, runtime

    tools = ToolContext(f.home, f.path, f.env, Config(f.config, f.written), "doctor", "cli", ConversationState())
    settings = browser.read_settings(tools)
    if settings.engine != "lightpanda":
        return
    reason = ""
    if settings.cdp_override:
        reason = "a CDP override is active (/browser connect or browser.cdp_url)"
    elif settings.real_profile:
        reason = "browser.use_real_profile is on (Lightpanda cannot load a Chromium profile)"
    elif settings.cloud is not None:
        reason = (f"cloud provider {_CLOUD_LABELS.get(settings.cloud.name, settings.cloud.name)} is selected "
                  "(browser.cloud_provider, or auto-detected from credentials)")
    if reason:
        r.warn("browser.engine=lightpanda is shadowed", f"({reason})")
        r.info("Fix: pick Lightpanda in `hermes tools` → Browser Automation, or set browser.engine: auto")
    elif not r.check(runtime.lightpanda(f.path, f.env),
                     ("Lightpanda", "(Hermes spawns `lightpanda serve` per browser session)"),
                     ("Lightpanda selected but binary not found", "(browser tools will fail until it is installed)")):
        r.info(browser.LIGHTPANDA_INSTALL)


def _docker(r: Report, f: Facts, search: Search) -> None:
    """The container runtime the docker backend would use. With that backend chosen, main asks the
    runtime `<cli> version` (the request the backend itself makes; socket proxies allow it where they
    refuse `info`): read-only, bounded, and answered by a local socket, so it works offline."""
    from hermes.core.platform import which
    from hermes.tools.exec.policy import docker_binary

    binary = docker_binary(f.env, lambda name: which(name, search))
    runtime = "Podman" if binary and "podman" in os.path.basename(binary).lower() else "Docker"
    contained = container_in(f.environ)
    if contained and terminal_backend(f) != "docker":
        # main: no docker-in-docker by default, so the local backend is meant (an explicit docker one is checked)
        r.info("Running inside a container — using local terminal backend (docker-in-docker is not configured "
               "by default)")
    if terminal_backend(f) != "docker":
        if binary:
            r.ok(runtime, "(optional)")
        elif _termux(f):
            r.info("Docker backend is not available inside Termux (expected on Android)")
        elif not contained:   # the line above already says why there is none
            r.warn("Docker/Podman not found", "(optional)")
        return
    if not binary:
        r.fail("Docker or Podman not installed", "(needed for the 'docker' terminal backend)",
               issue="Install Docker or Podman, or run `hermes setup terminal` to switch backend.")
        return
    if _answers(binary, f.env):
        r.ok(runtime, "(daemon running)" if runtime == "Docker" else "(reachable)")
        return
    start = "Start Docker and retry" if runtime == "Docker" else "Run `podman machine start` and retry"
    r.fail(f"{runtime} daemon not running" if runtime == "Docker" else f"{runtime} not reachable",
           "(needed for the 'docker' terminal backend)",
           issue=f"{start}, or run `hermes setup terminal` to switch backend.")


def _ssh(r: Report, f: Facts, search: Search) -> None:
    """`main`'s `_check_ssh_backend`: with the ssh backend chosen, the host is configured and a batch-mode
    `ssh <user>@<host> echo ok` (5 s to connect) answers within 15 s."""
    from hermes.core.platform import which

    if checked_backend(f) != "ssh":
        return
    settings = policy(Config(f.config, f.written), f.env)
    if not settings.ssh_host:
        r.fail("SSH host not configured", "(needed for the 'ssh' terminal backend)",
               issue="run `hermes setup terminal` and enter the SSH host and user.")
        return
    command = [which("ssh", search) or "ssh", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes"]
    if settings.ssh_port != 22:
        command += ["-p", str(settings.ssh_port)]
    if settings.ssh_key:
        command += ["-i", expand_user(settings.ssh_key, f.environ)]
    command += [f"{settings.ssh_user}@{settings.ssh_host}" if settings.ssh_user else settings.ssh_host, "echo ok"]
    try:
        answered = subprocess.run(command, env=dict(f.env), stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=15, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        answered = False
    if answered:
        r.ok(f"SSH connection to {settings.ssh_host}")
    else:
        r.fail(f"SSH connection to {settings.ssh_host}", issue=f"Check SSH configuration for {settings.ssh_host}")


def _answers(binary: str, env: Mapping[str, str]) -> bool:
    import subprocess

    try:
        return subprocess.run([binary, "version"], env=dict(env), stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=10, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _termux(f: Facts) -> bool:
    from hermes.core.platform import is_termux

    return is_termux(f.environ)


def _pm_tool(f: Facts, name: str) -> str | None:
    """The binary pm has selected for *name* in this install, read from its records only."""
    try:
        tool = find_tool(Layout.resolve(environ={**f.environ, "HERMES_HOME": str(f.path)}), name)
    except (OSError, ValueError, KeyError):
        return None
    return str(tool.binary) if tool is not None and tool.binary is not None else None


def _install_chromium(r: Report, f: Facts) -> str | None:
    """`--fix` fetches the pinned Chromium through pm (`main` acquires it only on --fix)."""
    try:
        tool = ensure_tool(Layout.resolve(environ={**f.environ, "HERMES_HOME": str(f.path)}), "chromium")
    except (InstallError, OSError, RuntimeError) as error:
        r.warn("Chromium install failed", f"({error})")
        return None
    return str(tool.binary) if tool.binary is not None else None


def _chromium(r: Report, f: Facts, search: Search) -> None:
    """The Chromium browser_exec would launch, in the launcher's order: `browser.executable_path`
    (a file, or a name on PATH), else pm's. main shows the pin without looking at it; a pin that is
    not on this machine is named instead, as the launcher names it."""
    from hermes.core.platform import which

    browser = f.section("browser")
    pin = browser.get("executable_path")
    pin = os.path.expanduser(pin.strip()) if isinstance(pin, str) else ""
    if pin:
        found = pin if os.path.isfile(pin) else which(pin, search)
        hint = (f"browser.executable_path is set to {pin}, which is not a browser on this machine: fix the path, "
                "or clear it to use Hermes's Chromium.")
    else:
        found, hint = _pm_tool(f, "chromium"), ""
        if not found and f.fix and not _termux(f):
            found = _install_chromium(r, f)
    if found:
        r.ok("Chromium", f"({found})")
        return
    provider = str(browser.get("cloud_provider") or "").strip().lower()
    if f.env_value("BROWSER_CDP_URL") or browser.get("cdp_url"):
        reason = "a CDP override is set"
    elif str(browser.get("engine") or "").strip().lower() == "lightpanda":
        reason = "browser.engine is lightpanda"   # its own engine (main's _chromium_not_needed_reason order)
    else:
        reason = f"cloud provider {provider} is selected" if provider not in ("", "local") else ""
    if reason:
        r.info(f"Chromium not installed (not needed: {reason})")
        return
    r.warn("Chromium not installed", "(browser_exec cannot start a local browser)")
    if not hint and _termux(f):
        hint = ("No Chromium found: pm builds none for Termux. Install one with `pkg install x11-repo && pkg install "
                "chromium`, or set browser.executable_path.")
    r.info(hint or "Chromium is not installed: run `hermes pm install chromium`.")
