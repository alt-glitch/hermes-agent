"""What a command line runs: every program after launchers are peeled and carried code is re-read.

`build` parses the command, then walks every simple command: a launcher (`sudo`, `timeout 5`,
`env -S`, `xargs`, `find -exec` ...) yields its own `Exec` and the program it carries; a shell
carrier (`sh -c`, `eval`, `source <(..)`, a shell reading a heredoc, a here-string or a pipe
from a literal `echo`) has its code parsed as a nested script. Each script also yields a token
`Stream` for the rules that, like `main`, read words wherever they appear.
"""

import base64
import binascii
from dataclasses import dataclass, field

from hermes.tools.approval.detect.lexer import Cmd, Limits, Script, Word, parse, static_print
from hermes.tools.approval.detect.patterns import lazy
from hermes.tools.approval.detect.rules.launch import (
    LAUNCHERS,
    READ_TOOLS,
    bash_payload,
    cmd_payload,
    env_split,
    peel,
    powershell_payload,
    read_tool_payload,
    su_code,
    tmux_code,
)

SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash", "mksh", "fish", "csh", "tcsh", "yash", "posh"})
POWERSHELLS = frozenset({"powershell", "powershell.exe", "pwsh", "pwsh.exe"})
_CMDPOS_WRAPPERS = frozenset({"sudo", "env", "exec", "nohup", "setsid", "time", "busybox", "toybox"})
_DYNAMIC_RE = lazy(r"[$`]")
SEP_PIPE, SEP_LINE, SEP_BG = "\x00|", "\x00\n", "\x00&"
_RUN_RE = lazy(r"[a-z0-9_]+")
MAX_NESTING = 8
# Each launcher passes a suffix of argv to the next one. Bound the retained
# suffixes and refuse deeper chains just as we refuse unparsed nested code.
MAX_LAUNCHERS = 32


@dataclass(slots=True, eq=False)
class Exec:
    """One program a command line runs, with the argv it gets."""

    argv: list[Word]
    cmd: Cmd
    names: frozenset[str]
    dynamic: bool
    via: tuple[str, ...]
    depth: int
    tier: int
    inert: bool = False
    args: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        # Several rules index these values in a loop.
        self.args = tuple(w.value for w in self.argv[1:])

    @property
    def carrier(self) -> str:
        return self.cmd.script.carrier

    def is_(self, *names: str) -> bool:
        return not self.names.isdisjoint(names)

    @property
    def name(self) -> str:
        return min(self.names) if self.names else ""


@dataclass(slots=True, eq=False)
class Stream:
    """The words of one script in source order, split on blanks; separators become sentinels.

    `ends[i]` marks the last token of a word and `quoted[i]` a token from a quoted word, so a rule
    can stop where `main`'s text read meets a quote."""

    toks: list[str]
    ends: list[bool]
    quoted: list[bool]
    tier: int
    inert: bool
    _index: dict[str, list[int]] | None = None
    memo: dict[object, list[int | None]] = field(default_factory=dict)

    def find(self, word: str) -> list[int]:
        if self._index is None:
            index: dict[str, list[int]] = {}
            for i, tok in enumerate(self.toks):
                for run in set(_RUN_RE.findall(tok.lower())):
                    index.setdefault(run, []).append(i)
            self._index = index
        return self._index.get(word, [])


@dataclass(slots=True, eq=False)
class View:
    text: str
    limits: Limits
    raw: str = ""
    execs: list[Exec] = field(default_factory=list)
    cmds: list[tuple[Cmd, int, bool]] = field(default_factory=list)
    streams: list[Stream] = field(default_factory=list)
    scripts: list[Script] = field(default_factory=list)
    unterminated: bool = False
    nesting_over: bool = False
    literal: bool = False          # read data as code too: prose arguments, copied heredoc bodies
    env_strings: list[str] = field(default_factory=list)
    _by_name: dict[str, list[Exec]] | None = None

    def has_quoted_data(self) -> bool:
        """Could literal mode expose more words, even inside a decoded script?"""
        for cmd, _, _ in self.cmds:
            if any(w.quoted for w in cmd.words) or any(r.heredoc and r.heredoc.quoted for r in cmd.redirs):
                return True
        return False

    def named(self, *names: str) -> list[Exec]:
        if self._by_name is None:
            by: dict[str, list[Exec]] = {}
            for ex in self.execs:
                for n in ex.names:
                    by.setdefault(n, []).append(ex)
            self._by_name = by
        if len(names) == 1:
            return self._by_name.get(names[0], [])
        return [ex for n in names for ex in self._by_name.get(n, [])]

    def unknown(self) -> list[Exec]:
        return [ex for ex in self.execs if ex.dynamic]


def build(text: str, limits: Limits, *, literal: bool = False) -> View:
    view = View(text, limits, literal=literal)
    _Walker(view).script(parse(text, limits), 0, 0, False)
    return view


def _plain_wrapper(name: str, skipped: list[str]) -> bool:
    if name == "sudo":
        return all(v.startswith("-") for v in skipped)
    if name == "env":
        return all("=" in v and not v.startswith("-") for v in skipped)
    return name in _CMDPOS_WRAPPERS and not skipped


def names_of(word: Word) -> tuple[frozenset[str], bool]:
    value = word.value
    if word.dynamic and _DYNAMIC_RE.search(value):
        return frozenset(), True
    names = {value.rstrip("/").rsplit("/", 1)[-1].lower()}
    if "," in value:  # PowerShell: `Clear-Disk,D:\x` runs Clear-Disk on an array
        names.add(value.split(",", 1)[0].rsplit("/", 1)[-1].lower())
    if "\\" in word.raw:
        plain = word.raw.replace('"', "").replace("'", "")
        names.add(plain.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower())
    return frozenset(names), False


# Programs whose quoted arguments are only printed, searched for or stored: prose, never code.
_PROSE = frozenset({"echo", "printf", "grep", "egrep", "fgrep", "rg", "ag", "ack", ":", "true", "false"})
_PROSE_SUBCOMMANDS = {"git": frozenset({"commit", "tag", "notes", "log", "grep", "show", "shortlog"}),
                      "gh": frozenset({"pr", "issue", "release"})}


def prose(cmd: Cmd) -> bool:
    """Whether the command's quoted words are data: `echo "rm -rf /"`, `git commit -m "..."`."""
    if not cmd.words or cmd.words[0].dynamic:
        return False
    name = cmd.words[0].value.rsplit("/", 1)[-1].lower()
    if name in _PROSE:
        return True
    subs = _PROSE_SUBCOMMANDS.get(name)
    return subs is not None and any(w.value in subs for w in cmd.words[1:3])


def stream(script: Script, tier: int, inert: bool, literal: bool = False) -> Stream:
    out = Stream([], [], [], tier, inert)
    for cmd in script.cmds:
        k = 0
        data = not literal and prose(cmd)
        for w in cmd.assigns:
            _emit(out, w)
        for r in cmd.redirs:
            while k < r.at and k < len(cmd.words):
                if not (data and cmd.words[k].quoted):
                    _emit(out, cmd.words[k])
                k += 1
            _push(out, [r.op], False)
            if r.heredoc is None:
                _emit(out, r.target)
        for w in cmd.words[k:]:
            if not (data and w.quoted):
                _emit(out, w)
        if cmd.sep:
            _push(out, ["\x00" + {"|&": "|", ";;": ";", ";&": ";", ";;&": ";"}.get(cmd.sep, cmd.sep)], False)
    return out


def _emit(out: Stream, w: Word) -> None:
    _push(out, _split(w.value), w.quoted)


def _push(out: Stream, toks: list[str], quoted: bool) -> None:
    for i, t in enumerate(toks):
        out.toks.append(t)
        out.ends.append(i == len(toks) - 1)
        out.quoted.append(quoted)


def _split(value: str) -> list[str]:
    return [t if t.startswith("-") else t.lower() for t in value.split()]


class _Walker:
    def __init__(self, view: View) -> None:
        self.view = view
        self.code_docs: set[int] = set()
        self.stdout_memo: dict[int, str | None] = {}
        self.current = ""

    def script(self, script: Script, depth: int, tier: int, inert: bool) -> None:
        self.view.scripts.append(script)
        self.view.streams.append(stream(script, tier, inert, self.view.literal))
        for cmd in script.cmds:
            self.view.cmds.append((cmd, tier if cmd.line_start else 1, inert))
            self.view.unterminated = self.view.unterminated or cmd.unterminated
            if not cmd.data and cmd.words:
                ctier = tier if cmd.line_start else 1
                self.run(cmd, cmd.words, depth, ctier, inert, ())
        for cmd in script.cmds:
            for r in cmd.redirs:
                doc = r.heredoc
                if doc is not None and id(doc) not in self.code_docs and doc.body.strip():
                    self.current = ""  # an unterminated body is never trusted to be data, as in `main`
                    data = doc.terminated and self.inert_body(cmd, doc.quoted)
                    self.code(doc.body, cmd, depth, tier, inert or data)
        for child in script.nested:
            self.script(child, depth, tier, inert)

    def code(self, text: str | None, cmd: Cmd, depth: int, tier: int, inert: bool) -> None:
        if not text or not text.strip():
            return
        if depth + 1 > MAX_NESTING:
            self.view.nesting_over = True
            return
        child = parse(text, self.view.limits)
        child.carrier = self.current
        self.script(child, depth + 1, tier, inert)

    def run(self, cmd: Cmd, argv: list[Word], depth: int, tier: int, inert: bool, via: tuple[str, ...]) -> None:
        while argv:
            if len(via) > MAX_LAUNCHERS:
                self.view.nesting_over = True
                return
            names, dynamic = names_of(argv[0])
            self.view.execs.append(Exec(argv, cmd, names, dynamic, via, depth, tier, inert))
            if dynamic:
                return
            nxt = self.carried(cmd, argv, names, depth, inert)
            if nxt is None:
                return
            name = min(names)
            skipped = [w.value for w in argv[1:len(argv) - len(nxt)]]
            if not _plain_wrapper(name, skipped):
                tier = 1  # `main` reads past `sudo -n`, `env A=1`, `nohup` on its first pass, nothing else
            argv, via = nxt, (*via, name)

    def carried(self, cmd: Cmd, argv: list[Word], names: frozenset[str], depth: int,
                inert: bool) -> list[Word] | None:
        """The argv a launcher carries, after handing any code it carries to `code`."""
        values = [w.value for w in argv]
        name = next((n for n in sorted(names) if n.removesuffix(".exe") in LAUNCHERS or n in LAUNCHERS),
                    min(names))
        key = name if name in LAUNCHERS else name.removesuffix(".exe")
        self.current = key
        if key in ("busybox", "toybox"):
            return argv[1:] if len(argv) > 1 and not values[1].startswith("-") else None
        if key == "xargs" or key in LAUNCHERS:
            return self.launch(cmd, argv, values, key, depth, inert)
        self.interpret(cmd, argv, values, names, depth, inert)
        return None

    def launch(self, cmd: Cmd, argv: list[Word], values: list[str], key: str, depth: int,
               inert: bool) -> list[Word] | None:
        if key == "su" or (key == "runuser" and not any(v in ("-u", "--user") or v.startswith("--user=")
                                                          for v in values)):
            self.code(su_code(values), cmd, depth, 1, inert)
            return None
        if key == "screen" and "-X" in values and "stuff" in values:
            self.code(" ".join(values[values.index("stuff") + 1:]).replace("\\n", "\n"), cmd, depth, 1, inert)
            return None
        peeled = peel(key, LAUNCHERS[key], values)
        if key == "env" and peeled.code is not None:
            split = env_split(peeled.code)
            self.view.env_strings.append(peeled.code)
            if split is not None:  # `env -S 'a b' c` runs as `env a b c`
                words = [Word(w, w, dynamic=d, quoted=True) for w, d in split]
                st = Stream([], [], [], 1, inert)
                for w in words:
                    _emit(st, w)
                self.view.streams.append(st)
                return [Word("env", "env"), *words, *argv[peeled.rest:]]
            self.code(" ".join([peeled.code, *values[peeled.rest:]]), cmd, depth, 1, inert)
            return None
        self.code(peeled.code, cmd, depth, 1, inert)
        if peeled.start is None:
            return None
        carried = argv[peeled.start:]
        if key == "xargs" and cmd.prev is not None and not any(v.startswith(("-I", "-i", "--replace"))
                                                               for v in values[:peeled.start]):
            piped = self.stdout(cmd.prev)
            if piped is not None:
                carried = carried + [Word(t, t) for t in piped.split()]
        return carried

    def interpret(self, cmd: Cmd, argv: list[Word], values: list[str], names: frozenset[str], depth: int,
                  inert: bool) -> None:
        """Code that shells, `eval`, `source`, PowerShell, `cmd /c` and friends run."""
        if not names.isdisjoint(SHELLS):
            self.shell(cmd, argv, values, depth, inert)
        elif "eval" in names:
            self.code(" ".join(values[2:] if values[1:2] == ["--"] else values[1:]), cmd, depth, 1, inert)
        elif names & {"source", "."}:
            self.sourced(cmd, argv, depth, inert)
        elif "trap" in names and len(values) > 2 and not values[1].startswith("-"):
            self.code(values[1], cmd, depth, 1, inert)
        elif "find" in names:
            self.find_exec(cmd, argv, depth, inert)
        elif not names.isdisjoint(POWERSHELLS):
            code, encoded = powershell_payload(values)
            if code is None and "-" in values[1:]:  # `pwsh -` reads its script from stdin
                code = self.stdin(cmd)
            self.code(_utf16_b64(code) if encoded else code, cmd, depth, 1, inert)
        elif names & {"cmd", "cmd.exe"}:
            self.code(cmd_payload(values), cmd, depth, 1, inert)
        elif names & {"iex", "invoke-expression"}:
            rest = [v for v in values[1:] if v.lower() != "-command"]
            self.code(" ".join(rest), cmd, depth, 1, inert)
        elif "tmux" in names:
            self.code(tmux_code(values), cmd, depth, 1, inert)
        elif (tool := next((t for t in READ_TOOLS if t in names), None)) is not None:
            found = read_tool_payload(tool, values[1:])  # `man -P CMD`, `rg --pre CMD`: run as code
            self.code(found[1] if found else None, cmd, depth, 1, inert)

    def shell(self, cmd: Cmd, argv: list[Word], values: list[str], depth: int, inert: bool) -> None:
        found, idx = bash_payload(values)
        if found:
            self.code(values[idx] if idx is not None else None, cmd, depth, 1, inert)
            return
        reads_stdin = any(v.startswith("-") and not v.startswith("--") and "s" in v[1:] for v in values[1:])
        if idx is not None and values[idx] not in ("-", "/dev/stdin") and not reads_stdin:
            for proc in argv[idx].procs:
                self.code(self.output(proc), cmd, depth, 1, inert)
            return
        # A heredoc or here-string is in the line `main` reads first, so its body ranks with the line.
        here = any(r.op.startswith("<<") for r in cmd.redirs)
        self.code(self.stdin(cmd), cmd, depth, 0 if here else 1, inert)

    def sourced(self, cmd: Cmd, argv: list[Word], depth: int, inert: bool) -> None:
        if len(argv) < 2:
            return
        if argv[1].value in ("/dev/stdin", "-"):
            self.code(self.stdin(cmd), cmd, depth, 1, inert)
        for proc in argv[1].procs:
            self.code(self.output(proc), cmd, depth, 1, inert)

    def find_exec(self, cmd: Cmd, argv: list[Word], depth: int, inert: bool) -> None:
        i = 1
        while i < len(argv):
            if argv[i].value in ("-exec", "-execdir", "-ok", "-okdir"):
                j = i + 1
                while j < len(argv) and argv[j].value not in (";", "+"):
                    j += 1
                if j > i + 1:
                    self.run(cmd, argv[i + 1:j], depth, 1, inert, ("find",))
                i = j
            i += 1

    def stdin(self, cmd: Cmd) -> str | None:
        """What a command reads on stdin, when the command line spells it out."""
        for r in cmd.redirs:
            if r.op == "<<<":
                return r.target.value + "\n"
            if r.heredoc is not None:
                self.code_docs.add(id(r.heredoc))
                return r.heredoc.body
            if r.op == "<" and r.target.procs:
                return self.output(r.target.procs[0])
        return self.stdout(cmd.prev) if cmd.prev is not None else None

    def stdout(self, cmd: Cmd) -> str | None:
        key = id(cmd)
        if key not in self.stdout_memo:
            self.stdout_memo[key] = None
            self.stdout_memo[key] = self._stdout(cmd)
        return self.stdout_memo[key]

    def _stdout(self, cmd: Cmd) -> str | None:
        words = cmd.words
        if not words or any(w.dynamic for w in words):
            return None
        name = words[0].value.rsplit("/", 1)[-1]
        if name in ("echo", "printf"):
            return static_print(words)
        if name == "cat" and len(words) == 1:
            return self.stdin(cmd)
        if name in ("base64", "base32") and any(w.value in ("-d", "-D", "--decode") for w in words[1:]):
            data = self.stdin(cmd)
            return None if data is None else _decode(name, data)
        if name == "rev" and len(words) == 1:
            data = self.stdin(cmd)
            return None if data is None else "\n".join(line[::-1] for line in data.split("\n"))
        return None

    def output(self, script: Script) -> str | None:
        return self.stdout(script.cmds[-1]) if script.cmds else None

    def inert_body(self, cmd: Cmd, quoted: bool) -> bool:
        """A quoted heredoc that `cat` only copies, into a file nothing later in the line runs."""
        if self.view.literal:
            return False
        if not quoted or not cmd.words or cmd.words[0].value.rsplit("/", 1)[-1] != "cat" or len(cmd.words) > 1:
            return False
        targets = {r.target.value.rsplit("/", 1)[-1] for r in cmd.redirs if r.op in (">", ">>", ">|")}
        if not targets:
            return True
        script = cmd.script
        later = script.source[cmd.end:]
        return not any(t and t in later for t in targets)


def _decode(name: str, data: str) -> str | None:
    try:
        raw = (base64.b64decode if name == "base64" else base64.b32decode)("".join(data.split()) + "===")
    except (binascii.Error, ValueError):
        return None
    return raw.decode("utf-8", "replace")


def _utf16_b64(code: str | None) -> str | None:
    if code is None:
        return None
    try:
        return base64.b64decode(code + "===").decode("utf-16-le", "replace")
    except (binascii.Error, ValueError):
        return None
