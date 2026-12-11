"""The text a `browser_exec` snippet types into a page, masked for display.

A password reaches a snippet as a plain literal (`fill_input('#pass', 'hunter2')`) that looks like
no secret, so a tool line would show it in a chat. Every value the snippet types becomes `'***'`
whatever it looks like; selectors, URLs and the rest of the code stay readable.

The snippet is read as Python. A typed value is found by position or keyword (`fill_input`'s second
argument, `type_text`'s first, `text=`, a splat, a `{'text': ...}` params dict of an `insertText`
call) and followed through plain names: assignments, loop targets, `with ... as`, and parameters of
functions the snippet defines and calls. JavaScript's `el.value = '...'` is masked by text. Code
that does not parse has every literal inside each typing call masked, and a snippet the walk cannot
finish has every literal masked: display masking fails closed and never raises. The tool itself
always receives the code untouched.
"""
from __future__ import annotations

import ast
import re
from collections.abc import Iterable

_TYPED_ARG = {"fill_input": 1, "type_text": 0}      # helper -> position of the typed value
_TYPING_CALL = re.compile(r"\b(?:fill_input|type_text)\s*\(|insertText")
_VALUE_ASSIGN = re.compile(r"\.value\s*=(?!=)\s*")
_STRING_PREFIX = re.compile(r"[fFrRbBuU]{1,2}(?=[\"'`\\])")
_QUOTES = ("'''", '"""', "\\'", '\\"', "\\`", "'", '"', "`")
_COMMENT = re.compile(r"#[^\r\n]*")
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")   # a line with its break, as Python's tokenizer ends one
_MASK = "'***'"

Span = tuple[int, int, str]          # (start, end, replacement)


def _literal(code: str, start: int) -> tuple[str, str, int] | None:
    """(prefix, quote, end) of the string literal at *start*; quote is "" when it never closes (it then
    runs to the line's end). None when no literal starts there."""
    prefix_match = _STRING_PREFIX.match(code, start)
    prefix = prefix_match.group(0) if prefix_match else ""
    open_at = start + len(prefix)
    quote = next((q for q in _QUOTES if code.startswith(q, open_at)), None)
    if quote is None:
        return None
    i, triple = open_at + len(quote), len(quote) == 3
    while i < len(code):
        if code.startswith(quote, i):
            return prefix, quote, i + len(quote)
        if code[i] in "\r\n" and not triple:
            break
        i += 2 if code[i] == "\\" else 1
    return prefix, "", i


def _masked_literal(code: str, start: int) -> Span | None:
    found = _literal(code, start)
    if found is None:
        return None
    prefix, quote, end = found
    return start, end, f"{prefix}{quote}***{quote}"


def _comment_end(code: str, i: int) -> int:
    """Index past the `#` comment at *i*, its line break excluded."""
    match = _COMMENT.match(code, i)
    return match.end() if match else i + 1


def _closing_paren(code: str, i: int) -> int:
    """Where the parenthesis *i* sits inside closes; literals and comments are stepped over."""
    depth = 1
    while i < len(code):
        found = _literal(code, i) if code[i] in "'\"`\\" else None
        if found is not None:
            i = max(found[2], i + 1)
            continue
        if code[i] == "#":
            i = _comment_end(code, i)
            continue
        depth += {"(": 1, ")": -1}.get(code[i], 0)
        if depth == 0:
            return i
        i += 1
    return i


def _every_literal(code: str, start: int, end: int) -> list[Span]:
    """A mask for each literal in code[start:end] by raw text. Quoted text in a comment is masked
    too; an unterminated literal outside a comment masks the rest of the region."""
    out: list[Span] = []
    i, comment_end = start, start
    while i < end:
        if code[i] == "#" and i >= comment_end:
            comment_end = _comment_end(code, i)
        found = _literal(code, i) if code[i] in "'\"`\\" else None
        if found is None:
            i += 1
            continue
        prefix, quote, lit_end = found
        if not quote and i >= comment_end:
            out.append((i, max(end, lit_end), f"{prefix}***"))
            break
        out.append((i, lit_end, f"{prefix}{quote}***{quote}"))
        i = max(lit_end, i + 1)
    return out


class _Offsets:
    """AST positions (line, UTF-8 byte column) as character offsets into the snippet."""

    def __init__(self, code: str) -> None:
        self.lines = [*_LINE.findall(code), ""]
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line))

    def _at(self, line: int, column: int) -> int:
        text = self.lines[line - 1]
        return self.starts[line - 1] + len(text.encode()[:column].decode(errors="ignore"))

    def span(self, node: ast.expr) -> tuple[int, int]:
        assert node.end_lineno is not None and node.end_col_offset is not None
        return self._at(node.lineno, node.col_offset), self._at(node.end_lineno, node.end_col_offset)


def _bindings(tree: ast.AST) -> dict[str, list[ast.expr]]:
    """Every value each plain name is bound to anywhere in the snippet (a tuple target binds each
    of its names to the whole value)."""
    out: dict[str, list[ast.expr]] = {}

    def bind(target: ast.AST, value: ast.expr) -> None:
        for node in ast.walk(target):
            if isinstance(node, ast.Name):
                out.setdefault(node.id, []).append(value)

    defined: dict[str, ast.arguments] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                bind(target, node.value)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None:
            bind(node.target, node.value)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            bind(node.target, node.iter)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            bind(node.optional_vars, node.context_expr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined[node.name] = node.args
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in defined:
            params = defined[node.func.id]
            names = [a.arg for a in (*params.posonlyargs, *params.args, *params.kwonlyargs)]
            names += [a.arg for a in (params.vararg, params.kwarg) if a is not None]
            for value in (*node.args, *(kw.value for kw in node.keywords)):
                for name in names:
                    out.setdefault(name, []).append(value)
    return out


class _Walk(ast.NodeVisitor):
    def __init__(self, tree: ast.AST, code: str) -> None:
        self.offsets, self.bound = _Offsets(code), _bindings(tree)
        self.spans: list[Span] = []
        self.followed: set[str] = set()
        self.followed_dicts: set[str] = set()

    def strings(self, expr: ast.expr) -> None:
        for node in ast.walk(expr):
            if isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                self.spans.append((*self.offsets.span(node), _MASK))
            elif isinstance(node, ast.Name) and node.id not in self.followed:
                self.followed.add(node.id)
                for value in self.bound.get(node.id, ()):
                    self.strings(value)

    def text_entry(self, expr: ast.expr) -> None:
        if isinstance(expr, ast.Dict):
            for key, value in zip(expr.keys, expr.values, strict=True):
                if key is None:
                    self.text_entry(value)
                elif isinstance(key, ast.Constant) and key.value == "text":
                    self.strings(value)
        elif isinstance(expr, ast.Name) and expr.id not in self.followed_dicts:
            self.followed_dicts.add(expr.id)
            for value in self.bound.get(expr.id, ()):
                self.text_entry(value)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name in _TYPED_ARG:
            for i, arg in enumerate(node.args):
                if i == _TYPED_ARG[name] or isinstance(arg, ast.Starred):
                    self.strings(arg)
            for kw in node.keywords:
                if kw.arg == "text":
                    self.strings(kw.value)
                elif kw.arg is None:
                    self.text_entry(kw.value)
        elif _names_insert_text(node):
            for kw in node.keywords:
                (self.strings if kw.arg == "text" else self.text_entry)(kw.value)
            for arg in node.args:
                self.text_entry(arg)
        self.generic_visit(node)


def _names_insert_text(node: ast.Call) -> bool:
    return any(isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.endswith("insertText")
               for a in (*node.args, *(kw.value for kw in node.keywords)))


def _spans(code: str) -> list[Span]:
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        spans = [s for m in _TYPING_CALL.finditer(code)
                 for s in _every_literal(code, m.end(), _closing_paren(code, m.end()))]
    else:
        walk = _Walk(tree, code)
        walk.visit(tree)
        spans = walk.spans
    return spans + [s for m in _VALUE_ASSIGN.finditer(code) if (s := _masked_literal(code, m.end()))]


def _apply(code: str, spans: Iterable[Span]) -> str:
    out, pos = [], 0
    for start, end, replacement in sorted(spans, key=lambda s: (s[0], -s[1])):
        if start < pos:
            continue
        out.append(code[pos:start] + replacement)
        pos = end
    return "".join(out) + code[pos:]


def mask_typed(code: str) -> str:
    """*code* with every value it types into a page replaced by `'***'`."""
    try:
        spans = _spans(code)
    except Exception:  # display masking must never stop the call: mask every literal instead
        spans = _every_literal(code, 0, len(code))
    return _apply(code, spans)
