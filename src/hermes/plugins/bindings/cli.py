"""`hermes <name> ...` for a plugin's `[[cli]]` command.

The entry asks `route` only when the first word is not a built-in command, so built-in commands never read a
manifest. The plugin's `arguments(parser)` builds its flags on a parser of its own (imported only now), and
`handler(args, ctx)` runs inline: it is the process's whole job, so it gets no deadline, but every exception
is still caught at the boundary (a `SystemExit` from the handler is its exit code, as with any command).
"""

import argparse
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core import worktrees
from hermes.plugins.runtime.facts import TerminalUI

if TYPE_CHECKING:
    from hermes.core.home import Home


def hermes_argv(home: Home) -> tuple[str, ...]:
    """How to run this same Hermes for this profile from a program the plugin starts."""
    launcher = Path(sys.argv[0]).resolve() if sys.argv and sys.argv[0] else None
    if launcher is None or not launcher.is_file() or launcher.suffix == ".py":
        found = shutil.which("hermes")
        launcher = Path(found) if found else None
    base = (str(launcher),) if launcher is not None else (sys.executable, "-c",
                                                          "from hermes.cli.entry import main; raise SystemExit(main())")
    return base if home.profile.is_default else (*base, "-p", home.profile.name)


def route(home: Home, environ: Mapping[str, str], word: str, args: list[str]) -> int | None:
    """Run plugin command *word* with *args*; None when no enabled plugin owns *word*."""
    from hermes.plugins.runtime.discover import has_any

    if not has_any(home):
        return None
    from hermes_plugin import CliContext

    from hermes.plugins.runtime.call import Failed
    from hermes.plugins.runtime.host import Plugins

    plugins = Plugins.open(home, environ, cwd=Path.cwd())
    found = next(((e, c) for e, c in plugins.each_enabled(lambda m: m.cli) if c.name == word), None)
    if found is None:
        hint = next((e.id for e in plugins.entries if e.manifest and not e.usable
                     and any(c.name == word for c in e.manifest.cli)), None)
        if hint:
            print(f"`hermes {word}` comes from the plugin {hint}, which is not enabled. Enable it with: "
                  f"hermes plugins enable {hint}", file=sys.stderr)
            return 1
        return None
    entry, command = found
    try:
        parser = argparse.ArgumentParser(prog=f"hermes {word}", description=command.description or command.help)
        if command.arguments is not None:
            made = plugins.call(entry.id, command.arguments, parser)
            if isinstance(made, Failed):
                print(f"hermes {word}: plugin {entry.id} failed to set up its arguments: {made.reason}",
                      file=sys.stderr)
                return 1
        namespace = parser.parse_args(args)
        context = CliContext(plugin=plugins.activation(entry.id).handle, hermes=hermes_argv(home),
                             environ=dict(environ), home=home.path,
                             new_worktree=lambda cwd: worktrees.chat(environ, cwd),
                             ui=TerminalUI() if sys.stdin.isatty() and sys.stdout.isatty() else None,
                             install_program=lambda name: install_program(home, environ, name))
        result = plugins.call(entry.id, command.handler, namespace, context)
        if isinstance(result, Failed):
            if isinstance(result.error, SystemExit):
                code = result.error.code
                if isinstance(code, str):  # as Python does for `sys.exit("message")`
                    print(code, file=sys.stderr)
                return code if isinstance(code, int) else (0 if code is None else 1)
            print(f"hermes {word}: plugin {entry.id} failed: {result.reason}", file=sys.stderr)
            return 1
        return result if isinstance(result, int) and not isinstance(result, bool) else 0
    finally:
        sys.stdout.flush()
        plugins.close()


def install_program(home: Home, environ: Mapping[str, str], name: str) -> Path:
    """pm's tool *name* for this install, installed now when missing (the person ran a setup command)."""
    from hermes_plugin import PluginError

    import pm

    layout = pm.Layout.resolve({**environ, "HERMES_HOME": str(home.path)})
    try:
        tool = pm.ensure_tool(layout, name)
    except (pm.InstallError, KeyError) as failed:
        raise PluginError(f"could not install {name}: {failed}") from None
    if not tool.binary:
        raise PluginError(f"{name} was installed but has no program to run")
    return Path(tool.binary)
