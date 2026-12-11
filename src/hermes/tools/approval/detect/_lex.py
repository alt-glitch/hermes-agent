"""Bash command lines to simple commands, in one left-to-right pass.

The parser reads what bash would run: simple commands across lists, pipelines, subshells, brace
groups, compound-command bodies (case arms included), function bodies, command and process
substitutions and heredoc bodies. Words are quote-removed, `$'..'` decoded and brace-expanded; a
part whose value only the running shell knows keeps its source text and marks the word dynamic.
Nothing here is backtracking: every character is consumed once per nesting level, and nesting is
capped by the caller's limits.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from itertools import pairwise

from hermes.tools.approval.detect._rx import lazy

_BLANK = " \t\f\v"
_STOP = " \t\r\f\v\n;&|()<>"
_OPEN, _COMMA, _CLOSE, _SPLIT = "\ue001", "\ue002", "\ue003", "\ue004"  # private-use marks
_HOME_VARS = frozenset({"HOME", "home"})
_HERMES_VARS = frozenset({"HERMES_HOME", "hermes_home"})
_RESERVED = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}",
                       "coproc", "esac", "in"})
_DECLARERS = frozenset({"export", "declare", "local", "readonly", "typeset"})
_MAX_BRACE = 64
_MAX_BRACE_WORD = 1024
_MAX_VAR = 4096
_ASSIGN_RE = lazy(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?\+?=")
_REDIR_RE = lazy(r"(?:\d+|\{[A-Za-z_]\w*\})?(<<<|<<-|<<|<>|<&|>>|>&|>\||&>>|&>|<(?!\()|>(?!\())")
_PARAM_RE = lazy(r"([#!]?)([A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-])(.*)", re.DOTALL)
_ANSI_RE = lazy(r"\\(?:x([0-9A-Fa-f]{1,2})|([0-7]{1,3})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|c(.)|(.))",
                      re.DOTALL)
_ANSI_NAMED = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
               "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_LITERAL_HOME_RE = lazy(r"\$\{?(?:HERMES_HOME|hermes_home|HOME|home)\}?(?![A-Za-z0-9_])")
_SEQ_RE = lazy(r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?|([A-Za-z])\.\.([A-Za-z])")


@dataclass(slots=True, eq=False)
class Script:
    """One unit of shell code: the top-level command line or code a carrier hands to a shell."""

    source: str
    cmds: list[Cmd] = field(default_factory=list)
    funcs: list[Func] = field(default_factory=list)
    nested: list[Script] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    carrier: str = ""


@dataclass(slots=True, eq=False)
class Word:
    raw: str
    value: str
    dynamic: bool = False
    quoted: bool = False
    glob: bool = False
    brace: bool = False
    subs: tuple[Script, ...] = ()
    procs: tuple[Script, ...] = ()


@dataclass(slots=True, eq=False)
class Heredoc:
    delim: str
    quoted: bool
    strip: bool
    body: str = ""
    terminated: bool = False
    subs: tuple[Script, ...] = ()


@dataclass(slots=True, eq=False)
class Redir:
    op: str
    target: Word
    heredoc: Heredoc | None = None
    at: int = 0


@dataclass(slots=True, eq=False)
class Cmd:
    """A simple command. `data` marks words bash never runs (case patterns, for lists, `[[ ]]`)."""

    script: Script
    start: int
    end: int = 0
    words: list[Word] = field(default_factory=list)
    assigns: list[Word] = field(default_factory=list)
    redirs: list[Redir] = field(default_factory=list)
    sep: str = ""
    prev: Cmd | None = None
    line_start: bool = False
    data: bool = False
    unterminated: bool = False
    piped: bool = False        # a `|` comes before it, even with no command on its left

    @property
    def text(self) -> str:
        return self.script.source[self.start:self.end]


@dataclass(slots=True, eq=False)
class Func:
    name: str
    first: int
    last: int = -1


@dataclass(slots=True)
class Limits:
    """Shared across one scan: variable values, the expansion budget and whether a cap was hit."""

    budget: int
    vars: dict[str, str] = field(default_factory=dict)
    sub_depth: int = 0
    max_sub_depth: int = 32
    over: bool = False
    capped: bool = False


def parse(source: str, limits: Limits) -> Script:
    script = Script(source)
    _Parser(source, 0, script, limits).parse_seq(None)
    return script


def ansi_c(body: str) -> str:
    def one(m: re.Match[str]) -> str:
        hx, octal, u4, u8, ctl, named = m.groups()
        if hx or u4 or u8:
            code = int(hx or u4 or u8, 16)
            return chr(code) if code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else m.group(0)
        if octal:
            return chr(int(octal, 8) & 0xFF)
        if ctl:
            return chr(ord(ctl) & 0x1F)
        return _ANSI_NAMED.get(named, m.group(0))

    return _ANSI_RE.sub(one, body).split("\0", 1)[0]


class _Pieces:
    """The parts of one word as it is read: text plus whether brace syntax may apply to it."""

    __slots__ = ("dynamic", "glob", "procs", "quoted", "subs", "text", "unterminated")

    def __init__(self) -> None:
        self.text: list[str] = []
        self.dynamic = self.quoted = self.glob = self.unterminated = False
        self.subs: list[Script] = []
        self.procs: list[Script] = []

    def add(self, s: str) -> None:
        self.text.append(s)


class _Parser:
    def __init__(self, s: str, i: int, script: Script, limits: Limits) -> None:
        self.s, self.i, self.n = s, i, len(s)
        self.script, self.lim = script, limits
        self.pending: list[Heredoc] = []
        self.line_start = True
        self.pipe_from: Cmd | None = None
        self.piped = False
        self.braces: list[Func | None] = []
        self.unterminated = False

    # ---- lists -------------------------------------------------------------------------
    def parse_seq(self, closer: str | None, case_arm: bool = False) -> bool:
        s = self.s
        while True:
            self.skip_blanks()
            if self.i >= self.n:
                return False
            c = s[self.i]
            if c in "\n\r":
                self.newline()
                continue
            if c == ")":
                self.i += 1
                if closer == ")":
                    return True
                continue
            if case_arm and (s.startswith(";;", self.i) or s.startswith(";&", self.i)):
                return True
            if (op := self.operator()) is not None:
                self.after_operator(op)
                continue
            if c == "(":
                if s.startswith("((", self.i):
                    self.arith_command()
                else:
                    self.i += 1
                    self.subshell()
                continue
            if case_arm and self.peek_word() == "esac":
                return True
            self.command()

    def subshell(self) -> None:
        self.line_start = True
        self.lim.sub_depth += 1
        if self.lim.sub_depth > self.lim.max_sub_depth:  # nesting past the cap is not read: fail closed
            self.lim.over, self.i = True, self.n
        else:
            self.parse_seq(")")
        self.lim.sub_depth -= 1

    def operator(self) -> str | None:
        s, i = self.s, self.i
        for op in (";;&", ";;", ";&", "&&", "||", "|&", ";", "|"):
            if s.startswith(op, i):
                self.i += len(op)
                return op
        if s[i] == "&" and not s.startswith("&>", i):
            self.i += 1
            return "&"
        return None

    def after_operator(self, op: str) -> None:
        cmds = self.script.cmds
        if cmds and not cmds[-1].sep:
            cmds[-1].sep = op
        self.pipe_from = cmds[-1] if op in ("|", "|&") and cmds else None
        self.piped = op in ("|", "|&")
        self.line_start = False

    def newline(self) -> None:
        self.i += 2 if self.s.startswith("\r\n", self.i) else 1
        cmds = self.script.cmds
        if cmds and not cmds[-1].sep and self.pipe_from is None:
            cmds[-1].sep = "\n"
        if self.pending:
            self.read_heredocs()
        self.line_start = True

    def skip_blanks(self) -> None:
        s, n = self.s, self.n
        while self.i < n:
            c = s[self.i]
            if c in _BLANK:
                self.i += 1
            elif c == "\\" and s.startswith("\\\n", self.i):
                self.i += 2
            elif c == "#":
                self.comment()
            else:
                return

    def comment(self) -> None:
        j = self.s.find("\n", self.i)
        j = self.n if j < 0 else j
        self.script.comments.append(self.s[self.i:j])
        self.i = j

    def skip_inline(self) -> None:
        s, n = self.s, self.n
        while self.i < n and (s[self.i] in _BLANK or s.startswith("\\\n", self.i)):
            self.i += 2 if s[self.i] == "\\" else 1

    def peek_word(self) -> str:
        j = self.i
        while j < self.n and self.s[j] not in _STOP and self.s[j] not in "'\"\\$`":
            j += 1
        if j < self.n and self.s[j] not in _STOP:
            return ""
        return self.s[self.i:j]

    # ---- commands ----------------------------------------------------------------------
    def command(self) -> None:
        word = self.peek_word()
        if word in _RESERVED:
            self.i += len(word)
            self.reserved(word)
            return
        if word in ("case", "for", "select", "function", "[["):
            self.i += len(word)
            {"case": self.case_command, "for": self.for_command, "select": self.for_command,
             "function": self.function_command, "[[": self.cond_command}[word]()
            return
        self.simple_command()

    def reserved(self, word: str) -> None:
        if word == "{":
            self.braces.append(None)
            self.line_start = True
        elif word == "}":
            func = self.braces.pop() if self.braces else None
            if func is not None:
                func.last = len(self.script.cmds) - 1
        elif word in ("then", "do", "else"):
            self.pipe_from = None

    def new_cmd(self, start: int, data: bool = False) -> Cmd:
        cmd = Cmd(self.script, start, line_start=self.line_start, data=data)
        if not data:
            cmd.prev, self.pipe_from = self.pipe_from, None
            cmd.piped, self.piped = self.piped, False
        self.line_start = False
        return cmd

    def finish(self, cmd: Cmd) -> None:
        cmd.end = self.i
        cmd.unterminated = self.unterminated
        self.unterminated = False
        self.script.cmds.append(cmd)

    def simple_command(self) -> None:
        cmd = self.new_cmd(self.i)
        s = self.s
        while True:
            self.skip_inline()
            if self.i >= self.n or s[self.i] in "\n\r;|)" or (s[self.i] == "&" and not s.startswith("&>", self.i)):
                break
            if s[self.i] == "#" and (self.i == 0 or s[self.i - 1] in _BLANK):
                self.comment()
                break
            if (m := _REDIR_RE.match(s, self.i)) is not None:
                self.i = m.end()
                self.redirect(cmd, m.group(1))
                continue
            if s[self.i] == "(":
                if len(cmd.words) == 1 and not cmd.assigns and self.function_parens():
                    self.define(cmd.words[0].value, cmd.start)
                    return
                break
            self.add_words(cmd, self.read_word())
        self.finish(cmd)
        self.track_assignments(cmd)

    def add_words(self, cmd: Cmd, words: list[Word]) -> None:
        for w in words:
            if not cmd.words and _ASSIGN_RE.match(w.raw):
                cmd.assigns.append(w)
            else:
                cmd.words.append(w)

    def track_assignments(self, cmd: Cmd) -> None:
        pairs = cmd.assigns if not cmd.words else (
            [w for w in cmd.words[1:] if _ASSIGN_RE.match(w.raw)] if cmd.words[0].value in _DECLARERS else [])
        for w in pairs:
            name, _, value = w.value.partition("=")
            name = name.rstrip("+").split("[", 1)[0]
            if w.dynamic or len(value) > _MAX_VAR or "\n" in value:
                self.lim.vars.pop(name, None)
            else:
                self.lim.vars[name] = value

    def redirect(self, cmd: Cmd, op: str) -> None:
        self.skip_inline()
        if op in ("<<", "<<-"):
            raw_start = self.i
            words = self.read_word(heredoc_delim=True)
            raw = self.s[raw_start:self.i]
            delim = words[0].value if words else ""
            doc = Heredoc(delim, any(q in raw for q in "'\"\\"), op == "<<-")
            self.pending.append(doc)
            cmd.redirs.append(Redir(op, words[0] if words else Word("", ""), doc, len(cmd.words)))
            return
        words = self.read_word() if self.i < self.n and self.s[self.i] not in "\n;&|)" else []
        cmd.redirs.append(Redir(op, words[0] if words else Word("", "", dynamic=True), None, len(cmd.words)))
        cmd.words.extend(words[1:])

    def function_parens(self) -> bool:
        j = self.i + 1
        while j < self.n and self.s[j] in _BLANK:
            j += 1
        if j < self.n and self.s[j] == ")":
            self.i = j + 1
            return True
        return False

    def define(self, name: str, start: int) -> None:
        func = Func(name, len(self.script.cmds))
        self.script.funcs.append(func)
        while True:
            self.skip_blanks()
            if self.i < self.n and self.s[self.i] == "\n":
                self.newline()
                continue
            break
        if self.peek_word() == "{":
            self.i += 1
            self.braces.append(func)
            self.line_start = True
        elif self.i < self.n and self.s[self.i] == "(":
            self.i += 1
            self.subshell()
            func.last = len(self.script.cmds) - 1

    def function_command(self) -> None:
        self.skip_inline()
        words = self.read_word()
        self.skip_inline()
        if self.i < self.n and self.s[self.i] == "(":
            self.function_parens()
        self.define(words[0].value if words else "", self.i)

    def case_command(self) -> None:
        cmd = self.new_cmd(self.i, data=True)
        self.skip_inline()
        cmd.words.extend(self.read_word())
        self.skip_blanks_newlines()
        if self.peek_word() == "in":
            self.i += 2
        self.finish(cmd)
        while True:
            self.skip_blanks_newlines()
            if self.i >= self.n:
                return
            if self.peek_word() == "esac":
                self.i += 4
                return
            arm = self.new_cmd(self.i, data=True)
            self.case_pattern(arm)
            self.finish(arm)
            self.line_start = True
            self.parse_seq(None, case_arm=True)
            for op in (";;&", ";;", ";&"):
                if self.s.startswith(op, self.i):
                    self.i += len(op)
                    break

    def case_pattern(self, cmd: Cmd) -> None:
        if self.s[self.i] == "(":
            self.i += 1
        while self.i < self.n:
            self.skip_inline()
            c = self.s[self.i] if self.i < self.n else "\n"
            if c == ")":
                self.i += 1
                return
            if c == "|":
                self.i += 1
                continue
            if c in "\n;&(<>":
                return
            cmd.words.extend(self.read_word())

    def skip_blanks_newlines(self) -> None:
        while True:
            self.skip_blanks()
            if self.i < self.n and self.s[self.i] == "\n":
                self.newline()
                continue
            return

    def for_command(self) -> None:
        self.skip_inline()
        if self.s.startswith("((", self.i):
            self.arith_command()
            return
        cmd = self.new_cmd(self.i, data=True)
        name = self.read_word()
        cmd.words.extend(name)
        self.skip_blanks_newlines()
        if self.peek_word() == "in":
            self.i += 2
            while True:
                self.skip_inline()
                if self.i >= self.n or self.s[self.i] in "\n;&|)":
                    break
                cmd.words.extend(self.read_word())
        for w in name:
            self.lim.vars.pop(w.value, None)
        self.finish(cmd)

    def cond_command(self) -> None:
        cmd = self.new_cmd(self.i, data=True)
        s = self.s
        while True:
            self.skip_inline()
            if self.i >= self.n or s[self.i] == "\n":
                break
            if self.peek_word() == "]]":
                self.i += 2
                break
            if s[self.i] in "&|()<>;":
                self.i += 1
                continue
            cmd.words.extend(self.read_word())
        self.finish(cmd)

    def arith_command(self) -> None:
        cmd = self.new_cmd(self.i, data=True)
        start = self.i
        p = _Pieces()
        self.i += 2
        self.read_arith(p, 2)
        cmd.words.append(Word(self.s[start:self.i], self.s[start:self.i], dynamic=True, subs=tuple(p.subs)))
        self.finish(cmd)

    # ---- heredocs ----------------------------------------------------------------------
    def read_heredocs(self) -> None:
        pending, self.pending = self.pending, []
        for doc in pending:
            lines: list[str] = []
            while self.i < self.n:
                line = self.line()
                while not doc.quoted and (len(line) - len(line.rstrip("\\"))) % 2 and self.i < self.n:
                    line = line[:-1] + self.line()  # `\<newline>` joins lines in an unquoted body
                probe = line.lstrip("\t") if doc.strip else line
                if probe.rstrip("\r") == doc.delim:
                    doc.terminated = True
                    break
                lines.append(probe)
            body = "\n".join(lines)
            if doc.quoted:
                doc.body = body
            else:
                p = _Pieces()
                _Parser(body, 0, self.script, self.lim).read_double(p, heredoc=True)
                doc.body, doc.subs = "".join(p.text), tuple(p.subs)

    def line(self) -> str:
        j = self.s.find("\n", self.i)
        j = self.n if j < 0 else j
        line, self.i = self.s[self.i:j], min(j + 1, self.n)
        return line

    # ---- words -------------------------------------------------------------------------
    def read_word(self, heredoc_delim: bool = False) -> list[Word]:
        s, start = self.s, self.i
        p = _Pieces()
        if s.startswith(("<(", ">("), self.i):
            self.i += 2
            p.procs.append(self.child_script(")"))
            p.add(s[start:self.i])
            p.dynamic = True
        while self.i < self.n:
            c = s[self.i]
            if c in _STOP:
                if c == "(" and self.i > start and s[self.i - 1] in "@!+*?=":
                    self.read_balanced(p)
                    continue
                break
            self.word_char(p, c, start, heredoc_delim)
        if self.i == start and self.i < self.n:
            p.add(s[self.i])
            self.i += 1
        if p.unterminated:
            self.unterminated = True
        return self.expand(s[start:self.i], p)

    def word_char(self, p: _Pieces, c: str, start: int, heredoc_delim: bool) -> None:
        s = self.s
        if c == "\\":
            if s.startswith("\\\n", self.i):
                self.i += 2
                return
            p.add(s[self.i + 1:self.i + 2])
            p.quoted = True
            self.i += 2
        elif c == "'":
            j = s.find("'", self.i + 1)
            if j < 0:
                p.unterminated, j = True, self.n
            p.add(s[self.i + 1:j])
            p.quoted, self.i = True, j + 1
        elif c == '"':
            self.i += 1
            p.quoted = True
            self.read_double(p)
        elif c == "$" and not heredoc_delim:
            self.dollar(p)
        elif c == "`" and not heredoc_delim:
            self.backtick(p)
        elif c == "~" and self.i == start and (self.i + 1 >= self.n or s[self.i + 1] in _STOP + "/"):
            p.add("~")
            self.i += 1
        else:
            if c in "*?[":
                p.glob = True
            p.add({"{": _OPEN, ",": _COMMA, "}": _CLOSE}.get(c, c))
            self.i += 1

    def read_double(self, p: _Pieces, heredoc: bool = False) -> None:
        s, n = self.s, self.n
        while self.i < n:
            c = s[self.i]
            if c == '"' and not heredoc:
                self.i += 1
                return
            if c == "\\":
                nxt = s[self.i + 1:self.i + 2]
                if nxt == "\n":
                    self.i += 2
                    continue
                p.add(nxt if nxt in '$`"\\' and (nxt != '"' or not heredoc) else c + nxt)
                self.i += 2
            elif c == "$":
                self.dollar(p, quoted=True)
            elif c == "`":
                self.backtick(p)
            else:
                j = self.i + 1
                while j < n and s[j] not in '"\\$`':
                    j += 1
                p.add(s[self.i:j])
                self.i = j
        if not heredoc:
            p.unterminated = True

    def dollar(self, p: _Pieces, quoted: bool = False) -> None:
        s, i = self.s, self.i
        while s.startswith("\\\n", i + 1):  # `$\<newline>(` is `$(`: bash drops the continuation first
            i += 2
            self.i = i
        nxt = s[i + 1:i + 2]
        if nxt == "'" and not quoted:
            j = i + 2
            while j < self.n and s[j] != "'":
                j += 2 if s[j] == "\\" else 1
            if j >= self.n:
                p.unterminated = True
            p.add(ansi_c(s[i + 2:min(j, self.n)]))
            p.quoted, self.i = True, j + 1
        elif nxt == '"' and not quoted:
            self.i += 2
            p.quoted = True
            self.read_double(p)
        elif s.startswith("((", i + 1):
            self.arith_or_subst(p)
        elif nxt == "(":
            self.i += 2
            self.substitution(p, self.child_script(")"), i)
        elif nxt == "{":
            self.braced_param(p, quoted)
        elif (m := re.match(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-]", s[i + 1:i + 64])) is not None:
            self.i = i + 1 + m.end()
            self.param(p, m.group(0), "", s[i:self.i], quoted)
        else:
            p.add("$")
            self.i += 1

    def arith_or_subst(self, p: _Pieces) -> None:
        start = self.i
        self.i += 3
        probe = _Pieces()
        if self.read_arith(probe, 2):
            p.subs.extend(probe.subs)
            p.add(self.s[start:self.i])
            p.dynamic = True
            return
        self.i = start + 2
        self.substitution(p, self.child_script(")"), start)

    def read_arith(self, p: _Pieces, depth: int) -> bool:
        s = self.s
        while self.i < self.n:
            c = s[self.i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 1:
                    if s.startswith("))", self.i):
                        self.i += 2
                        return True
                    return False
            elif c == "$" and s.startswith("$(", self.i) and not s.startswith("$((", self.i):
                self.i += 2
                p.subs.append(self.child_script(")"))
                continue
            elif c == "`":
                self.backtick(_Pieces())
                continue
            self.i += 1
        p.unterminated = True
        return True

    def read_balanced(self, p: _Pieces) -> None:
        depth, s = 0, self.s
        start = self.i
        while self.i < self.n:
            c = s[self.i]
            depth += (c == "(") - (c == ")")
            self.i += 1
            if depth == 0 or c == "\n":
                break
        p.add(s[start:self.i])
        p.glob = True

    def substitution(self, p: _Pieces, inner: Script, start: int) -> None:
        text = self.s[start:self.i]
        p.subs.append(inner)
        out = literal_output(inner)
        if out is None:
            p.add(text)
            p.dynamic = True
        else:
            p.add(out)
            p.quoted = True

    def backtick(self, p: _Pieces) -> None:
        s, start = self.s, self.i
        j = self.i + 1
        body: list[str] = []
        while j < self.n and s[j] != "`":
            if s[j] == "\\" and j + 1 < self.n and s[j + 1] in "`$\\":
                body.append(s[j + 1])
                j += 2
            else:
                body.append(s[j])
                j += 1
        if j >= self.n:
            p.unterminated = True
        self.i = j + 1
        self.substitution(p, self.nested("".join(body)), start)

    def child_script(self, closer: str) -> Script:
        child = Script(self.s)
        self.script.nested.append(child)
        self.lim.sub_depth += 1
        if self.lim.sub_depth > self.lim.max_sub_depth:
            self.lim.over = True
            self.i = self.n
        else:
            sub = _Parser(self.s, self.i, child, self.lim)
            if not sub.parse_seq(closer):
                self.unterminated = True
            self.i = sub.i
        self.lim.sub_depth -= 1
        return child

    def nested(self, text: str) -> Script:
        child = Script(text)
        self.script.nested.append(child)
        self.lim.sub_depth += 1
        if self.lim.sub_depth > self.lim.max_sub_depth:
            self.lim.over = True
        else:
            _Parser(text, 0, child, self.lim).parse_seq(None)
        self.lim.sub_depth -= 1
        return child

    def braced_param(self, p: _Pieces, quoted: bool) -> None:
        s, start = self.s, self.i
        self.i += 2
        depth = 1
        inner = _Pieces()
        while self.i < self.n:
            c = s[self.i]
            if c == "}":
                depth -= 1
                if depth == 0:
                    break
                self.i += 1
            elif c == "$" and s.startswith("${", self.i):
                depth += 1
                self.i += 2
            elif c in "$`":
                (self.dollar if c == "$" else self.backtick)(inner)
            elif c == "'" and not quoted:
                j = s.find("'", self.i + 1)
                self.i = self.n if j < 0 else j + 1
            elif c == "\\":
                self.i += 2
            else:
                self.i += 1
        if self.i >= self.n:
            p.unterminated = True
        body = s[start + 2:min(self.i, self.n)]
        self.i = min(self.i + 1, self.n)
        p.subs.extend(inner.subs)
        m = _PARAM_RE.match(body)
        if m is None or m.group(1):
            p.add(s[start:self.i])
            p.dynamic = True
            return
        self.param(p, m.group(2), m.group(3), s[start:self.i], quoted)

    def param(self, p: _Pieces, name: str, op: str, raw: str, quoted: bool) -> None:
        if name in _HOME_VARS and not op:
            p.add("~")
            return
        if name in _HERMES_VARS and not op:
            p.add("~/.hermes")
            return
        if name == "IFS":
            p.add(" " if quoted else _SPLIT)
            return
        known = self.lim.vars.get(name)
        if known is not None and not op and self.spend(len(known)):
            p.add(known if quoted else known.replace(" ", _SPLIT).replace("\t", _SPLIT))
            return
        if op[:2] in (":-", ":=") or op[:1] in ("-", "="):
            p.add(_strip_quotes(op[2:] if op[:1] == ":" else op[1:]))
        elif op[:1] == "/" and op.count("/") >= 2:
            p.add(_strip_quotes(op.rsplit("/", 1)[1]))
        else:
            p.add(raw)
        p.dynamic = True

    def spend(self, n: int) -> bool:
        self.lim.budget -= n
        if self.lim.budget < 0:
            self.lim.capped = True
            return False
        return True

    def expand(self, raw: str, p: _Pieces) -> list[Word]:
        text = "".join(p.text)
        values = _expand_braces(text, self) if _OPEN in text else [text]
        braced = len(values) > 1
        out: list[Word] = []
        for v in values:
            v = v.replace(_OPEN, "{").replace(_COMMA, ",").replace(_CLOSE, "}")
            if "$" in v:  # `main` reads a literal '$HOME/.ssh' as the home it names
                v = _LITERAL_HOME_RE.sub(lambda m: "~/.hermes" if "hermes" in m.group(0).lower() else "~", v)
            parts = [x for x in v.split(_SPLIT) if x] if _SPLIT in v else [v]
            for part in parts:
                out.append(Word(raw, part, p.dynamic, p.quoted, p.glob, braced or len(parts) > 1,
                                tuple(p.subs), tuple(p.procs)))
        return out


def _strip_quotes(text: str) -> str:
    return text.replace("'", "").replace('"', "").replace("\\", "")


def literal_output(script: Script) -> str | None:
    """What `$(echo x)` / `$(printf %s x)` prints, when it is a single literal command."""
    if len(script.cmds) != 1 or script.nested:
        return None
    words = script.cmds[0].words
    if not words or any(w.dynamic for w in words) or script.cmds[0].redirs:
        return None
    out = static_print(words)
    return None if out is None else out.rstrip("\n")


def static_print(words: list[Word]) -> str | None:
    """The output of an `echo` or `printf` whose words are all literal, else None."""
    name = words[0].value
    args = [w.value for w in words[1:]]
    if name == "echo":
        escapes = False
        while args and re.fullmatch(r"-[neE]+", args[0]):
            escapes = escapes or "e" in args[0]
            args = args[1:]
        text = " ".join(args)
        return (ansi_c(text) if escapes else text) + "\n"
    if name == "printf" and args:
        fmt, rest = args[0], args[1:]
        if "%" not in fmt.replace("%%", ""):
            return ansi_c(fmt).replace("%%", "%")
        if fmt in ("%s", "%s\\n", "%b", "%b\\n", "%s ", "%s\\n\\n"):
            sep = "\n" if "\\n" in fmt else " " if fmt.endswith(" ") else ""
            return sep.join(ansi_c(a) if "b" in fmt else a for a in rest) + sep
    return None


def _expand_braces(text: str, parser: _Parser) -> list[str]:
    """Bash brace expansion over the marked text (unquoted `{` `,` `}` only), capped."""
    calls = [0]
    results = _brace(text, calls) if len(text) <= _MAX_BRACE_WORD else [text]
    if len(text) > _MAX_BRACE_WORD or len(results) > _MAX_BRACE or calls[0] > 2 * _MAX_BRACE \
            or not parser.spend(sum(len(r) for r in results)):
        parser.lim.capped = True
        return [text]
    return results


def _group(text: str) -> tuple[int, int, list[str]] | None:
    """The leftmost brace group that expands: (open, close, alternatives)."""
    stack: list[tuple[int, list[int]]] = []
    best: tuple[int, int, list[str]] | None = None
    for j, ch in enumerate(text):
        if ch == _OPEN:
            stack.append((j, []))
        elif ch == _COMMA and stack:
            stack[-1][1].append(j)
        elif ch == _CLOSE and stack:
            start, commas = stack.pop()
            if best is not None and best[0] < start:
                continue
            if commas:
                bounds = [start, *commas, j]
                best = (start, j, [text[a + 1:b] for a, b in pairwise(bounds)])
            elif (seq := _sequence(text[start + 1:j])) is not None:
                best = (start, j, seq)
    return best


def _brace(text: str, calls: list[int]) -> list[str]:
    calls[0] += 1
    found = _group(text) if calls[0] <= 2 * _MAX_BRACE else None
    if found is None:
        return [text]
    start, end, alts = found
    out: list[str] = []
    for alt in alts:
        out.extend(_brace(text[:start] + alt + text[end + 1:], calls))
        if len(out) > _MAX_BRACE:
            break
    return out


def _sequence(body: str) -> list[str] | None:
    m = _SEQ_RE.fullmatch(body)
    if m is None:
        return None
    if m.group(4):
        a, b = ord(m.group(4)), ord(m.group(5))
        step = 1 if b >= a else -1
        return [chr(c) for c in range(a, b + step, step)][:_MAX_BRACE + 1]
    a, b = int(m.group(1)), int(m.group(2))
    step = abs(int(m.group(3) or 1)) or 1
    step = step if b >= a else -step
    if abs(b - a) // abs(step) > _MAX_BRACE:
        return [str(a)] * (_MAX_BRACE + 1)
    return [str(v) for v in range(a, b + (1 if step > 0 else -1), step)]
