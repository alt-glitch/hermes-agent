"""One scan: normalize, parse, run the rule table, and order the findings as `main` reports them."""

import json
import ntpath
import posixpath
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from importlib import resources

from hermes.tools.approval.detect.lexer import Limits
from hermes.tools.approval.detect.matchers import Hit, operands
from hermes.tools.approval.detect.patterns import lazy
from hermes.tools.approval.detect.rules import exec as exe
from hermes.tools.approval.detect.rules import floor as floor
from hermes.tools.approval.detect.rules.launch import env_split
from hermes.tools.approval.detect.table import DANGEROUS, HARDLINE, Row
from hermes.tools.approval.detect.view import Exec, View, build

PARSER_LIMIT = "command parser limit exceeded"
SCAN_INCOMPLETE = "command too complex to scan fully; review before running"
_MAX_CHARS, _MAX_SEPARATOR_FREE, _MAX_SEGMENTS = 128_000, 4_096, 25_000
# Terminal escapes (7- and 8-bit), each alternative bounded by its own stop byte so the strip stays linear.
_ANSI_RE = lazy(r"\x1b(?:\[[\x30-\x3f]*[\x20-\x2f]*[\x40-\x7e]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[PX^_][^\x1b]*\x1b\\"
                r"|[\x20-\x2f]+[\x30-\x7e]|[\x30-\x7e])|\x9b[\x30-\x3f]*[\x20-\x2f]*[\x40-\x7e]"
                r"|\x9d[^\x07\x9c\x9d]*(?:\x07|\x9c)|[\x80-\x9f]")
_WINDOWS_RE = lazy("[A-Za-z]:\\\\|\\\\\\\\|[\u2028\u2029\x85]")
_RELAXED = str.maketrans("'\"", "  ")
_LITERAL = str.maketrans("'\"#", "\n\n\n")
_WINDOWS_LINES = str.maketrans({"\u2028": "\n", "\u2029": "\n", "\x85": "\n"})
_EXPANSION_RE = lazy(r"\$\{[A-Za-z_]\w*\}")
_ENV_EXPANSION_RE = lazy(r"(?:''|\"\")?\$\{[A-Za-z_]\w*\}(?:''|\"\")?")
_ASSIGN_RE = lazy(r"[A-Za-z_]\w*=")
_SUDO = ("sudo", "sudoedit")
_DELETERS = ("rm", "rmdir", "rd", "del", "erase", "remove-item", "ri")


@dataclass(frozen=True, slots=True)
class Finding:
    """One rule a command matched. `key` is `main`'s pattern description: the allowlist key."""

    key: str
    hardline: bool
    content: bool
    command: str


@dataclass(frozen=True, slots=True)
class Scan:
    """Every finding, hardline first and then prompt findings in the order `main` reports them."""

    findings: tuple[Finding, ...]
    complete: bool

    @property
    def hardline(self) -> Finding | None:
        return next((f for f in self.findings if f.hardline), None)

    @property
    def primary(self) -> Finding | None:
        return next((f for f in self.findings if not f.hardline), None)

    @property
    def content(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.content)


@dataclass(frozen=True, slots=True)
class Context:
    """Where the command runs: the paths `main` folds (`~`, `~/.hermes`) and resolves against."""

    home: str = ""
    hermes_home: str = ""
    cwd: str = ""
    tempdir: str = "/tmp"


def scan(command: str, *, protected: tuple[str | tuple[str, str], ...] = (), context: Context | None = None) -> Scan:
    context = context or Context()
    snippet = command[:200]
    if _over_limits(command):
        return Scan((Finding(PARSER_LIMIT, True, False, snippet), Finding(PARSER_LIMIT, False, False, snippet)), False)
    views = [_view(command, context)]
    if _WINDOWS_RE.search(command):
        views.append(_view(command, context, windows=True))
    if views[0].unterminated:  # bash refuses the rest of the line; read it as `main` does, quotes as blanks
        views.append(_view(command.translate(_RELAXED).replace("${", "$"), context))
    if any(v.limits.over for v in views):
        return Scan((Finding(PARSER_LIMIT, True, False, snippet), Finding(PARSER_LIMIT, False, False, snippet)), False)
    view = views[0]
    hard = [f for v in views for f in _hardline(v, protected, context)]
    soft = [f for v in views for f in _dangerous(v, context)]
    if not hard and not soft:
        soft = _as_text(view, protected, context)
    incomplete = _prompt_expansion(command)
    if incomplete and not soft:
        soft.append(Finding(SCAN_INCOMPLETE, False, False, snippet))
    return Scan(tuple(_dedupe(hard) + _dedupe(soft)), not (incomplete or view.limits.capped or view.nesting_over))


def _as_text(parsed: View, protected: tuple[str | tuple[str, str], ...], context: Context) -> list[Finding]:
    """Text bash would not run (quoted prose, comments, a heredoc `cat` copies) read as code, as
    `main` reads it, each quote, `#` and `\\n` a line break: a hit asks the user, never refuses
    outright. Nothing `main` flags goes unasked."""
    text = parsed.raw.translate(_LITERAL).replace("\\n", "\n")
    if text == parsed.raw and not parsed.has_quoted_data():
        return []  # Same parser inputs and no quoted data to reclassify. The rules already ran.
    view = _view(text, context, literal=True)
    if view.limits.over:
        return []
    found = [*_hardline(view, protected, context), *_dangerous(view, context)]
    return _dedupe([Finding(f.key, False, f.content, f.command) for f in found])


def commands(command: str, *, context: Context | None = None) -> tuple[str, ...]:
    """Each simple command the line runs, launchers peeled one at a time, words joined by single spaces.

    A command word only the running shell can resolve (`${X} sudo -n id`) may expand to nothing, so
    the words after a run of such leading words are listed as a command too."""
    view = _view(command, context)
    out: dict[str, None] = {}
    for ex in view.execs:
        if ex.inert:
            continue
        words = ex.argv
        while words:
            out.setdefault(" ".join(w.value for w in words))
            if not words[0].dynamic:
                break
            words = words[1:]
    return tuple(out)


def sudo_reads_stdin(command: str, *, context: Context | None = None) -> bool:
    """Whether some `sudo` the command runs reads its password from stdin (`-S` / `--stdin`)."""
    if _over_limits(command):
        return True
    view = _view(command, context)
    return view.limits.over or any(_sudo_stdin(ex.args) for ex in view.named("sudo", "sudoedit")) or any(
        _hidden_sudo(ex) for ex in view.unknown()) or any(_env_sudo(text) for text in view.env_strings)


def _hidden_sudo(ex: Exec) -> bool:
    """`$X sudo -n id`: an unquoted expansion may split into sudo's flags, so fail closed."""
    words = ex.argv
    while words and words[0].dynamic and not words[0].quoted:
        rest = _EXPANSION_RE.sub("", words[0].raw).rsplit("/", 1)[-1]
        if rest:
            return rest in _SUDO
        words = words[1:]
    return len(words) < len(ex.argv) and bool(words) and words[0].value.rsplit("/", 1)[-1] in _SUDO


def _env_sudo(text: str) -> bool:
    """`env -S 'sudo -n id ${X}'`: env expands `${X}` itself; with sudo as the program, fail closed."""
    if "$" not in text:
        return False
    # An empty quote glued to an expansion adds nothing to the word env builds from it.
    bare = _ENV_EXPANSION_RE.sub("", text)
    words = [w for w, _ in env_split(bare) or () if not _ASSIGN_RE.match(w)]
    return bool(words) and words[0].rsplit("/", 1)[-1] in _SUDO


@cache
def _aliases() -> dict[str, list[str]]:
    data = resources.files("hermes.tools.approval.detect").joinpath("aliases.json").read_text(encoding="utf-8")
    loaded: dict[str, list[str]] = json.loads(data)
    return loaded


def canonical_key(saved: str) -> str | None:
    """The pattern key an allowlist entry saved under an older spelling stands for."""
    keys = _aliases().get(saved)
    return keys[0] if keys else None


def canonical_keys(saved: str) -> tuple[str, ...]:
    """Every pattern key a saved allowlist entry may stand for (a few legacy spellings name two)."""
    return tuple(_aliases().get(saved, ()))


def _over_limits(command: str) -> bool:
    if len(command) > _MAX_CHARS:
        return True
    if len(command) > _MAX_SEPARATOR_FREE and not any(c in command for c in ";&|\n"):
        return True
    return sum(command.count(c) for c in ";&|\n") >= _MAX_SEGMENTS


def _view(command: str, context: Context | None, windows: bool = False, literal: bool = False) -> View:
    """The command as bash reads it, or (`windows`) as cmd and PowerShell read it: a backslash
    separates path parts and U+2028, U+2029 and NEL end lines."""
    if windows:
        command = command.translate(_WINDOWS_LINES)
    text = unicodedata.normalize("NFKC", _ANSI_RE.sub("", command).replace("\x00", ""))
    text = _fold_homes(text.replace("\\\r\n", "\\\n"), context or Context())  # `main` joins `\<CR><LF>` too
    if windows:
        text = text.replace("\\", "/")
    view = build(text, Limits(budget=8 * len(text) + 4096), literal=literal)
    view.raw = command
    return view


def _fold_homes(text: str, context: Context) -> str:
    for path, short in ((context.hermes_home, "~/.hermes"), (context.home, "~")):
        path = path.rstrip("/\\")
        if len(path) < 2 or path not in text:
            continue
        out: list[str] = []
        start = 0
        k = text.find(path)
        while k >= 0:
            end = k + len(path)
            if end == len(text) or text[end] in "/\\\"' \t\n;&|)`":
                out.extend((text[start:k], short))
                start = end
            k = text.find(path, end)
        text = "".join(out) + text[start:]
    return text


def _prompt_expansion(command: str) -> bool:
    joined = command.replace("\\\n", "")
    return "@P}" in joined or "PS4" in joined.translate(str.maketrans("", "", "'\"\\"))


def _rank(view: View, rows: tuple[Row, ...]) -> list[tuple[Hit, int, Row]]:
    hits = [(hit, n, row) for n, row in enumerate(rows) if (hit := row.check(view)) is not None]
    return sorted(hits, key=lambda h: (h[0][0], h[1]))


def _hardline(view: View, protected: tuple[str | tuple[str, str], ...], context: Context) -> list[Finding]:
    out: list[Finding] = []
    if view.nesting_over:
        out.append(Finding(PARSER_LIMIT, True, False, view.text[:200]))
    if (hit := floor.grep_malformed(view)) is not None:
        out.append(Finding(exe.MALFORMED, True, False, hit[1]))
    out.extend(Finding(row.key, True, False, hit[1]) for hit, _, row in _rank(view, HARDLINE))
    if not out and protected and (label := _deletes_protected(view, protected, context)) is not None:
        out.append(Finding(f"recursive/any delete of {label}", True, False, view.text[:200]))
    return out


def _dangerous(view: View, context: Context) -> list[Finding]:
    if _verify_cleanup(view, context):
        return []
    out = [Finding(k, False, False, view.text[:200]) for k in exe.osascript(view)]
    for hit, _, row in _rank(view, DANGEROUS):
        out.append(Finding(row.key, False, row.content, hit[1]))
    if view.nesting_over:
        out.append(Finding(PARSER_LIMIT, False, False, view.text[:200]))
    out.extend(Finding(k, False, False, view.text[:200]) for k in exe.exec_findings(view))
    if exe.gateway_splice(view):
        out.append(Finding(exe.GATEWAY_SPLICE, False, False, view.text[:200]))
    if exe.selectors(view):
        out.append(Finding(exe.INVISIBLE, False, True, view.text[:200]))
    return out


def _dedupe(findings: list[Finding]) -> list[Finding]:
    seen: set[str] = set()
    out: list[Finding] = []
    for f in findings:
        if f.key not in seen:
            seen.add(f.key)
            out.append(f)
    return out


def _verify_cleanup(view: View, context: Context) -> bool:
    """`rm -f <tempdir>/hermes-verify-*`: Hermes removing its own scratch script is not a finding."""
    if len(view.execs) != 1 or view.execs[0].names != frozenset({"rm"}) or len(view.text.split()) != 3:
        return False
    args = view.execs[0].args
    tmp = context.tempdir.rstrip("/")
    return (len(args) == 2 and args[0] == "-f" and posixpath.dirname(args[1]) == tmp
            and re.fullmatch(r"hermes-(?:verify|ad-hoc)-[A-Za-z0-9_.-]+", posixpath.basename(args[1])) is not None)


def _sudo_stdin(args: Sequence[str]) -> bool:
    from hermes.tools.approval.detect.rules.launch import LAUNCHERS, sudo_long

    row = LAUNCHERS["sudo"]
    i = 0
    while i < len(args):
        tok = sudo_long(args[i])
        if tok in ("--", "-") or not tok.startswith("-"):
            if re.match(r"[A-Za-z_][A-Za-z0-9_]*=", tok):
                i += 1
                continue
            return False
        if tok.startswith("--"):
            if tok.split("=", 1)[0] == "--stdin":
                return True
            i += 1 if "=" in tok or tok.split("=", 1)[0] not in row.long_values else 2
            continue
        for k, ch in enumerate(tok[1:], start=2):
            if ch == "S":
                return True
            if ch in row.values:
                i += 0 if tok[k:] else 1
                break
        i += 1
    return False


def _deletes_protected(view: View, protected: tuple[str | tuple[str, str], ...], context: Context) -> str | None:
    pairs = [(p, "the Python interpreter this Hermes runtime is running from") if isinstance(p, str) else p
             for p in protected]
    cwd = context.cwd or "/"
    for ex in view.execs:
        if ex.is_(*_DELETERS):
            targets = [w.value for w in operands(ex)]
        elif ex.is_("find") and any(v in ("-delete", "-exec") for v in ex.args):
            targets = [v for v in ex.args[: next((k for k, v in enumerate(ex.args) if v.startswith("-")),
                                                 len(ex.args))]]
        else:
            if ex.is_("cd") and ex.args and not ex.argv[1].dynamic:
                cwd = _resolve(ex.args[0], cwd, context)
            continue
        for t in targets:
            path = _resolve(t, cwd, context)
            for root, label in pairs:
                if _overlaps(path, _norm(root)):
                    return label
    return None


def _resolve(value: str, cwd: str, context: Context) -> str:
    home = context.home or "~"
    if value == "~" or value.startswith("~/"):
        value = home + value[1:]
    m = re.match(r"/(?:mnt/)?([a-zA-Z])/(.*)", value)
    if m and ntpath.isabs(f"{m.group(1)}:/"):
        value = f"{m.group(1)}:/{m.group(2)}"
    if not (value.startswith("/") or re.match(r"[a-zA-Z]:[\\/]", value)):
        value = posixpath.join(cwd, value)
    return _norm(value)


def _norm(path: str) -> str:
    path = path.replace("\\", "/")
    return posixpath.normpath(path).rstrip("/") or "/"


def _overlaps(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/") or a == "/"
