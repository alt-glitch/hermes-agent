"""`hermes doctor`: the diagnostic run, and `--ack ID` (records that the user has read a security
advisory).

The run reads every domain main's doctor reads (the install, config.yaml and `.env`, the credential
a turn finds, the home's directories, the tools, the network) and prints main's sections in main's
order and words. It never writes: no file, no directory, no lock (READ-SURFACE-DIVERGENCE; main
seeds a fresh home just by running). Every section is computed before the first line prints, so a
form this build cannot answer yet raises `NotBuilt` with nothing on stdout; only the network probes
run while printing, under main's status line, and with `--live` the opt-in probes of each tool backend after them
(`live.py`).

`--fix` writes: it first gives the home the layout every start of `main` gives it (folders, SOUL.md), then each
check that can repair what it finds does so in place of the issue (`main`'s `should_fix` paths), and the summary
counts the repairs.
"""

import dataclasses
import os
import sys
from typing import TYPE_CHECKING

from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
from hermes.core.home import initialize

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.doctor import Doctor
    from hermes.core.config.yaml import Document

# The advisories this build knows, by id (main's `hermes_cli/security_advisories.py`).
ADVISORIES = ("shai-hulud-2026-05",)
RED, GREEN, RESET = "\033[31m", "\033[32m", "\033[0m"


def main(ctx: Context[Doctor]) -> int:
    if ctx.args.ack:
        return ack(ctx, ctx.args.ack)
    return run(ctx, fix=ctx.args.fix, live=ctx.args.live)


def run(ctx: Context[object], *, fix: bool = False, live: bool = False) -> int:
    from hermes.cli.commands.doctor import config, home, host, network, profiles, tools
    from hermes.cli.commands.doctor.facts import gather
    from hermes.cli.commands.doctor.report import Painter, Report, render

    facts = gather(ctx, fix=fix)
    remote = facts.view.owner
    modules = (host, config, home) if remote else (host, config, home, network, tools)
    for module in modules:
        module.refuse_unbuilt(facts)
    if remote and fix:
        # The backend that runs this profile maintains its files (REASONS: a profile run by a plugin elsewhere):
        # the report is the plain one.
        facts = dataclasses.replace(facts, fix=False)
        fix = False
    if fix:   # only once nothing is refused: a refused form writes nothing
        initialize(ctx.home.path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    report = Report(fixing=fix)
    if remote:
        report.info(remote.keys_note())
        report.info("Network and tool checks skipped. Run doctor where this profile runs for the full report.")
    for check in (
        host.security_advisories, config.mcp_security, host.python_environment,
        host.certificates, host.required_packages, config.configuration,
        config.retired_model, config.xai_retirement, config.session_reset,
        home.auth_providers, config.dashboard_sign_in, home.directory_structure,
        home.web_surface, host.command_installation, host.external_tools,
        network.connectivity, tools.tool_availability, home.skills_hub,
        home.memory_provider, home.relay_plugins, profiles.profiles,
    ):
        if remote and check in (host.external_tools, network.connectivity, tools.tool_availability):
            continue
        check(report, facts)
    if live:   # opt-in real calls, after every static check
        from hermes.cli.commands.doctor import live as live_probes

        live_probes.section(report, facts)
    environ = ctx.environ
    return render(report, Painter(environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb"
                                  and sys.stdout.isatty()))


def ack(ctx: Context[object], advisory: str) -> int:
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


def _say(ctx: Context[object], text: str, colour: str) -> None:
    environ = ctx.environ
    painted = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()
    print(f"{colour}{text}{RESET}" if painted else text)


def _shown(ctx: Context[object]) -> str:
    from hermes.core import paths

    account = paths.user_home(ctx.environ) or os.path.expanduser("~")
    try:
        return "~/" + ctx.home.path.relative_to(account).as_posix()
    except ValueError:
        return str(ctx.home.path)
