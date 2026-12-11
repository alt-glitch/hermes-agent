"""The environment of a stdio MCP server: an allowlist, never Hermes's own environment minus a
list of known secrets (TS12).

A server gets the names a launcher needs (paths, user, locale, terminal, temp, `XDG_*`, the Windows
process and location variables), `HERMES_HOME`, the kanban board it may serve, and the `env` its
config entry grants. A credential Hermes reads is none of these, so it reaches the server only when
its entry names it (typically as `${VAR}`).
"""
from __future__ import annotations

from collections.abc import Mapping

_EXACT = frozenset({"PATH", "HOME", "USER", "LANG", "LC_ALL", "TERM", "SHELL", "TMPDIR", "HERMES_HOME",
                    "HERMES_KANBAN_DB", "HERMES_KANBAN_BOARD"})
_WINDOWS = frozenset({
    "ALLUSERSPROFILE", "APPDATA", "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432",
    "COMPUTERNAME", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "NUMBER_OF_PROCESSORS", "OS", "PATHEXT",
    "PROCESSOR_ARCHITECTURE", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PUBLIC",
    "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP", "USERDOMAIN", "USERNAME", "USERPROFILE", "WINDIR",
    "NODEFAULTCURRENTDIRECTORYINEXEPATH"})


def passes(name: str) -> bool:
    return name in _EXACT or name.upper() in _WINDOWS or name.startswith("XDG_")


def stdio_env(environ: Mapping[str, str], granted: Mapping[str, str]) -> dict[str, str]:
    env = {k: v for k, v in environ.items() if passes(k) and "\0" not in v}
    env.update({k: v for k, v in granted.items() if "\0" not in v and "=" not in k})
    return env
