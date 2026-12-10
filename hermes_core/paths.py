"""Path spellings: `~` and `$VAR` expansion over a given environment, `..` as the OS applies it.

Pure where it can be: expansion reads only the mapping it is handed, so a home can be resolved
for another process's environment. `apply_pardir` touches the filesystem because the answer to
`link/..` depends on where the link points.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

_POSIX_VAR = re.compile(r"\$(\w+|\{[^}]*\}?)", re.ASCII)
_NT_VAR = re.compile(r"%([^%]+)%|\$(\w+|\{[^}]*\}?)", re.ASCII)


def expand_vars(text: str, environ: Mapping[str, str], *, nt: bool = os.name == "nt") -> str:
    """`$NAME` and `${NAME}` (and `%NAME%` on Windows) from *environ*; unknown names stay as written.

    Windows variable names are case-insensitive, so lookups there fold case."""
    if "$" not in text and not (nt and "%" in text):
        return text
    names = {key.upper(): value for key, value in environ.items()} if nt else environ

    def lookup(name: str, whole: str) -> str:
        return names.get(name.upper() if nt else name, whole)

    def repl(match: re.Match[str]) -> str:
        whole = match[0]
        if nt and match[1] is not None:
            return lookup(match[1], whole)
        name = match[2] if nt else match[1]
        if name.startswith("{"):
            if not name.endswith("}"):
                return whole
            name = name[1:-1]
        return lookup(name, whole)

    return (_NT_VAR if nt else _POSIX_VAR).sub(repl, text)


def user_home(environ: Mapping[str, str], *, nt: bool = os.name == "nt") -> str | None:
    """The account home *environ* names: `HOME` (POSIX, else the password database), or
    `USERPROFILE` then `HOMEDRIVE`+`HOMEPATH` (Windows). None when nothing names one."""
    if nt:
        names = {key.upper(): value for key, value in environ.items()}
        if names.get("USERPROFILE"):
            return names["USERPROFILE"]
        drive, path = names.get("HOMEDRIVE", ""), names.get("HOMEPATH", "")
        return drive + path if path else None
    if "HOME" in environ:
        return environ["HOME"]
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError, OSError):
        return None


def expand_user(text: str, environ: Mapping[str, str], *, nt: bool = os.name == "nt") -> str:
    """A leading `~` or `~user` expanded the way `os.path.expanduser` does, from *environ*.
    Both separators end the `~` word on Windows; only `/` on POSIX."""
    if not text.startswith("~"):
        return text
    seps = "\\/" if nt else "/"
    end = next((i for i, ch in enumerate(text) if i and ch in seps), len(text))
    if end == 1:
        home = user_home(environ, nt=nt)
    elif nt:
        own = user_home(environ, nt=True)
        home = None if own is None else os.path.join(os.path.dirname(own), text[1:end])
    else:
        try:
            import pwd

            home = pwd.getpwnam(text[1:end]).pw_dir
        except (ImportError, KeyError):
            home = None
    if home is None:
        return text
    home = home.rstrip(seps)
    return (home + text[end:]) or seps[-1]


def apply_pardir(spelled: str, cwd: str | None = None) -> str:
    """*spelled* made absolute with its `.`, `..` and repeated separators applied as POSIX applies
    them: a `..` after a symlink climbs the link's target (that prefix comes back real), any other
    `..` drops the component before it, so a symlinked root keeps its spelling. Windows collapses
    `..` lexically before the filesystem sees it, as `normpath` does.

    A missing component before a `..` is read as if it existed (the OS would fail there)."""
    if "\0" in spelled:
        raise ValueError("embedded null byte")
    if os.name == "nt":
        return os.path.normpath(os.path.join(cwd or os.getcwd(), spelled))
    absolute = spelled if spelled.startswith("/") else os.path.join(cwd or os.getcwd(), spelled)
    path = "/"
    for part in absolute.split("/"):
        if part == "..":
            path = os.path.dirname(os.path.realpath(path) if os.path.islink(path) else path)
        elif part and part != ".":
            path = os.path.join(path, part)
    return path
