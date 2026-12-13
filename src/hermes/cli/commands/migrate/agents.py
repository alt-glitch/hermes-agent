"""`hermes migrate` (bare) and `hermes migrate <agent>`: find another agent's setup and run the `agent-importers`
plugin's `hermes import-agent <agent>` in a child process, which owns the preview, the confirmation and what gets
imported.

The importers are left out of this version (operator, 2026-12-13): `main`'s catalog plugin is written for its
plugin API and is not ported. Without a plugin for this API that provides the command, both say so plainly and
change nothing (no catalog install); a profile that has one installed (a later port) runs it as before.

The prompts are `main`'s line prompts (a closed stdin takes the default, `HERMES_NONINTERACTIVE=1` asks
nothing); the agent checklist is the setup menu (all ticked; without a terminal, all of them).
"""

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.context import Context
from hermes.cli.paint import RED, YELLOW, painter
from hermes.core.home import account_home
from hermes.plugins import commands as plugin_commands
from hermes.services.migrate.agents import BY_NAME, PLUGIN, SOURCES, Flags, Source, detect, import_argv
from hermes.services.setup.menu import CANCEL, Choice
from hermes.services.setup.steps import Line, Tone
from hermes.services.setup.terminal import show

if TYPE_CHECKING:
    from hermes.cli.table.migrate import Agent, Migrate, OpenClaw, Routines

_HERMES = (sys.executable, "-P", "-m", "hermes.cli")


def _noninteractive(ctx: Context[object]) -> bool:
    return ctx.environ.get("HERMES_NONINTERACTIVE", "").strip().lower() in {"1", "true", "yes", "on"}


def _say(*lines: Line) -> None:
    show(lines)


def _info(text: str) -> Line:
    return Line(f"  {text}", Tone.INFO)


def _header(title: str) -> None:
    _say(Line(""), Line(""), Line(f"◆ {title}", Tone.HEADER))


def _warning(text: str) -> None:
    _say(Line(f"⚠ {text}", Tone.WARNING))


# -- bare `hermes migrate` ----------------------------------------------------------------------------


def offer(ctx: Context[Migrate]) -> int:
    found = detect(account_home(ctx.environ))
    if not _importer(ctx):
        lead = "Found: " + ", ".join(s.label for s, _ in found) + ". " if found else ""
        _say(_info(lead + _NOT_HERE))
        return 0
    if found and not _noninteractive(ctx):
        _offer(ctx, found)
        return 0
    lead = ("Found: " + ", ".join(s.label for s, _ in found) + ". " if found
            else "No other agent setup found on this computer. ")
    _say(_info(lead + "Import one with: " + ", ".join(f"hermes migrate {s.name}" for s in SOURCES)))
    return 0


def _offer(ctx: Context[object], found: list[tuple[Source, Path]]) -> None:
    account = str(account_home(ctx.environ))
    context = ("Found on this computer: " + ", ".join(
        f"{s.label} ({str(p).replace(account, '~', 1)})" for s, p in found) + ".",
        "Hermes can bring over its settings, memories, skills and MCP servers.",
        "You'll see a preview and confirm before anything changes.")
    _header("Coming from another agent?")
    _say(*(_info(line) for line in context))
    names = " or ".join(s.label for s, _ in found) if len(found) <= 2 else "any of them"
    if not _yes_no(ctx, f"Import your setup from {names}?"):
        _say(_info(f"Skipped. Import later with: hermes plugins install {PLUGIN}, then hermes import-agent"))
        return
    picked = _pick(found)
    if not picked or not _ensure_plugin(ctx):
        return
    for source in picked:
        _import(ctx, source, Flags())


def _yes_no(ctx: Context[object], question: str) -> bool:
    """`main`'s prompt_yes_no outside setup, default yes: Enter or a closed stdin is yes."""
    paint = painter(ctx.environ)
    while True:
        try:
            value = input(paint(f"{question} [Y/n]: ", YELLOW)).strip().lower()
        except KeyboardInterrupt:
            print()
            raise SystemExit(1) from None
        except EOFError:
            print()
            return True
        answer = {"": True, "y": True, "yes": True, "n": False, "no": False}.get(value)
        if answer is not None:
            return answer
        print(paint("✗ Please enter 'y' or 'n'", RED))


def _pick(found: list[tuple[Source, Path]]) -> list[Source]:
    """One found: that one (the question named it). Several: a checklist, all ticked; Esc keeps them all."""
    if len(found) == 1:
        return [found[0][0]]
    every = frozenset(range(len(found)))
    menu = Choice("Which agents should Hermes import from?", [s.label for s, _ in found], chosen=set(every))
    outcome = menu.pick_many()
    chosen = every if outcome is CANCEL or not isinstance(outcome, frozenset) else outcome
    if not chosen:
        _say(_info("Nothing selected, so nothing was imported."))
    return [found[i][0] for i in sorted(chosen)]


# -- `hermes migrate <agent>` -------------------------------------------------------------------------


def openclaw(ctx: Context[OpenClaw]) -> int:
    a = ctx.args
    return _named(ctx, "openclaw", Flags(a.dry_run, a.overwrite, a.yes, False, a.migrate_secrets, _path(a.source)))


def claude_code(ctx: Context[Agent]) -> int:
    return _named(ctx, "claude-code", _plain(ctx.args))


def codex(ctx: Context[Agent]) -> int:
    return _named(ctx, "codex", _plain(ctx.args))


def cursor(ctx: Context[Agent]) -> int:
    return _named(ctx, "cursor", _plain(ctx.args))


def grok_bot(ctx: Context[Routines]) -> int:
    return _named(ctx, "grok-bot", _routines(ctx.args))


def openbot(ctx: Context[Routines]) -> int:
    return _named(ctx, "openbot", _routines(ctx.args))


def _path(raw: str | None) -> Path | None:
    return Path(raw).expanduser() if raw else None


def _plain(a: Agent) -> Flags:
    return Flags(a.dry_run, a.overwrite, a.yes, source=_path(a.source))


def _routines(a: Routines) -> Flags:
    return Flags(a.dry_run, a.overwrite, a.yes, a.activate_routines, source=_path(a.source), bots=tuple(a.bot or ()))


def _named(ctx: Context[object], name: str, flags: Flags) -> int:
    if not _ensure_plugin(ctx):
        return 1
    return 1 if _import(ctx, BY_NAME[name], flags) else 0


# -- the plugin and its child -------------------------------------------------------------------------


_NOT_HERE = ("Importing other agents is not available in this version of Hermes, so nothing was imported; the other "
             "agent's files are left as they are.")


def _importer(ctx: Context[object]) -> bool:
    """Whether the profile has an `agent-importers` plugin this Hermes can run (written for its plugin API)."""
    return (ctx.home.path / "plugins" / PLUGIN / "plugin.toml").is_file()


def _ensure_plugin(ctx: Context[object]) -> bool:
    """The profile's importer plugin enabled; without one, the plain message that importing is left out."""
    if not _importer(ctx):
        print()
        _warning(_NOT_HERE)
        return False
    if plugin_commands.enable_plugin(ctx.home, ctx.environ, PLUGIN) == 0:
        return True
    _warning(f"The '{PLUGIN}' plugin could not be enabled, so nothing was imported. "
             f"Try again later with: hermes plugins enable {PLUGIN}")
    return False


def _import(ctx: Context[object], source: Source, flags: Flags) -> int:
    """`hermes import-agent <source>` in a child process, so the plugin's command is wired; it previews and
    asks before changing anything. An install from before the plugin gained this importer refuses it in
    argparse (exit 2) before asking anything: the plugin is updated once and the import tried again."""
    _header(f"Importing from {source.label}")
    argv = import_argv(_HERMES, ctx.home, source, flags, from_setup=False)
    env = {**ctx.environ, "HERMES_HOME": str(ctx.home.path)}
    code = subprocess.run(argv, env=env, check=False).returncode
    if code == 2:
        print()
        _say(_info(f"Your '{PLUGIN}' plugin predates the {source.label} importer. Updating it..."))
        if plugin_commands.update_plugins(ctx.home, PLUGIN, yes=True) == 0:
            code = subprocess.run(argv, env=env, check=False).returncode
    if code == 2:
        _warning(f"The {source.label} import did not run. If the error names an invalid choice or "
                 f"unrecognized arguments, update the plugin first: hermes plugins update {PLUGIN}")
    elif code:
        _warning(f"The {source.label} import stopped with errors; see the report above.")
    return code
