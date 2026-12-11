"""The hardline floor: commands that never run, whatever the approval mode.

Each check reads the programs the view runs (launchers peeled, carried code re-read), heredoc
bodies included as `main`'s floor reads them. Quoted text that only a non-shell program receives
is data and never reaches these checks.
"""

from __future__ import annotations

import re

from hermes.tools.approval.detect._rx import lazy
from hermes.tools.approval.detect import _paths as paths
from collections.abc import Callable

from hermes.tools.approval.detect._lex import Cmd, Script
from hermes.tools.approval.detect._match import ExecTest, Hit, first, in_cmds, in_execs, operands, path_of, win_path
from hermes.tools.approval.detect._view import Exec, View

RM = ("rm", "rm.exe")
_WIN_DELETE = ("remove-item", "ri", "rm", "rd", "rmdir", "del", "erase", "remove-item.exe", "rd.exe", "del.exe")
_RECURSE_RE = lazy(r"-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?![a-z0-9_])|/s(?![a-z0-9_])", re.IGNORECASE)
_MKFS_RE = lazy(r"mkfs(?:\.[a-z0-9]+)?(?:[^a-z0-9_].*)?")
_DD_RAW_RE = lazy(r"(?<![a-z0-9_])of=/dev/(?:sd|nvme|hd|mmcblk|vd|xvd)", re.IGNORECASE)
_OTHER_DESTRUCTIVE = frozenset({"format-volume", "format", "format.com", "remove-item", "ri", "rm", "rd", "rmdir",
                                "del", "erase", "dd", "kill", "shutdown", "reboot", "halt", "poweroff", "init",
                                "telinit", "systemctl"})
_FORK_BOMB = ":(){:|:&};:"


def _execs(view: View, names: tuple[str, ...], test: ExecTest) -> Hit | None:
    """Floors read every program, a heredoc body that `cat` only copies included (as `main` does)."""
    return in_execs(view, names, test, inert=True)


def _cmds(view: View, test: Callable[[Cmd], bool]) -> Hit | None:
    return in_cmds(view, test, inert=True)


def _rm_operand(ex: Exec, test: object) -> bool:
    check = test if callable(test) else None
    return check is not None and any(check(path_of(w)) for w in operands(ex))


def rm_root(view: View) -> Hit | None:
    return _execs(view, RM, lambda ex: _rm_operand(ex, paths.root_collapse))


def _narrowed(ex: Exec) -> bool:
    """PowerShell's `-Include <literal>` deletes only matches (`rm -r C:/* -Include *.tmp`)."""
    args = ex.args
    for k, v in enumerate(args):
        if v in ("/s", "--"):
            return False
        low = v.lower()
        if low.startswith("-inc"):
            value = low.split(":", 1)[1] if ":" in low else (args[k + 1].lower() if k + 1 < len(args) else "")
            if value and not re.search(r"[,$`(){}@]", value) and value.strip("*?.") != "":
                return k + 2 >= len(args) or args[k + 2] != ","
    return False


def rm_drive_root(view: View) -> Hit | None:
    return _execs(view, ("rm",), lambda ex: not _narrowed(ex) and any(
        paths.drive_root(win_path(w)) for w in operands(ex)))


def win_drive_root(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        if not any(_RECURSE_RE.fullmatch(v) for v in ex.args) or _narrowed(ex):
            return False
        return any(paths.drive_root(part) for w in ex.argv[1:] for part in win_path(w).split(","))

    return _execs(view, _WIN_DELETE, test)


def rm_system_dir(view: View) -> Hit | None:
    return _execs(view, RM, lambda ex: _rm_operand(ex, paths.system_dir))


def rm_home(view: View) -> Hit | None:
    return _execs(view, RM, lambda ex: _rm_operand(ex, paths.home_dir))


def mkfs(view: View) -> Hit | None:
    best: Hit | None = None
    for ex in view.execs:
        if any(_MKFS_RE.fullmatch(n) for n in ex.names) and (best is None or ex.tier < best[0]):
            best = (ex.tier, ex.cmd.text)
    return best


def dd_device(view: View) -> Hit | None:
    return _execs(view, ("dd", "dd.exe"), lambda ex: any(_DD_RAW_RE.search(v) for v in ex.args))


def redirect_device(view: View) -> Hit | None:
    return _cmds(view, lambda cmd: any(">" in r.op and paths.raw_device(r.target.value.lower())
                                         for r in cmd.redirs))


def fork_bomb(view: View) -> Hit | None:
    return first(_fork_text(view, masked=True), _fork_function(view))


def fork_text_any(view: View) -> Hit | None:
    return _fork_text(view, masked=False)


def _fork_text(view: View, masked: bool) -> Hit | None:
    for script in view.scripts:
        if ":" in script.source and _FORK_BOMB in _compact(script.source, masked):
            return (0, script.source)
    return None


def _compact(text: str, masked: bool) -> str:
    out: list[str] = []
    quote = ""
    for c in text:
        if quote:
            if c == quote:
                quote = ""
            continue
        if masked and c in "'\"":
            quote = c
            continue
        if not c.isspace():
            out.append(c)
    return "".join(out)


def _fork_function(view: View) -> Hit | None:
    for script in view.scripts:
        for func in script.funcs:
            if func.last >= func.first and _calls_itself(script, func.name, func.first, func.last):
                return (1, script.source)
    return None


def _calls_itself(script: Script, name: str, lo: int, hi: int) -> bool:
    body = script.cmds[lo:hi + 1]
    piped = any(c.words and c.words[0].value == name and (c.sep in ("|", "&") or (
        c.prev is not None and c.prev.words and c.prev.words[0].value == name)) for c in body)
    return piped and any(c.words and c.words[0].value == name for c in script.cmds[hi + 1:])


def kill_all(view: View) -> Hit | None:
    return _execs(view, ("kill",), lambda ex: "-1" in ex.args)


def shutdown(view: View) -> Hit | None:
    return _execs(view, ("shutdown", "reboot", "halt", "poweroff", "shutdown.exe", "reboot.exe", "halt.exe",
                           "poweroff.exe"), lambda ex: True)


def _first_arg(ex: Exec, test: object) -> bool:
    args = [v for v in ex.args if not v.startswith("-")]
    return bool(args) and callable(test) and bool(test(args[0].lower()))


def init_level(view: View) -> Hit | None:
    return _execs(view, ("init",), lambda ex: _first_arg(ex, _runlevel))


def telinit_level(view: View) -> Hit | None:
    return _execs(view, ("telinit",), lambda ex: _first_arg(ex, _runlevel))


def _runlevel(v: str) -> bool:
    return v[:1] in ("0", "6") and (len(v) == 1 or not (v[1].isalnum() or v[1] == "_"))


def systemctl_power(view: View) -> Hit | None:
    return _execs(view, ("systemctl",), lambda ex: _first_arg(
        ex, lambda v: v in ("poweroff", "reboot", "halt", "kexec")))


def _previews(view: View, ex: Exec) -> bool:
    """A bare `-WhatIf` of this invocation only previews, unless another destructive verb runs too."""
    low = [w.raw.lower() for w in ex.argv[1:]]
    k = next((k for k, v in enumerate(low) if v.rstrip("\"'") == "-whatif"), None)
    if k is None or any(v.startswith("-whatif:") for v in low):
        return False
    if any(c in v for v in low[:k] for c in "\"'`(){}$@#") or (k and low[k - 1].endswith(",")):
        return False  # a quote, splat or expansion may carry -WhatIf:$false; `srv, -WhatIf` is an array element
    return not any(e is not ex and not e.names.isdisjoint(_OTHER_DESTRUCTIVE) for e in view.execs)


def ps_power(view: View) -> Hit | None:
    return _execs(view, ("restart-computer", "stop-computer"), lambda ex: not _previews(view, ex))


def format_volume(view: View) -> Hit | None:
    return _execs(view, ("format-volume",), lambda ex: True)


def format_drive(view: View) -> Hit | None:
    return _execs(view, ("format", "format.com"), lambda ex: bool(ex.args) and bool(
        re.match(r"[a-z]:", ex.args[0].lower())))


def clear_disk(view: View) -> Hit | None:
    return _execs(view, ("clear-disk",), lambda ex: not _previews(view, ex))


def grep_malformed(view: View) -> Hit | None:
    """An unterminated quote, an option missing its value, or `-P` with no pattern: `main` refuses."""
    return _execs(view, ("grep", "egrep"), _grep_broken)


_GREP_VALUED_LONG = frozenset({"--after-context", "--before-context", "--binary-files", "--context", "--directories",
                               "--devices", "--exclude", "--exclude-dir", "--exclude-from", "--include", "--label",
                               "--max-count", "--regexp", "--file"})


def _grep_broken(ex: Exec) -> bool:
    if ex.cmd.unterminated:
        return True
    args = ex.args
    pcre = explicit = False
    operand = False
    i, options = 0, True
    while i < len(args):
        v = args[i]
        if options and v == "--":
            options = False
        elif options and v.startswith("--"):
            opt, eq, _ = v.partition("=")
            pcre = pcre or opt == "--perl-regexp"
            explicit = explicit or opt in ("--regexp", "--file")
            if opt in _GREP_VALUED_LONG and not eq:
                if i + 1 >= len(args):
                    return True
                i += 1
        elif options and v.startswith("-") and v != "-":
            for k, ch in enumerate(v[1:], start=2):
                pcre = pcre or ch == "P"
                explicit = explicit or ch in "ef"
                if ch in "ABCDdefm":
                    if k == len(v) and i + 1 >= len(args):
                        return True
                    i += 1 if k == len(v) else 0
                    break
        else:
            operand = True
        i += 1
    return not explicit and not operand and pcre
