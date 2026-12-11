"""Launchers: commands that run another command, each with its own option grammar.

A row says which short options take a value, which long options take a separate value, which
options mean nothing runs (a query), how many positional words come before the carried program,
and which options carry shell code as their value. `peel` walks one argv with a row and returns
where the carried program starts, or the code a code-carrying option hands to a shell.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from hermes.tools.approval.detect._rx import lazy

_DURATION_RE = lazy(r"\+?(?:inf(?:inity)?|0[xX][0-9a-fA-F]+|(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[smhd]?",
                          re.IGNORECASE)
_ASSIGN_RE = lazy(r"[A-Za-z_][A-Za-z0-9_]*=")


@dataclass(frozen=True, slots=True)
class Launcher:
    values: str = ""
    long_values: frozenset[str] = frozenset()
    queries: frozenset[str] = frozenset()
    positionals: int = 0
    code: frozenset[str] = frozenset()
    attached: str = ""
    joins: bool = False
    assigns: bool = False
    subcommand: frozenset[str] = frozenset()


def _f(*names: str) -> frozenset[str]:
    return frozenset(names)


LAUNCHERS: dict[str, Launcher] = {
    "sudo": Launcher("ughpCDRTUrtac", _f("--user", "--group", "--host", "--prompt", "--chdir", "--auth-type",
                                          "--login-class", "--role", "--type", "--chroot", "--command-timeout",
                                          "--other-user", "--close-from"),
                     _f("-l", "--list", "-v", "--validate", "-K", "--remove-timestamp", "-V", "--version"),
                     assigns=True),
    "doas": Launcher("uC", queries=_f("-C")),
    "pkexec": Launcher(long_values=_f("--user")),
    "run0": Launcher("uDgM", _f("--user", "--group", "--chdir", "--machine", "--unit", "--property",
                                "--description", "--slice", "--setenv", "--nice", "--background")),
    "env": Launcher("uCa", _f("--unset", "--chdir", "--argv0"), code=_f("-S", "--split-string"), assigns=True),
    "nice": Launcher("n", _f("--adjustment")),
    "nohup": Launcher(),
    "setsid": Launcher(),
    "timeout": Launcher("sk", _f("--signal", "--kill-after"), positionals=1),
    "stdbuf": Launcher("ioe", _f("--input", "--output", "--error")),
    "ionice": Launcher("cn", _f("--class", "--classdata"), _f("-p", "-P", "-u", "--pid", "--pgid", "--uid")),
    "chrt": Launcher("TPD", _f("--sched-runtime", "--sched-period", "--sched-deadline"),
                     _f("-p", "--pid", "-m", "--max"), positionals=1),
    "taskset": Launcher(queries=_f("-p", "--pid"), positionals=1),
    "unshare": Launcher("RwSG", _f("--root", "--wd", "--setuid", "--setgid", "--propagation", "--setgroups",
                                   "--map-user", "--map-group", "--map-users", "--map-groups"), attached="muinpUCT"),
    "nsenter": Launcher("tSG", _f("--target", "--setuid", "--setgid"), attached="muinpUCTrw"),
    "strace": Launcher("oeEpsuaIOPSbX", _f("--output", "--signal", "--trace", "--attach", "--string-limit",
                                           "--user", "--env")),
    "ltrace": Launcher("oepsuaAnlDLEx", _f("--output", "--library")),
    "prlimit": Launcher("o", _f("--output"), _f("-p", "--pid"), attached="cdefilmnqrstuvxyRS"),
    "flock": Launcher("wE", _f("--wait", "--timeout", "--conflict-exit-code"), code=_f("-c", "--command"),
                      positionals=1),
    "unbuffer": Launcher(),
    "xargs": Launcher("adEILnPs", _f("--arg-file", "--delimiter", "--max-args", "--max-procs", "--max-chars",
                                     "--max-lines", "--process-slot-var"), _f("--show-limits", "--help",
                                                                              "--version"), attached="eil"),
    "time": Launcher("fo", _f("--format", "--output")),
    "command": Launcher(queries=_f("-v", "-V")),
    "builtin": Launcher(),
    "exec": Launcher("a"),
    "caffeinate": Launcher("tw"),
    "sandbox-exec": Launcher("fnpD"),
    "systemd-run": Launcher("upMHEsG", _f("--unit", "--property", "--machine", "--host", "--description",
                                         "--slice", "--setenv", "--uid", "--gid", "--nice", "--working-directory",
                                         "--on-active", "--on-calendar", "--on-boot", "--timer-property")),
    "firejail": Launcher(),
    "fakeroot": Launcher("is", _f("--lib", "--faked")),
    "eatmydata": Launcher(),
    "catchsegv": Launcher(),
    "dbus-run-session": Launcher(),
    "torify": Launcher(),
    "torsocks": Launcher("uPa"),
    "proxychains": Launcher("f"),
    "proxychains4": Launcher("f"),
    "numactl": Launcher("NmCipP", _f("--cpunodebind", "--membind", "--physcpubind", "--interleave",
                                     "--preferred"), _f("-s", "--show", "-H", "--hardware")),
    "cgexec": Launcher("g"),
    "setpriv": Launcher(long_values=_f("--reuid", "--regid", "--groups", "--inh-caps", "--ambient-caps",
                                       "--bounding-set", "--securebits", "--pdeathsig", "--selinux-label",
                                       "--apparmor-profile"), queries=_f("-d", "--dump")),
    "setarch": Launcher(positionals=1),
    "linux32": Launcher(),
    "linux64": Launcher(),
    "valgrind": Launcher(),
    "xvfb-run": Launcher("nsfewpl"),
    "chroot": Launcher(long_values=_f("--userspec", "--groups"), positionals=1),
    "gosu": Launcher(positionals=1),
    "su-exec": Launcher(positionals=1),
    "wsl": Launcher("du", _f("--distribution", "--user", "--cd")),
    "wsl.exe": Launcher("du", _f("--distribution", "--user", "--cd")),
    "watch": Launcher("n", _f("--interval"), attached="d", joins=True),
    "script": Launcher("TIOBEm", _f("--log-timing", "--log-in", "--log-out", "--log-io", "--echo"),
                       code=_f("-c", "--command"), attached="t"),
    "screen": Launcher("SceshpTt", queries=_f("-r", "-x", "-ls", "-list", "-wipe", "-Q", "-X")),
    "su": Launcher("sgGwu", _f("--shell", "--group", "--supp-group", "--whitelist-environment", "--user"),
                   code=_f("-c", "--command", "--session-command"), positionals=1),
    "runuser": Launcher("sgGwu", _f("--shell", "--group", "--supp-group", "--whitelist-environment", "--user"),
                        code=_f("-c", "--command", "--session-command")),
    "sg": Launcher(code=_f("-c"), positionals=1),
    "uv": Launcher("p", _f("--python", "--with", "--with-requirements", "--project", "--directory", "--env-file",
                           "--package", "--extra", "--group", "--index", "--with-editable"),
                   subcommand=_f("run")),
    "poetry": Launcher(subcommand=_f("run")),
    "pipenv": Launcher(subcommand=_f("run")),
    "pdm": Launcher(subcommand=_f("run")),
    "bundle": Launcher(subcommand=_f("exec")),
    "nix-shell": Launcher("pIA", _f("--packages", "--attr", "--arg", "--argstr"), code=_f("--run", "--command")),
    "parallel": Launcher("jSIdEaNk", _f("--jobs", "--sshlogin", "--delimiter", "--arg-file", "--colsep"),
                         joins=True),
}

_SUDO_LONG = ("--askpass", "--background", "--bell", "--preserve-env", "--edit", "--set-home", "--help", "--login",
              "--reset-timestamp", "--non-interactive", "--preserve-groups", "--stdin", "--shell", "--version",
              "--user", "--group", "--host", "--prompt", "--chdir", "--auth-type", "--login-class", "--role",
              "--type", "--chroot", "--command-timeout", "--other-user", "--close-from", "--list", "--validate",
              "--remove-timestamp")


def sudo_long(word: str) -> str:
    """sudo accepts any unambiguous prefix of a long option (`--st` is `--stdin`)."""
    name, eq, value = word.partition("=")
    if not name.startswith("--") or name in _SUDO_LONG:
        return word
    hits = [o for o in _SUDO_LONG if o.startswith(name)]
    return hits[0] + eq + value if len(hits) == 1 else word


@dataclass(slots=True)
class Peeled:
    """Where the carried program starts (`start`), or None when nothing runs; code handed to a shell."""

    start: int | None
    code: str | None = None
    shell_mode: bool = False
    rest: int = 0              # env -S: where the arguments after the split string start


def peel(name: str, row: Launcher, values: list[str]) -> Peeled:
    """Walk `values` (the launcher word first) with `row`'s grammar."""
    i, n = 1, len(values)
    if row.subcommand:
        if n < 2 or values[1] not in row.subcommand:
            return Peeled(None)
        i = 2
    shell_mode = False
    while i < n:
        v = sudo_long(values[i]) if name == "sudo" else values[i]
        if v == "--":
            i += 1
            break
        if row.assigns and _ASSIGN_RE.match(v):
            i += 1
            continue
        if not v.startswith("-") or v == "-" or (name == "nice" and re.fullmatch(r"-\d+", v)):
            if name == "nice" and v.startswith("-"):
                i += 1
                continue
            break
        step = _option(name, row, v, values, i)
        if isinstance(step, Peeled):
            return step
        shell_mode = shell_mode or (name in ("sudo", "doas") and _shell_flag(row, v))
        i = step
    return _positionals(name, row, values, i, shell_mode)


def _option(name: str, row: Launcher, v: str, values: list[str], i: int) -> int | Peeled:
    nxt = values[i + 1] if i + 1 < len(values) else None
    if v.startswith("--"):
        opt, eq, val = v.partition("=")
        if opt in row.queries:
            return Peeled(None)
        if opt in row.code:
            return Peeled(None, val if eq else nxt, rest=i + (1 if eq else 2))
        return i + (2 if opt in row.long_values and not eq else 1)
    if v in row.queries:
        return Peeled(None)
    for k, ch in enumerate(v[1:], start=2):
        opt = "-" + ch
        if opt in row.queries:
            return Peeled(None)
        if opt in row.code:
            return Peeled(None, v[k:] or nxt, rest=i + (1 if v[k:] else 2))
        if ch in row.values:
            return i + (1 if v[k:] else 2)
        if ch in row.attached:
            return i + 1
    return i + 1


def _shell_flag(row: Launcher, v: str) -> bool:
    if v.startswith("--"):
        return v in ("--shell", "--login")
    for ch in v[1:]:
        if ch in "si":
            return True
        if ch in row.values:
            return False
    return False


_ENV_ESCAPES = {"f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "#": "#", "$": "$", '"': '"', "'": "'",
                "\\": "\\", "_": " "}


def env_split(text: str) -> list[tuple[str, bool]] | None:
    """GNU `env -S` splitting: quotes, `\\_` as a blank, `\\c` ends it, `#` starts a comment, `${NAME}`
    expands (a word holding one is dynamic). None when env would reject the string."""
    words: list[tuple[str, bool]] = []
    word: list[str] = []
    quote, started, dynamic, i = "", False, False, 0
    while i < len(text):
        c = text[i]
        i += 1
        if c == "\\" and i < len(text) and not (quote == "'" and text[i] not in "'\\"):
            e, i = text[i], i + 1
            if e == "c" and not quote:
                break
            if e == "_" and not quote:
                if started:
                    words.append(("".join(word), dynamic))
                word, started, dynamic = [], False, False
                continue
            if e not in _ENV_ESCAPES:
                return None
            word.append(_ENV_ESCAPES[e])
        elif c in "'\"" and quote in ("", c):
            quote = "" if quote else c
        elif not quote and c in " \t\n\r\v\f":
            if started:
                words.append(("".join(word), dynamic))
            word, started, dynamic = [], False, False
            continue
        elif not quote and c == "#" and not started:
            break
        elif c == "$" and quote != "'" and text.startswith("{", i) and "}" in text[i:]:
            j = text.index("}", i)
            word.append(text[i - 1:j + 1])
            dynamic, i = True, j + 1
        else:
            word.append(c)
        started = True
    if quote:
        return None
    if started:
        words.append(("".join(word), dynamic))
    return words


def _positionals(name: str, row: Launcher, values: list[str], i: int, shell_mode: bool) -> Peeled:
    n = len(values)
    if name == "timeout":
        if i < n and _DURATION_RE.fullmatch(values[i]):
            i += 1
    elif name == "flock":
        if i < n and values[i].isdigit():
            return Peeled(None)
        i += 1
        if i < n and values[i] in ("-c", "--command"):
            return Peeled(None, values[i + 1] if i + 1 < n else None)
    elif name == "su":
        return Peeled(None)
    else:
        i += row.positionals
    if i >= n:
        return Peeled(None)
    if row.joins or shell_mode:
        return Peeled(None, " ".join(values[i:]), shell_mode=True)
    return Peeled(i)


def su_code(values: list[str]) -> str | None:
    """The `-c` string of su / runuser, wherever getopt finds it (it may follow the user name)."""
    i = 1
    while i < len(values):
        v = values[i]
        i += 1
        if v == "--":
            return None
        opt, eq, val = v.partition("=")
        if opt in ("--command", "--session-command"):
            return val if eq else (values[i] if i < len(values) else None)
        if opt in ("--shell", "--group", "--supp-group", "--whitelist-environment", "--user"):
            i += 0 if eq else 1
            continue
        if re.fullmatch(r"-[a-zA-Z].*", v):
            for k, ch in enumerate(v[1:], start=2):
                if ch == "c":
                    return v[k:] or (values[i] if i < len(values) else None)
                if ch in "sgGwu":
                    i += 0 if v[k:] else 1
                    break
    return None


def bash_payload(values: list[str]) -> tuple[bool, int | None]:
    """Whether a shell argv has `-c`, and the index of the code word it runs (or of its script operand)."""
    i, found = 1, False
    while i < len(values):
        v = values[i]
        if v == "--":
            i += 1
            break
        if not v.startswith(("-", "+")) or v in ("-", "+"):
            break
        if v in ("-O", "+O", "-o", "+o", "--init-file", "--rcfile"):
            i += 2
            continue
        if v.startswith("--"):
            found = found or v == "--command"
            i += 1
            continue
        found = found or "c" in v[1:]
        i += 1 + int("o" in v[1:] or "O" in v[1:])
    return found, (i if i < len(values) else None)


def powershell_payload(values: list[str]) -> tuple[str | None, bool]:
    """(the script a PowerShell argv runs as code, whether it is base64 `-EncodedCommand`)."""
    skip = False
    for i, v in enumerate(values[1:], start=1):
        if skip:
            skip = False
            continue
        low = v.lower()
        if low in ("-command", "-c", "/c", "-com", "-comm", "-comma", "-comman"):
            return " ".join(values[i + 1:]) or None, False
        if low in ("-encodedcommand", "-enc", "-e", "-ec", "-en", "-encoded"):
            return (values[i + 1] if i + 1 < len(values) else None), True
        if low in ("-file", "-f"):
            return None, False
        if not low.startswith("-"):
            return " ".join(values[i:]), False
        skip = low in ("-executionpolicy", "-ep", "-ex", "-windowstyle", "-w", "-version", "-v",
                       "-workingdirectory", "-wd", "-configurationname", "-settingsfile", "-outputformat",
                       "-of", "-inputformat", "-inp", "-if", "-custompipename")
    return None, False


def cmd_payload(values: list[str]) -> str | None:
    """The command line `cmd /c ...` or `cmd /k ...` runs."""
    for i, v in enumerate(values[1:], start=1):
        low = v.lower()
        if low in ("/c", "/k", "/r") or (low[:2] in ("/c", "/k") and len(low) > 2 and low[2] in "\"'"):
            rest = values[i + 1:] if len(low) == 2 else [v[2:], *values[i + 1:]]
            return " ".join(rest) or None
        if not low.startswith("/"):
            return None
    return None


READ_TOOLS = {"sort": {"--compress-program"}, "rg": {"--pre", "--hostname-bin"}, "ag": {"--pager"},
               "man": {"--pager", "--html", "-P", "-H"}}
_READ_LONG_WITH_ARG = {
    "rg": {"--after-context", "--before-context", "--color", "--colors", "--context", "--context-separator",
           "--dfa-size-limit", "--encoding", "--engine", "--field-context-separator", "--field-match-separator",
           "--file", "--generate", "--glob", "--hostname-bin", "--hyperlink-format", "--iglob", "--ignore-file",
           "--max-columns", "--max-count", "--max-depth", "--max-filesize", "--path-separator", "--pre",
           "--pre-glob", "--regex-size-limit", "--regexp", "--replace", "--sort", "--sortr", "--threads", "--type",
           "--type-add", "--type-clear", "--type-not"},
    "sort": {"--batch-size", "--buffer-size", "--compress-program", "--field-separator", "--files0-from", "--key",
             "--output", "--parallel", "--random-source", "--sort", "--temporary-directory"},
    "man": {"--config-file", "--encoding", "--extension", "--locale", "--manpath", "--pager", "--preprocessor",
            "--prompt", "--recode", "--sections", "--systems"},
    "ag": {"--ackmate-dir-filter", "--color-line-number", "--color-match", "--color-path", "--depth",
           "--filename-pattern", "--file-search-regex", "--ignore", "--ignore-dir", "--max-count", "--pager",
           "--path-to-ignore", "--width", "--workers"}}
_READ_SHORT_WITH_ARG = {"rg": "efEmjgdtTABCMr", "sort": "koStT", "man": "CRLmMSserEPp", "ag": "gGmpW"}

def read_tool_payload(tool: str, args: Sequence[str]) -> tuple[str, str] | None:
    """The option of rg/sort/ag/man that names a program to run, and that program."""
    flags = READ_TOOLS[tool]
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            return None
        opt, eq, payload = tok.partition("=")
        matched = opt if opt in flags else None
        if tool == "man" and tok.startswith(("-P", "-H")) and len(tok) > 2:
            matched, payload, eq = tok[:2], tok[2:], "="
        if matched:
            value = payload if eq else (args[i + 1] if i + 1 < len(args) else "")
            if value:
                return matched, value
            i += 1
        elif opt in _READ_LONG_WITH_ARG[tool] and not eq:
            i += 2
        elif tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
            owner = next((k for k, c in enumerate(tok[1:], start=1) if c in _READ_SHORT_WITH_ARG[tool]), None)
            i += 2 if owner == len(tok) - 1 else 1
        else:
            i += 1
    return None


def ssh_remote(argv_raw: list[str]) -> str | None:
    """The command line an `ssh [options] host command...` runs on the remote host, as written."""
    i = 1
    while i < len(argv_raw) and argv_raw[i].startswith("-"):
        opt = argv_raw[i]
        i += 2 if len(opt) == 2 and opt[1] in "BbcDEeFIiJLlmOoPpQRSWw" else 1
    return " ".join(argv_raw[i + 1:]) or None


def tmux_code(values: list[str]) -> str | None:
    """The shell command a tmux new-session / new-window / split-window / respawn / send-keys runs."""
    subs = {"new-session", "new", "new-window", "neww", "split-window", "splitw", "respawn-pane", "respawnp",
            "respawn-window", "respawnw", "run-shell", "run", "send-keys", "send"}
    i = 1
    while i < len(values) and values[i].startswith("-"):
        i += 2 if values[i] in ("-L", "-S", "-f", "-c", "-T") else 1
    if i >= len(values) or values[i] not in subs:
        return None
    sub, i = values[i], i + 1
    takes = "cetnsFlxyBtNp" if sub not in ("send-keys", "send") else "tN"
    while i < len(values) and values[i].startswith("-") and values[i] != "-":
        flag = values[i]
        i += 2 if len(flag) == 2 and flag[1] in takes else 1
    rest = [v for v in values[i:] if v not in ("Enter", "C-m", "KPEnter")]
    return " ".join(rest) or None
