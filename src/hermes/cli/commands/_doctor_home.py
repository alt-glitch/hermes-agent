"""The doctor's home sections: Auth Providers, Directory Structure (with the state.db, cron and
checkpoint rows), Web Surface & Sessions, Skills Hub, Memory Provider, the plugin rows, NeMo Relay
Plugins and Profiles. Everything is read with `stat`, `read` and `access`: nothing is opened for
writing and no probe file is staged (main stages a write probe in cron/; this build asks `access`).
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from hermes.cli.commands._doctor_facts import Facts
from hermes.cli.commands._doctor_host import human_bytes
from hermes.cli.commands._doctor_report import Report
from hermes.cli.context import NotBuilt

SIGN_INS = ("nous", "openai-codex", "minimax-oauth", "xai-oauth")
CORE_MEMORY = frozenset({"", "default", "builtin", "built-in", "none"})
UNIT_DIRS = ("~/.config/systemd/user", "/etc/systemd/user", "/etc/systemd/system", "/usr/lib/systemd/user",
             "/usr/lib/systemd/system", "/lib/systemd/system")
UNIT_WORDS = ("hermes-serve", "hermes-dashboard", "hermes-backend")
LOW_FREE_BYTES = 100 << 20
HOG_BYTES = 1 << 30


def refuse_unbuilt(f: Facts) -> None:
    from hermes.core.scalars import parse_bool

    for snapshot in _auth_snapshots(f):
        stored = snapshot.data.get("providers")
        if any((isinstance(stored, dict) and stored.get(p)) or snapshot.rows(p) for p in SIGN_INS):
            raise NotBuilt("hermes doctor (with a stored sign-in: the Auth Providers rows)")
    if (f.path / "state.db").exists():
        raise NotBuilt("hermes doctor (with a state.db: its health and stats rows)")
    if (f.path / "cache" / "scratch" / ".prune_stuck.json").exists():
        raise NotBuilt("hermes doctor (with scratch entries the prune skips)")
    checkpoints = f.section("checkpoints")
    if parse_bool(checkpoints.get("enabled", False), False):
        raise NotBuilt("hermes doctor (with checkpoints enabled: their footprint row)")
    sessions = f.section("dashboard").get("sessions")
    if (sessions is not None and str(sessions).strip().lower() != "gateway") or _gateway_config(f).get("webapp"):
        raise NotBuilt("hermes doctor (with dashboard.sessions or webapp configured)")
    if _unit_files(f):
        raise NotBuilt("hermes doctor (with a serve or dashboard service installed)")
    if str(f.section("memory").get("provider") or "").strip().lower() not in CORE_MEMORY:
        raise NotBuilt("hermes doctor (with an external memory provider)")
    plugins = f.section("plugins")
    enabled, disabled = plugins.get("enabled"), plugins.get("disabled")
    if plugins.get("disabled_by_update") or (isinstance(enabled, list) and isinstance(disabled, list)
                                             and set(map(str, enabled)) & set(map(str, disabled))):
        raise NotBuilt("hermes doctor (with plugins turned off: the plugin loader's rows)")
    if _named_profiles(f):
        raise NotBuilt("hermes doctor (with named profiles: the Profiles rows)")


def _auth_snapshots(f: Facts) -> list:
    """This home's `auth.json`, and the root's for a named profile (main falls back to it)."""
    from hermes.model import AuthStore

    found = [f.auth]
    if f.home.root != f.path:
        found.append(AuthStore.at(f.home.root).read())
    return found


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


def _named_profiles(f: Facts) -> bool:
    profiles = f.home.root / "profiles"
    try:
        return any(entry.is_dir() for entry in profiles.iterdir())
    except OSError:
        return False


def auth_providers(r: Report, f: Facts) -> None:
    from hermes.core.platform import Search, which

    r.section("Auth Providers")
    r.warn("Nous Portal auth", "(not logged in)")
    r.warn("OpenAI Codex auth", "(not logged in)")
    r.info("No Codex credentials stored. Run `hermes auth add openai-codex --type oauth` to authenticate.")
    if not which("codex", Search.parse(f.environ.get("PATH", ""), f.environ.get("PATHEXT"))):
        r.info("codex CLI not installed (optional — only required to import tokens from an existing Codex CLI login)")
    r.warn("MiniMax OAuth", "(not logged in)")
    r.warn("xAI OAuth", "(not logged in)")
    r.info("No xAI OAuth credentials stored. Select xAI Grok OAuth (SuperGrok / Premium+) in `hermes model`.")


def directory_structure(r: Report, f: Facts) -> None:
    from hermes.core.scalars import parse_bool

    r.section("Directory Structure")
    shown = f.shown
    _exists(r, f.path, f"{shown} directory exists", f"{shown} not found")
    memory = f.section("memory") if f.config_exists else {}
    notes = parse_bool(memory.get("memory_enabled", True), True)
    user = parse_bool(memory.get("user_profile_enabled", True), True)
    for name in ["cron", "sessions", "logs", "skills"] + (["memories"] if notes or user else []):
        _exists(r, f.path / name, f"{shown}/{name}/ exists", f"{shown}/{name}/ not found")
    _scratch(r, f)
    _soul(r, f)
    if not (notes or user):
        r.info("Built-in memory files disabled by config")
    else:
        memories = f.path / "memories"
        existed = memories.exists()
        _exists(r, memories, f"{shown}/memories/ directory exists", f"{shown}/memories/ not found")
        for on, name in ((notes, "MEMORY.md"), (user, "USER.md")):
            if not (on and existed):
                continue
            if (memories / name).exists():
                r.ok(f"{name} exists ({len((memories / name).read_text(encoding='utf-8-sig').strip())} chars)")
            else:
                r.info(f"{name} not created yet (will be created when the agent first writes a memory)")
    r.info(f"{shown}/state.db not created yet (will be created on first session)")
    _cron(r, f)


def _exists(r: Report, path: Path, ok: str, missing: str) -> None:
    if path.exists():
        r.ok(ok)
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
    if f.environ.get("HERMES_HOSTING", "").strip().lower() == "nous_cloud":
        r.ok("Hermes Cloud manages the web surface")
    else:
        r.ok("gateway owns sessions")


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


def memory_provider(r: Report, f: Facts) -> None:
    r.section("Memory Provider")
    r.ok("Built-in memory active", "(no external provider configured — this is fine)")


def relay_plugins(r: Report, f: Facts) -> None:
    """This build has no NeMo Relay runtime: main's words for a platform without it."""
    r.section("NeMo Relay Plugins")
    r.ok("NeMo Relay is not available on this platform")
