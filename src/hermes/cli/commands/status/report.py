"""Detailed status from the selected profile, with network checks only on explicit request."""

import importlib.util
import json
import socket
import sqlite3
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import psutil

from hermes.cli.commands.config.read import install_root
from hermes.cli.commands.doctor.network import OPENROUTER_MODELS
from hermes.cli.commands.status import BOLD, CYAN, DIM, GREEN, RED, YELLOW, TurnView, facts, model_line, provider_line
from hermes.cli.commands.status.accounts import accounts
from hermes.core import proc
from hermes.core.config.migration_table import DEFAULT_SANDBOX_IMAGE
from hermes.core.config.views import ConfigRoot, TerminalSection
from hermes.core.scalars import parse_bool
from hermes.gateway.ondemand import ServiceState, observe
from hermes.slash.session import relative_time
from hermes.store import SchemaMismatch
from hermes.store.sessions import inspect_history

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.home import Home


class Report:
    def __init__(self, paint: Callable[..., str]) -> None:
        self.paint = paint
        self.lines: list[str] = []

    def section(self, name: str) -> None:
        self.lines.extend(("", self.paint(f"◆ {name}", CYAN, BOLD)))

    def field(self, label: str, value: object) -> None:
        self.lines.append(f"  {label:<14}{value}")

    def detail(self, label: str, value: object) -> None:
        self.lines.append(f"    {label:<12}{value}")

    def flag(self, label: str, ok: bool, text: str, *, width: int = 14) -> None:
        mark = self.paint("✓", GREEN) if ok else self.paint("✗", RED)
        self.lines.append(f"  {label:<{width}}{mark} {text}")

    def row(self, label: str, ok: bool, text: str, *, width: int = 12, gap: int = 2) -> None:
        self.flag(f"{label:<{width}}" + " " * gap, ok, text, width=0)


def report(ctx: Context, view: TurnView, paint: Callable[..., str]) -> list[str]:
    home = ctx.home
    out = Report(paint)
    out.section("Environment")
    out.field("Project:", install_root())
    out.field("Python:", sys.version.split()[0])
    present = (home.path / ".env").is_file()
    out.flag(".env file:", present, "exists" if present else "not found")
    out.field("Model:", model_line(view))
    out.field("Provider:", provider_line(view, home))
    accounts(out, home, view)
    _terminal(out, view)
    out.section("Messaging Platforms")
    platforms = facts.platform_rows(view.config, view.environ)
    for name, label, live, channel in sorted(platforms, key=lambda item: item[1].lower()):
        if name in facts.LABELLED:
            detail = f" (home: {channel})" if channel else ""
            out.row(label, live, ("configured" if live else "not configured") + detail)
    _gateway(out, ctx, view)
    out.section("Scheduled Jobs")
    out.field("Jobs:", facts.jobs(home))
    _sessions(out, home, view)
    if ctx.args.deep:
        _checks(out, view.environ.get("OPENROUTER_API_KEY", ""))
    out.lines.append("")
    for line in ("─" * 60, "  Run 'hermes doctor' for detailed diagnostics", "  Run 'hermes setup' to configure"):
        out.lines.append(paint(line, DIM))
    out.lines.append("")
    return out.lines


def _terminal(out: Report, view: TurnView) -> None:
    out.section("Terminal Backend")
    env = view.environ
    terminal = view.config.view(TerminalSection)
    backend = env.get("TERMINAL_ENV") or terminal.backend
    out.field("Backend:", backend)
    if backend == "ssh":
        out.field("SSH Host:", env.get("TERMINAL_SSH_HOST") or "(not set)")
        out.field("SSH User:", env.get("TERMINAL_SSH_USER") or "(not set)")
    elif backend in ("docker", "daytona"):
        out.field(f"{backend.title()} Image:", env.get(f"TERMINAL_{backend.upper()}_IMAGE", DEFAULT_SANDBOX_IMAGE))
    elif backend == "vercel_sandbox":
        out.field("Image:", env.get("TERMINAL_VERCEL_RUNTIME") or terminal.vercel_runtime
                  or env.get("TERMINAL_VERCEL_IMAGE") or terminal.vercel_image)
        sdk = importlib.util.find_spec("vercel") is not None
        out.flag("SDK:", sdk, "installed" if sdk else
                 "missing (run hermes setup terminal and select Vercel Sandbox, then restart Hermes)")
        _vercel_auth(out, view)
        persist = parse_bool(env.get("TERMINAL_CONTAINER_PERSISTENT"), terminal.container_persistent)
        out.field("Persistence:", "snapshot filesystem" if persist else "ephemeral filesystem")
        out.field("Processes:", "live processes do not survive cleanup, snapshots, or sandbox recreation")
    sudo = bool(env.get("SUDO_PASSWORD"))
    out.flag("Sudo:", sudo, "enabled" if sudo else "disabled")


def _vercel_auth(out: Report, view: TurnView) -> None:
    names = ("VERCEL_TOKEN", "VERCEL_PROJECT_ID", "VERCEL_TEAM_ID")
    present = ", ".join(name for name in names if view.environ.get(name))
    missing = ", ".join(name for name in names if not view.environ.get(name))
    hint = "recommended: set VERCEL_TOKEN, VERCEL_PROJECT_ID, and VERCEL_TEAM_ID"
    if view.environ.get("VERCEL_OIDC_TOKEN"):
        out.flag("Auth:", True, "OIDC token via VERCEL_OIDC_TOKEN")
        details = ["mode: OIDC", "active env: VERCEL_OIDC_TOKEN",
                   "note: OIDC tokens are development-only; use access-token auth for deployments and "
                   "long-running processes"]
        if present:
            details.append(f"also present: {present}")
    elif not missing:
        out.flag("Auth:", True, f"access token + project/team via {present}")
        details = ["mode: access token", f"active env: {present}"]
    elif present:
        out.flag("Auth:", False, f"partial access-token auth (missing {missing})")
        details = ["mode: incomplete access token", f"present env: {present}", f"missing env: {missing}",
                   f"{hint} together"]
    else:
        out.flag("Auth:", False, "not configured")
        details = [hint, "development-only alternative: set VERCEL_OIDC_TOKEN"]
    for line in details:
        out.field("Auth detail:", line)


def _gateway(out: Report, ctx: Context, view: TurnView) -> None:
    home = ctx.home
    out.section("Gateway Service")
    gateway = observe(home, ctx.environ)
    out.flag("Status:", gateway.running, gateway.description)
    if gateway.via_default:
        out.field("Manage with:", "hermes gateway status   # from the default profile")
    else:
        out.field("Manager:", gateway.manager)
        if gateway.pid is not None:
            out.field("PID(s):", gateway.pid)
        if gateway.served:
            out.field("Serves:", ", ".join(gateway.served))
        if gateway.manual:
            out.field("Service:", "installed but not managing the current running gateway")
        elif gateway.service is ServiceState.STOPPED:
            out.field("Service:", "installed but stopped")
        elif gateway.service is ServiceState.UNKNOWN:
            out.field("Service:", "unknown")
    if web := facts.web_row(home, view.config, view.environ):
        out.field("Web:", web)


def _legacy_count(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return "0"
    except (OSError, ValueError):
        return "(error reading sessions file)"
    count = sum(not key.startswith("_") for key in data) if isinstance(data, dict) else 0
    return f"{count} session(s)"


def _sessions(out: Report, home: Home, view: TurnView) -> None:
    out.section("Sessions")
    try:
        with inspect_history(home.path, preserve_sidecars=True) as reader:
            count, latest = reader.active_gateway_sessions() if reader else (0, None)
    except (OSError, sqlite3.Error, SchemaMismatch):
        count, latest = 0, None
    out.field("Active:", f"{count} session(s)" if count else _legacy_count(home.path / "sessions" / "sessions.json"))
    if latest:
        out.lines.append(f"  Last activity:{relative_time(latest, time.time()):>13}")
    cap = view.config.view(ConfigRoot).max_concurrent_sessions
    if cap and cap > 0:
        _slots(out, home.path / "runtime" / "active_sessions.json", cap)


def _slots(out: Report, path: Path, cap: int) -> None:
    """Read the original registry without creating its lock or pruning a running gateway's file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = []
    entries = data.get("entries") if isinstance(data, dict) else data
    held: list[tuple[float, str, str]] = []
    now = time.time()
    for entry in entries if isinstance(entries, list) else ():
        if not isinstance(entry, dict):
            continue
        try:
            pid = proc.ProcessId(entry.get("pid")).pid
            started = float(entry.get("started_at") or now)
            if proc.ProcessId.read(pid) is None or not 0 < started <= now:
                continue
            # The original registry records wall-clock process creation time, not OS ticks.
            birth = entry.get("process_start_time")
            if birth is not None and abs(psutil.Process(pid).create_time() - float(birth)) >= 0.001:
                continue
            surface, session = entry.get("surface"), entry.get("session_id")
            held.append((started, surface if isinstance(surface, str) and surface else "unknown",
                         session if isinstance(session, str) and session else "?"))
        except (ValueError, TypeError, OverflowError, psutil.Error):
            continue
    out.field("Slots:", out.paint(f"{len(held)}/{cap} in use", YELLOW if len(held) >= cap else GREEN))
    for start, surface, session in sorted(held):
        hours, minutes = divmod(int((now - start) // 60), 60)
        age = (f"{hours}h" if hours else "") + (f"{minutes}m" if minutes or not hours else "")
        out.lines.append(f"                {surface:<17} {session:<24} {age}")


def _checks(out: Report, key: str) -> None:
    out.section("Deep Checks")
    if key:
        try:
            response = httpx.get(OPENROUTER_MODELS, headers={"Authorization": f"Bearer {key}"}, timeout=10)
            ok = response.status_code == 200
            out.flag("OpenRouter:", ok, "reachable" if ok else f"error ({response.status_code})")
        except (httpx.HTTPError, ValueError, OSError) as error:
            out.flag("OpenRouter:", False, f"error: {error}".replace(key, "***"))
    try:
        with socket.socket() as sock:
            sock.settimeout(1)
            taken = sock.connect_ex(("127.0.0.1", 18789)) == 0
    except OSError:
        return
    out.field("Port 18789:", "in use" if taken else "available")
