"""Findings about how code runs rather than what it does: interpreter `-c`/`-e` flags and
heredocs, shell `-c`, program-running options of read tools, AppleScript, gateway restarts spelled
around a quote, and invisible characters."""

from __future__ import annotations

import re
from collections.abc import Sequence

from hermes.tools.approval.detect._launch import READ_TOOLS, read_tool_payload
from hermes.tools.approval.detect._match import Hit, has, in_streams, later, starts
from hermes.tools.approval.detect._rx import lazy
from hermes.tools.approval.detect._view import SHELLS, Exec, Stream, View

OSA_RISKY = ("AppleScript can close or quit apps without saving, delete or move files, "
             "send keystrokes, or run shell commands (osascript)")
OSA_OPAQUE = "osascript program comes from a script file, pipe, carrier or expansion and cannot be reviewed"
SCRIPT_FLAG = "script execution via -e/-c flag"
SCRIPT_HEREDOC = "script execution via heredoc"
SHELL_FLAG = "shell command via -c/-lc flag"
MALFORMED = "command parser limit or malformed executable payload"
GATEWAY_SPLICE = "stop/restart hermes gateway via shell-spliced verb (kills running agents)"
INVISIBLE = "invisible or bidirectional Unicode control character (possible obfuscation)"

_FAMILIES = (("python", r"py(?:\.exe)?|python[23]?(?:\.\d+)*(?:\.exe)?"), ("node", r"node(?:js)?(?:\.exe)?"),
             ("perl", r"perl[0-9]*(?:\.\d+)*(?:\.exe)?"), ("ruby", r"ruby[0-9.]*(?:\.exe)?"), ("php", r"php(?:\.exe)?"),
             ("powershell", r"powershell(?:\.exe)?|pwsh(?:\.exe)?"), ("bun", r"bun(?:\.exe)?"),
             ("deno", r"deno(?:\.exe)?"))
_FAMILY_RES = tuple((f, lazy(p)) for f, p in _FAMILIES)
_EXEC_FLAGS = {"python": {"-c"}, "node": {"-e", "--eval", "-p", "--print"}, "perl": {"-e", "--eval"},
               "ruby": {"-e"}, "php": {"-r"}, "powershell": {"-command", "-c", "-file", "-f"},
               "bun": {"-e", "--eval"}, "deno": {"eval", "-e", "--eval"}}
_WITH_ARG = {"python": {"-W", "-X", "--check-hash-based-pycs"},
             "node": {"-C", "--conditions", "--cpu-prof-dir", "--diagnostic-dir", "--icu-data-dir", "--import",
                      "--loader", "--openssl-config", "--require", "--title"},
             "perl": {"-0", "-F", "-I", "-M", "-m", "-x"}, "ruby": {"-C", "-E", "-F", "-I", "-K", "-r"},
             "php": {"-c", "-d", "-z"},
             "powershell": {"-configurationname", "-custompipename", "-executionpolicy", "-inputformat",
                            "-outputformat", "-settingsfile", "-version", "-windowstyle", "-workingdirectory"},
             "bun": {"--config", "--cwd", "--env-file", "--preload", "--require"}, "deno": {"-L", "--log-level"}}
_SHELL_FLAG_NAMES = ("bash", "sh", "zsh", "ksh", "dash")
_BASH_LETTERS = frozenset("ilrsDcabefhkmnptuvxBCEHPTOo")
_EMOJI = r"\U0001f000-\U0001faff\u2600-\u27bf"
_INVISIBLE_RE = lazy(r"[\u200b\u200c\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u180e"
                     r"\U000e0000-\U000e007f]"
                     rf"|(?<![{_EMOJI}\ufe0f])\u200d|\u200d(?![{_EMOJI}])")
# Emoji that take a presentation selector; a selector after anything else hides text.
_EMOJI_BASES = (r"\u00a9\u00ae\u203c\u2049\u2122\u2139\u2194-\u2199\u21a9\u21aa\u231a\u231b\u2328\u23cf"
                r"\u23e9-\u23f3\u23f8-\u23fa\u24c2\u25aa\u25ab\u25b6\u25c0\u25fb-\u25fe\u2934\u2935"
                r"\u2b05-\u2b07\u2b1b\u2b1c\u2b50\u2b55\u3030\u303d\u3297\u3299" + _EMOJI)
_SELECTOR_RE = lazy(rf"(?<![{_EMOJI_BASES}])(?!(?<=[0-9#*])\ufe0f\u20e3)[\ufe00-\ufe0f\U000e0100-\U000e01ef]")
_OSA_RISKY_RE = lazy(
    r"\b(?:close|quit|delete|erase|trash|move|write|save|revert|empty|keystroke|click|restart|eject|kill)\b"
    r"|\bset\s+(?:the\s+)?(?:(?:every|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth"
    r"|last|front|back|middle|some|-?\d+(?:st|nd|rd|th))\s+)?"
    r"(?:contents|text|value|data|paragraphs?|words?|characters?|attribute\s+runs?)\b"
    r"|\bshut\s*down\b|\blog\s*out\b|\bkey\s*code\b|\bperform\s+action\b|\bdon.?t\s+save\b"
    r"|\bdo\s+(?:shell\s+)?script\b|\b(?:run|load|store)\s+script\b|\bdo\s+javascript\b|\bexecute\b"
    r"|\bopen\s+for\s+access\b|\bset\s+eof\b|\breplacing\b|\bsaving\s+no\b|\bwithout\s+saving\b|\u00ab", re.IGNORECASE)
_OSA_CARRIERS = frozenset({"xargs", "parallel", "ssh", "doas", "su", "watch", "script", "launchctl", "caffeinate",
                           "arch", "sandbox-exec", "unbuffer", "find", *SHELLS, "eval", "source", "."})
_GATEWAY_LABEL = lazy(r"hermes[.\-]?gateway")
_PYTHON_IMAGE = lazy(r"pythonw?(?:\d+(?:\.\d+)*)?(?:\.exe)?")
_LAUNCHCTL_VERBS = ("kickstart", "unload", "load", "stop", "restart", "submit", "bootstrap", "bootout", "remove",
                    "disable")
_LAYOUT_RE = lazy(r'"(?:\\.|[^"\\])*"?|\|[^|]*\|?|\(\*|--[^\n]*|#[^\n]*|\u00ac', re.DOTALL)
_BLOCK_RE = lazy(r"\(\*|\*\)")
_OSA_WORD_RE = lazy(r"(?<![\w.-])osa(?:script|compile)(?![\w-]|\.(?!exe\b)\w)", re.IGNORECASE)


def family(ex: Exec) -> str | None:
    return next((f for f, rx in _FAMILY_RES for n in ex.names if rx.fullmatch(n)), None)


def _interp_flag(fam: str, args: Sequence[str]) -> bool:
    flags, with_arg = _EXEC_FLAGS[fam], _WITH_ARG[fam]
    ps = fam == "powershell"
    skip = False
    for tok in args:
        if skip:
            skip = False
            continue
        if tok == "--" or (not ps and not tok.startswith("-")):
            return fam == "deno" and tok.lower() == "eval"
        opt, eq, _ = tok.partition("=")
        cmp = opt.lower() if ps else opt
        if cmp in flags:
            return True
        attached = any(opt.startswith(s) and len(opt) > len(s) for s in with_arg if s[:1] == "-" and s[:2] != "--")
        if not ps and not opt.startswith("--") and len(opt) > 2 and not attached and any(
                f"-{c}" in flags for c in opt[1:]):
            return True
        skip = cmp in with_arg and not eq
    return False


def _bash_c(args: Sequence[str]) -> bool:
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--" or not tok.startswith(("-", "+")):
            return False
        if tok in ("-O", "+O", "-o", "+o", "--init-file", "--rcfile"):
            i += 2
            continue
        if tok.startswith("--"):
            i += 1
            continue
        letters = tok[1:]
        if set(letters) <= _BASH_LETTERS and "c" in letters:
            return True
        i += 1 + int(set(letters) <= _BASH_LETTERS and ("o" in letters or "O" in letters))
    return False


def exec_findings(view: View) -> list[str]:
    """The how-it-runs keys in the order `main` yields them: by command, top level first."""
    keys: list[str] = []
    for ex in sorted((e for e in view.execs if not e.inert), key=lambda e: e.depth):
        name = ex.name
        fam = family(ex)
        if ex.cmd.unterminated and (fam is not None or name in READ_TOOLS):
            keys.append(MALFORMED)
        elif fam is not None and _interp_flag(fam, ex.args):
            keys.append(SCRIPT_FLAG)
        elif fam is not None and any(r.op.startswith("<<") and r.op != "<<<" for r in ex.cmd.redirs):
            keys.append(SCRIPT_HEREDOC)
        else:
            if ex.is_(*_SHELL_FLAG_NAMES) and _bash_c(ex.args):
                keys.append(SHELL_FLAG)
            tool = next((t for t in READ_TOOLS if t in ex.names), None)
            if tool is not None and (found := read_tool_payload(tool, ex.args)):
                keys.append(f"arbitrary program execution via {tool} {found[0]}")
    return keys


def osascript(view: View) -> list[str]:
    found: set[str] = set()
    for ex in view.execs:
        if ex.inert:
            continue
        if ex.is_("osascript", "osacompile", "osascript.exe"):
            raw = ex.argv[0].raw
            if ex.depth > 0 or any(v in _OSA_CARRIERS for v in ex.via) or "$" in raw or "`" in raw:
                found.add(OSA_OPAQUE)
            else:
                found.update(_classify(ex))
        elif (ex.dynamic or _runs_arguments(ex)) and _OSA_WORD_RE.search(
                re.sub(r"[\"'\\]|\\\n", "", ex.cmd.text)):
            found.add(OSA_OPAQUE)  # a program chosen at run time, or one that runs its arguments
    return sorted(found)


def _runs_arguments(ex: Exec) -> bool:
    if ex.is_("find"):
        return any(v in ("-exec", "-execdir", "-ok", "-okdir") for v in ex.args)
    return ex.name in _OSA_CARRIERS or family(ex) is not None


def _classify(ex: Exec) -> set[str]:
    program: list[str] = []
    opaque = jxa = False
    args = ex.argv[1:]
    k = 0
    while k < len(args):
        v = args[k].value
        if args[k].dynamic and "$" in args[k].raw and "'" not in args[k].raw[:1]:
            opaque = True
        if v == "-e" and k + 1 < len(args):
            program.append(args[k + 1].value)
            opaque = opaque or (args[k + 1].dynamic and not args[k + 1].raw.startswith("'"))
            k += 2
            continue
        if v.startswith("-e") and len(v) > 2:
            program.append(v[2:])
        elif v in ("-l", "-s", "-o", "-r", "-t", "-c") or (v.startswith("-l") and len(v) > 2):
            nxt_value = args[k + 1].value if k + 1 < len(args) else ""
            lang = nxt_value if v == "-l" else v[2:] if v.startswith("-l") else ""
            jxa = jxa or bool(lang and lang.lower() != "applescript")
            k += 1 if len(v) > 2 else 2
            continue
        elif not v.startswith("-") and program:
            break
        elif v.startswith("-i") or v == "-" or not v.startswith("-"):
            opaque = True
            break
        k += 1
    for r in ex.cmd.redirs:
        if r.op == "<<<":
            program.append(r.target.value)
        elif r.heredoc is not None:
            program.append(r.heredoc.body)
            opaque = opaque or (not r.heredoc.quoted and bool(re.search(r"(?<!\\)(?:\\\\)*[$`]", r.heredoc.body)))
        elif r.op in ("<", "<>") or r.target.subs:
            opaque = True
    if ex.cmd.unterminated or (not program and not any(r.heredoc is not None or r.op == "<<<" for r in ex.cmd.redirs)):
        opaque = True
    text = "\n".join(program)
    out = {OSA_OPAQUE} if opaque else set()
    if jxa or _OSA_RISKY_RE.search(text) or _OSA_RISKY_RE.search(_strip_layout(text)):
        out.add(OSA_RISKY)
    return out


def _strip_layout(text: str) -> str:
    """AppleScript layout as blanks: `¬` continuations, nested `(* *)` and line comments; string
    literals and `|identifiers|` are kept whole so a `--` inside them hides nothing."""
    out: list[str] = []
    i = 0
    while (m := _LAYOUT_RE.search(text, i)) is not None:
        out.append(text[i:m.start()])
        tok, i = m.group(), m.end()
        if tok[0] in "\"|":
            out.append(tok)
            continue
        out.append(" ")
        depth = int(tok == "(*")
        while depth and (inner := _BLOCK_RE.search(text, i)) is not None:
            depth += 1 if inner.group() == "(*" else -1
            i = inner.end()
        if depth:
            break
    else:
        out.append(text[i:])
    return "".join(out)


def gateway_splice(view: View) -> bool:
    hermes = in_streams(view, "hermes", _hermes_lifecycle) is not None
    return hermes or _launch_or_kill(view)


def _hermes_lifecycle(st: Stream, i: int) -> bool:
    t = st.toks[i]
    if not re.fullmatch(r"(?:.*[^\w./-])?hermes(?:\.(?:exe|cmd|bat|com|ps1))?", t) or "/" in t:
        return False
    j = i + 1
    return j + 1 < len(st.toks) and st.toks[j] == "gateway" and any(
        starts(st.toks[j + 1], v) for v in ("restart", "stop", "uninstall"))


def _launch_or_kill(view: View) -> bool:
    """launchctl/systemctl on a hermes gateway label, or a kill naming hermes and gateway (or python)."""
    def label(st: Stream, j: int) -> bool:
        return _GATEWAY_LABEL.search(st.toks[j]) is not None

    def verb(st: Stream, j: int) -> bool:
        return any(starts(st.toks[j], v) for v in ("restart", "stop", "start"))

    def hermes(st: Stream, j: int) -> bool:
        return has(st.toks[j], "hermes")

    def gateway(st: Stream, j: int) -> bool:
        return has(st.toks[j], "gateway")

    def python(st: Stream, j: int) -> bool:
        t = st.toks[j].lower()
        return not t.startswith(("-", "/")) and _PYTHON_IMAGE.fullmatch(t.strip("\"'")) is not None

    for st in view.streams:
        for i, t in enumerate(st.toks):
            low = t.lower()
            if low.endswith("launchctl") and _next_starts(st, i, _LAUNCHCTL_VERBS) and later(st, i, label, "line"):
                return True
            if low.endswith("systemctl") and later(st, i, label, "line") and later(st, i, verb, "line"):
                return True
            if any(has(low, k) for k in ("kill", "pkill", "taskkill", "stop-process")) and (
                    (later(st, i, hermes, "line") and later(st, i, gateway, "line"))
                    or (low.endswith(("pkill", "killall", "taskkill")) and later(st, i, python, "line"))):
                return True
    return False


def _next_starts(st: Stream, i: int, verbs: tuple[str, ...]) -> bool:
    return i + 1 < len(st.toks) and any(starts(st.toks[i + 1], v) for v in verbs)


def invisible(view: View) -> Hit | None:
    m = _INVISIBLE_RE.search(view.raw)
    return (0, view.raw) if m else None


def selectors(view: View) -> bool:
    return _SELECTOR_RE.search(view.raw) is not None
