"""Two verbs only a terminal client asks for.

`i18n.catalog`: the client's words in the profile's language, `main`'s TUI pack (`locales/<lang>.tui.yaml`), as
`main`'s TUI gateway serves it.

`skin.get`: the active skin's look (`display.skin`: the profile's `skins/<name>.yaml`, else a built-in, else the
default), as `main`'s TUI gateway sends it at start and on `skin.changed`.

`shell.exec`: the terminal's `!command`, as `main`'s TUI gateway runs it (`tui_gateway/methods_tools.py`
`shell.exec`): a person typed it, so it runs in a shell (pipes and redirects are the feature) in the terminal's
working directory, for at most 30 seconds, without the credentials this server holds; a command the
dangerous-command rules flag is refused with the rule's description (the agent runs those, with approval); what it
printed is masked for secrets before it crosses to the client and tailed to 4,000 and 2,000 characters.
"""

import subprocess
from typing import TYPE_CHECKING

from hermes.core import skins
from hermes.core.i18n import Strings
from hermes.core.redact import Mode, Redactor
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Fail
from hermes.tools.approval.detect import Context, scan
from hermes.tools.exec import child_environ

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.rpc.server import Call, Handlers

TIMEOUT_S = 30
_MASK = Mode(force=True, urls=True)


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SKIN_GET)(skin)
    handlers.add(m.I18N_CATALOG)(catalog)
    handlers.add(m.SHELL_EXEC)(shell_exec)


def skin(call: Call[Services], params: m.Empty) -> m.SkinLook:
    home = call.services.home
    display = config_files.read(home).merged.get("display")
    name = display.get("skin") if isinstance(display, dict) else None
    look = skins.load(name if isinstance(name, str) and name else "default", home.path)
    return m.SkinLook(name=look.name, colors=look.colors, light_colors=look.light_colors, dark_colors=look.dark_colors,
                      branding=look.branding, tool_prefix=look.tool_prefix, banner_logo=look.banner_logo,
                      banner_hero=look.banner_hero)


def catalog(call: Call[Services], params: m.ReadCatalog) -> m.Catalog:
    home = call.services.home
    strings = Strings.for_profile(home.path, config_files.read(home).merged, config_files.environ(home))
    return m.Catalog(lang=strings.language, messages=strings.surface(params.surface))


def shell_exec(call: Call[Services], params: m.ShellExec) -> m.ShellResult:
    command = params.command.strip()
    environ = config_files.environ(call.services.home)
    found = scan(command, context=Context(home=environ.get("HOME", ""), hermes_home=str(call.services.home.path),
                                          cwd=params.cwd))
    if (hard := found.hardline) is not None:
        return m.ShellResult(outcome=m.ShellRefused(reason=hard.key, hardline=True))
    if (risky := found.primary) is not None:
        return m.ShellResult(outcome=m.ShellRefused(reason=risky.key, hardline=False))
    try:
        done = subprocess.run(command, shell=True, cwd=params.cwd or None, env=child_environ(environ),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        return m.ShellResult(outcome=m.ShellTimedOut(seconds=TIMEOUT_S))
    except OSError as error:  # the directory is gone or is not one
        raise Fail("invalid_params", f"cannot run in {params.cwd}: {error.strerror}", path="$.cwd") from None
    redactor = Redactor()
    return m.ShellResult(outcome=m.ShellRan(stdout=str(redactor.redact(done.stdout, _MASK))[-4000:],
                                            stderr=str(redactor.redact(done.stderr, _MASK))[-2000:],
                                            code=done.returncode))
