"""The doctor's home sections: Auth Providers, Directory Structure (with the state.db, cron and
checkpoint rows), Web Surface & Sessions, Skills Hub, Memory Provider, the plugin rows, NeMo Relay
Plugins and Profiles. Everything is read with `stat`, `read` and `access`: nothing is opened for
writing and no probe file is staged (main stages a write probe in cron/; this build asks `access`).
"""

import contextlib
import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from hermes.cli.commands.doctor.facts import Facts
from hermes.cli.commands.doctor.host import human_bytes
from hermes.cli.commands.doctor.report import Report
from hermes.cli.commands.doctor.state_db import checkpoint_notice, state_db
from hermes.cli.context import NotBuilt
from hermes.core.config.store import Config
from hermes.services.memory import State, backends

SIGN_INS = (("nous", "Nous Portal auth"), ("openai-codex", "OpenAI Codex auth"), ("minimax-oauth", "MiniMax OAuth"),
            ("xai-oauth", "xAI OAuth"))
CORE_MEMORY = frozenset({"", "default", "builtin", "built-in", "none"})
UNIT_DIRS = ("~/.config/systemd/user", "/etc/systemd/user", "/etc/systemd/system", "/usr/lib/systemd/user",
             "/usr/lib/systemd/system", "/lib/systemd/system")
UNIT_WORDS = ("hermes-serve", "hermes-dashboard", "hermes-backend")
LOW_FREE_BYTES = 100 << 20
SOUL_TEMPLATE = ("# Hermes Agent Persona\n\n<!-- Edit this file to customize how Hermes communicates. -->\n\n"
                 "You are Hermes, a helpful AI assistant.\n")
HOG_BYTES = 1 << 30


def refuse_unbuilt(f: Facts) -> None:
    if (f.path / "cache" / "scratch" / ".prune_stuck.json").exists():
        raise NotBuilt("hermes doctor (with scratch entries the prune skips)")
    if _unit_files(f):
        raise NotBuilt("hermes doctor (with a serve or dashboard service installed)")
    plugins = f.section("plugins")
    enabled, disabled = plugins.get("enabled"), plugins.get("disabled")
    if isinstance(enabled, list) and isinstance(disabled, list) and set(map(str, enabled)) & set(map(str, disabled)):
        raise NotBuilt("hermes doctor (with a plugin in both plugins.enabled and plugins.disabled: the loader's rows)")


def selector(f: Facts) -> str:
    """main's `profile_cli_selector`: the `-p NAME ` a copied command needs to reach this home: a
    named profile's own name; `-p default ` for the root only while another profile is sticky."""
    if not f.home.profile.is_default:
        return f"-p {f.home.profile.name} "
    sticky = f.home.store.read_sticky()
    return "-p default " if sticky and sticky != "default" else ""


def _gateway_config(f: Facts) -> dict:
    """config.yaml of the home whose gateway serves this one (the root's, for a named profile)."""
    if f.home.root == f.path:
        return dict(f.written)
    from hermes.core.config.store import ConfigStore, Unreadable

    try:
        return dict(ConfigStore(f.home.root).user())
    except Unreadable:
        return {}


def _unit_files(f: Facts) -> bool:
    for folder in UNIT_DIRS:
        path = f.account / folder[2:] if folder.startswith("~/") else Path(folder)
        try:
            names = os.listdir(path)
        except OSError:
            continue
        if any(word in name for name in names for word in UNIT_WORDS):
            return True
    return False


def auth_providers(r: Report, f: Facts) -> None:
    """One row per sign-in provider, from the model package's read-only view: a login a turn would
    send (or refresh first, or that is only benched for now) is logged in."""
    from hermes.core.platform import Search, which
    from hermes.model import CredentialState, inventory

    r.section("Auth Providers")
    try:
        views = inventory(f.path, f.config, f.env)
    except (ValueError, OSError) as error:
        r.warn("Auth provider status", f"(could not check: {error})")
        return
    held = (CredentialState.READY, CredentialState.REFRESH_DUE, CredentialState.COOLING)
    sel = selector(f)
    for provider, label in SIGN_INS:
        view = views.get(provider)
        if view is not None and view.state in held and not view.source.startswith("env:"):
            r.ok(label, _logged_in_detail(f, provider))
            continue
        r.warn(label, "(not logged in)")
        expired = view is not None and view.state is CredentialState.SIGN_IN_AGAIN
        if provider == "openai-codex":
            login = f"hermes {sel}auth add openai-codex --type oauth"
            r.info(f"Codex sign-in was rejected or revoked. Run `{login}` to re-authenticate." if expired
                   else f"No Codex credentials stored. Run `{login}` to authenticate.")
            if not which("codex", Search.parse(f.environ.get("PATH", ""), f.environ.get("PATHEXT"))):
                r.info("codex CLI not installed (optional — only required to import tokens from an existing Codex CLI "
                       "login)")
        elif provider == "xai-oauth":
            r.info("xAI OAuth sign-in was rejected or revoked. Re-authenticate with `hermes model`." if expired else
                   "No xAI OAuth credentials stored. Select xAI Grok OAuth (SuperGrok / Premium+) in `hermes model`.")


def _logged_in_detail(f: Facts, provider: str) -> str:
    if provider != "minimax-oauth":
        return "(logged in)"
    stored = f.auth.data.get("providers")
    state = stored.get(provider) if isinstance(stored, dict) else None
    region = state.get("region", "global") if isinstance(state, dict) else "global"
    return f"(logged in, region={region})"


def directory_structure(r: Report, f: Facts) -> None:
    from hermes.core.scalars import parse_bool

    r.section("Directory Structure")
    shown = f.shown
    _exists(r, f, f.path, f"{shown} directory exists", f"Created {shown} directory", f"{shown} not found")
    memory = f.section("memory") if f.config_exists else {}
    notes = parse_bool(memory.get("memory_enabled", True), True)
    user = parse_bool(memory.get("user_profile_enabled", True), True)
    for name in ["cron", "sessions", "logs", "skills"] + (["memories"] if notes or user else []):
        _exists(r, f, f.path / name, f"{shown}/{name}/ exists", f"Created {shown}/{name}/",
                f"{shown}/{name}/ not found")
    _scratch(r, f)
    _soul(r, f)
    if not (notes or user):
        r.info("Built-in memory files disabled by config")
    else:
        memories = f.path / "memories"
        existed = memories.exists()
        _exists(r, f, memories, f"{shown}/memories/ directory exists", f"Created {shown}/memories/",
                f"{shown}/memories/ not found")
        for on, name in ((notes, "MEMORY.md"), (user, "USER.md")):
            if not (on and existed):
                continue
            if (memories / name).exists():
                r.ok(f"{name} exists ({len((memories / name).read_text(encoding='utf-8-sig').strip())} chars)")
            else:
                r.info(f"{name} not created yet (will be created when the agent first writes a memory)")
    state_db(r, f, selector(f))
    _cron(r, f)
    checkpoint_notice(r, f)


def _exists(r: Report, f: Facts, path: Path, ok: str, created: str, missing: str) -> None:
    if path.exists():
        r.ok(ok)
    elif f.fix:
        path.mkdir(parents=True, exist_ok=True)
        r.repaired(created)
    else:
        r.warn(missing, "(will be created on first use)")


def _usage(root: Path) -> int:
    total = 0
    for directory, _dirs, files in os.walk(root, onerror=lambda _error: None):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(directory, name)).st_size
    return total


def _scratch(r: Report, f: Facts) -> None:
    shown = f.shown
    scratch = f.path / "cache" / "scratch"
    r.ok(f"{shown}/cache/scratch/ is the scratch dir (TMPDIR; {human_bytes(_usage(scratch))}, entries pruned "
         "after 24h idle)")
    hogs = []
    try:
        entries = [e for e in (f.path / "cache").iterdir()
                   if e.is_dir() and not e.is_symlink() and e.name not in ("scratch", "terminal")]
    except OSError:
        entries = []
    for entry in entries:
        if (size := _usage(entry)) >= HOG_BYTES:
            hogs.append((entry.name, size))
    for name, size in sorted(hogs, key=lambda item: -item[1]):
        r.warn(f"{shown}/cache/{name}/ is {human_bytes(size)} and outside every pruner (only cache/scratch/ and "
               "cache/terminal/ are reaped) — move task files under cache/scratch/<task>/ or delete it")
    tmpdir = f.environ.get("TMPDIR", "")
    if tmpdir and tmpdir != f.environ.get("HERMES_SCRATCH_DIR", ""):
        r.info(f"TMPDIR={tmpdir} is set by you or the OS, so Hermes leaves it alone")


def _soul(r: Report, f: Facts) -> None:
    soul = f.path / "SOUL.md"
    if not soul.exists():
        r.warn(f"{f.shown}/SOUL.md not found", "(create it to give Hermes a custom personality)")
        if f.fix:
            soul.parent.mkdir(parents=True, exist_ok=True)
            soul.write_text(SOUL_TEMPLATE, encoding="utf-8")
            r.repaired(f"Created {f.shown}/SOUL.md with basic template")
        return
    lines = soul.read_text(encoding="utf-8-sig").strip().splitlines()
    if any(line.strip() and not line.strip().startswith(("<!--", "-->", "#")) for line in lines):
        r.ok(f"{f.shown}/SOUL.md exists (persona configured)")
    else:
        r.info(f"{f.shown}/SOUL.md exists but is empty — edit it to customize personality")


def _cron(r: Report, f: Facts) -> None:
    """main stages a write probe; reading the permission bits answers the same question without one."""
    cron = f.path / "cron"
    shown = f.shown
    if cron.is_dir():
        error = None
        if os.statvfs(cron).f_flag & os.ST_RDONLY:
            error = "EROFS: Read-only file system"
        elif not os.access(cron, os.W_OK | os.X_OK):
            error = "EACCES: Permission denied"
        if error is not None:
            r.warn(f"{shown}/cron/ is NOT writable ({error}) — scheduled cron jobs are being skipped")
            r.issues.append(f"Cron store {cron} is not writable: free disk space, remount it read-write, or fix "
                            f"permissions on {cron}")
            return
        free = shutil.disk_usage(cron).free if os.geteuid() != 0 else _root_free(cron)
        if free < LOW_FREE_BYTES:
            r.warn(f"{shown}/cron/ filesystem has only {human_bytes(free)} free — cron jobs stop when it fills")
            r.issues.append(f"Free disk space on the filesystem holding {cron}")
            return
    r.ok(f"{shown}/cron/ store is writable")


def _root_free(path: Path) -> int:
    stats = os.statvfs(path)
    return stats.f_bfree * stats.f_frsize


def web_surface(r: Report, f: Facts) -> None:
    r.section("Web Surface & Sessions")
    """Who owns this home's chat sessions. This build has neither the gateway Webapp nor a
    standalone serve/dashboard, so the gateway always does; a setting asking for either is named."""
    if f.environ.get("HERMES_HOSTING", "").strip().lower() == "nous_cloud":
        r.ok("Hermes Cloud manages the web surface")
        return
    r.ok("gateway owns sessions")
    sessions = f.section("dashboard").get("sessions")
    if sessions is not None and str(sessions).strip().lower() != "gateway":
        r.info("dashboard.sessions asks a standalone serve/dashboard to keep sessions; this build has none, so the "
               "gateway keeps them")
    webapp = _gateway_config(f).get("webapp")
    if isinstance(webapp, dict) and webapp.get("enabled") is True:
        r.warn("gateway Webapp not served", "(webapp.enabled is true; this build's gateway has no Webapp yet)")


def skills_hub(r: Report, f: Facts) -> None:
    r.section("Skills Hub")
    hub = f.path / "skills" / ".hub"
    if r.check(hub.exists(), "Skills Hub directory exists",
               ("Skills Hub directory not initialized", "(run: hermes skills list)")):
        lock = hub / "lock.json"
        if lock.exists():
            try:
                count = len(json.loads(lock.read_text(encoding="utf-8-sig")).get("installed", {}))
                r.ok(f"Lock file OK ({count} hub-installed skill(s))")
            except Exception:
                r.warn("Lock file", "(corrupted or unreadable)")
        quarantine = hub / "quarantine"
        held = sum(1 for d in quarantine.iterdir() if d.is_dir()) if quarantine.exists() else 0
        if held > 0:
            r.warn(f"{held} skill(s) in quarantine", "(pending review)")
    if f.view.owner:
        return
    if f.env_value("GITHUB_TOKEN") or f.env_value("GH_TOKEN"):
        r.ok("GitHub token configured", "(validity checked under API Connectivity)")
    else:
        r.check(_gh_signed_in(f), ("GitHub authenticated via gh CLI", "(full API access — no GITHUB_TOKEN needed)"),
                ("No GITHUB_TOKEN", f"(60 req/hr rate limit — set in {f.shown}/.env for better rates)"))


def _gh_signed_in(f: Facts) -> bool:
    from hermes.core.platform import Search, which

    gh = which("gh", Search.parse(f.env.get("PATH", ""), f.env.get("PATHEXT")))
    if not gh:
        return False
    try:
        done = subprocess.run([gh, "auth", "status"], capture_output=True, timeout=10, check=False,
                              env={**f.env, "GH_NO_UPDATE_NOTIFIER": "1"}, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def plugins_turned_off(r: Report, f: Facts) -> None:
    """`main`'s `_check_plugins_disabled_by_update`: the plugins an update turned off (config.yaml's
    `plugins.disabled_by_update` record, for the names still in `plugins.disabled`); every later update retries
    them. Read from the file as written, as `main`'s `read_home_selection` reads it."""
    plugins = f.written.get("plugins")
    plugins = plugins if isinstance(plugins, Mapping) else {}
    record, disabled = plugins.get("disabled_by_update"), plugins.get("disabled")
    off = set(map(str, disabled)) if isinstance(disabled, list) else set()
    entries = {str(name): entry for name, entry in record.items() if str(name) in off} \
        if isinstance(record, Mapping) else {}
    if not entries:
        return
    r.section("Plugins Turned Off by an Update")
    for name, entry in entries.items():
        reason = str(entry.get("reason") or "") if isinstance(entry, Mapping) else ""
        r.warn(f"{name} is off", f"({reason})" if reason else "")
        r.manual.append(f"Plugin '{name}' was turned off by an update; a later update retries it, "
                        f"or run: hermes plugins enable {name}")


def memory_provider(r: Report, f: Facts) -> None:
    """Report the availability of the selected backend without starting unrelated providers."""
    r.section("Memory Provider")
    memory = f.section("memory") if f.config_exists else {}
    name = str(memory.get("provider") or "").strip()
    if name.lower() in CORE_MEMORY:
        r.ok("Built-in memory active", "(no external provider configured — this is fine)")
        return
    disabled = f.section("plugins").get("disabled")
    if isinstance(disabled, list) and name in map(str, disabled):
        r.warn(f"{name} is turned off", "(plugins.disabled lists it, so built-in memory is used)")
        r.manual.append(f"Memory provider '{name}' is turned off — run: hermes plugins enable {name}")
        return
    if f.view.owner:
        r.info(f"{name} configured (profile runs elsewhere, provider probe skipped)")
        return
    found = backends(f.home, f.environ, Path.cwd(), Config(f.config, f.written), name)
    for choice in found:
        if choice.name == name and choice.state is State.AVAILABLE:
            r.ok(f"{name} provider active")
            return
        if choice.name == name and choice.state in (State.FAILED, State.UNAVAILABLE):
            r.warn(f"{name} configured but not available", "(check hermes memory status, built-in memory is used)")
            return
    r.warn(f"{name} configured but not available",
           "(no enabled memory backend for this provider, built-in memory is used)")


def relay_plugins(r: Report, f: Facts) -> None:
    """This build has no NeMo Relay runtime: main's words for a platform without it."""
    r.section("NeMo Relay Plugins")
    r.ok("NeMo Relay is not available on this platform")
