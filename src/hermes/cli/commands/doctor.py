"""`hermes doctor`: the diagnostic run, and `--ack ID` (records that the user has read a security
advisory).

The run reads every domain main's doctor reads (the install, config.yaml and `.env`, the credential
a turn finds, the home's directories, the tools, the network) and prints main's sections in main's
order and words. It never writes: no file, no directory, no lock (READ-SURFACE-DIVERGENCE; main
seeds a fresh home just by running). Every section is computed before the first line prints, so a
form this build cannot answer yet raises `NotBuilt` with nothing on stdout; only the network probes
run while printing, under main's status line. `--fix` and `--live` are not built.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.yaml import Document

# The advisories this build knows, by id (main's `hermes_cli/security_advisories.py`).
ADVISORIES = ("shai-hulud-2026-05",)
RED, GREEN, RESET = "\033[31m", "\033[32m", "\033[0m"


def main(ctx: Context) -> int:
    if ctx.args.ack:
        return ack(ctx, ctx.args.ack)
    if getattr(ctx.args, "fix", False):
        raise NotBuilt("hermes doctor --fix")
    if getattr(ctx.args, "live", False):
        raise NotBuilt("hermes doctor --live")
    return run(ctx)


def run(ctx: Context) -> int:
    from hermes.cli.commands import (
        _doctor_config,
        _doctor_home,
        _doctor_host,
        _doctor_net,
        _doctor_profiles,
        _doctor_tools,
    )
    from hermes.cli.commands._doctor_facts import gather
    from hermes.cli.commands._doctor_report import Painter, Report, render

    facts = gather(ctx)
    for module in (_doctor_host, _doctor_config, _doctor_home, _doctor_net, _doctor_tools):
        module.refuse_unbuilt(facts)
    report = Report()
    for check in (
        _doctor_host.security_advisories, _doctor_config.mcp_security, _doctor_host.python_environment,
        _doctor_host.certificates, _doctor_host.required_packages, _doctor_config.configuration,
        _doctor_config.retired_model, _doctor_config.xai_retirement, _doctor_config.session_reset,
        _doctor_home.auth_providers, _doctor_config.dashboard_sign_in, _doctor_home.directory_structure,
        _doctor_home.web_surface, _doctor_host.command_installation, _doctor_host.external_tools,
        _doctor_net.connectivity, _doctor_tools.tool_availability, _doctor_home.skills_hub,
        _doctor_home.memory_provider, _doctor_home.relay_plugins, _doctor_profiles.profiles,
    ):
        check(report, facts)
    environ = ctx.environ
    return render(report, Painter(environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb"
                                  and sys.stdout.isatty()))


def ack(ctx: Context, advisory: str) -> int:
    """Add *advisory* to `security.acked_advisories` (a list; anything else there is replaced)."""
    from hermes.core.config.store import ConfigStore, Unreadable

    if advisory not in ADVISORIES:
        _say(ctx, f"Unknown advisory ID: {advisory!r}. Known IDs: {', '.join(sorted(ADVISORIES))}", RED)
        return 2

    def change(doc: Document) -> None:
        existing = doc.get(("security", "acked_advisories"))
        existing = list(existing) if isinstance(existing, list) else []
        if advisory not in existing:
            doc.set(("security", "acked_advisories"), [*existing, advisory])

    try:
        ConfigStore(ctx.home.path).update(change)
    except (Unreadable, ValueError, OSError):
        _say(ctx, f"  ✗ Could not save the acknowledgement for {advisory}. Make sure {_shown(ctx)}/config.yaml is "
             f"writable (`hermes config path` prints the exact file), then re-run `hermes doctor --ack {advisory}`.",
             RED)
        return 1
    _say(ctx, f"  ✓ Acknowledged advisory {advisory}. It will no longer trigger startup banners.", GREEN)
    return 0


def _say(ctx: Context, text: str, colour: str) -> None:
    environ = ctx.environ
    painted = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()
    print(f"{colour}{text}{RESET}" if painted else text)


def _shown(ctx: Context) -> str:
    from hermes.core import paths

    account = paths.user_home(ctx.environ) or os.path.expanduser("~")
    try:
        return "~/" + ctx.home.path.relative_to(account).as_posix()
    except ValueError:
        return str(ctx.home.path)
