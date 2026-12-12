"""What the model typed as a search, parsed once into terms and operators.

User text never reaches FTS5 as syntax (bug class C01): every term is emitted as a double-quoted
string, so `--force`, `.env`, `rm -rf`, `TODO:` or a backtick cannot be read as a column filter,
a NOT or a syntax error. The operators the tool documents (`AND`, `OR`, `NOT`, `"phrases"`,
`prefix*`) come only from the parsed structure, and an operator with nothing on one side is dropped
instead of failing the whole query.
"""

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Literal

Op = Literal["AND", "OR", "NOT"]
_OPERATORS: dict[str, Op] = {"AND": "AND", "OR": "OR", "NOT": "NOT"}
_MAX_CHARS = 2048
_UNITS = re.compile(r'"([^"]*)"|([^\s"]+)')
_CJK = ((0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0x20000, 0x2A6DF), (0x3000, 0x303F), (0x3040, 0x309F),
        (0x30A0, 0x30FF), (0xAC00, 0xD7AF))


def _token_char(ch: str) -> bool:
    """A character FTS5's unicode61 tokenizer keeps (categories L*, N*, Co); the rest separate."""
    category = unicodedata.category(ch)
    return category[0] in "LN" or category == "Co"


def is_cjk(text: str) -> bool:
    return any(lo <= ord(ch) <= hi for ch in text for lo, hi in _CJK)


@dataclass(frozen=True, slots=True)
class Term:
    text: str
    quoted: bool = False   # written as a "phrase": shown with its quotes
    prefix: bool = False   # written as `word*`

    def match(self) -> str:
        return '"' + self.text.replace('"', '""') + '"' + ("*" if self.prefix else "")

    def shown(self) -> str:
        return f'"{self.text}"' if self.quoted else self.text + ("*" if self.prefix else "")


@dataclass(frozen=True, slots=True)
class Query:
    """`terms[0] ops[0] terms[1] ...`; an op of None is FTS5's implicit AND."""

    terms: tuple[Term, ...]
    ops: tuple[Op | None, ...]

    def __bool__(self) -> bool:
        return bool(self.terms)

    def _join(self, parts: list[str]) -> str:
        out = parts[:1]
        for op, part in zip(self.ops, parts[1:], strict=True):
            out.append(f"{op} {part}" if op else part)
        return " ".join(out)

    def match(self) -> str:
        """The FTS5 MATCH expression for the word index."""
        return self._join([t.match() for t in self.terms])

    def shown(self) -> str:
        return self._join([t.shown() for t in self.terms])

    def trigram(self) -> str | None:
        """The substring index's expression, when every term is long enough to have a trigram."""
        if not self.terms or any(len(t.text) < 3 for t in self.terms):
            return None
        return self._join(['"' + t.text.replace('"', '""') + '"' for t in self.terms])

    def any_term(self) -> Query | None:
        """The same terms ORed, for a miss on all of them; None for one term or an explicit OR/NOT."""
        if len(self.terms) < 2 or any(op in ("OR", "NOT") for op in self.ops):
            return None
        return Query(self.terms, ("OR",) * (len(self.terms) - 1))

    def groups(self) -> list[list[tuple[str, bool]]]:
        """The query as OR-separated groups of (term, negated), ANDed within a group: the shape a
        substring scan evaluates."""
        groups: list[list[tuple[str, bool]]] = [[(self.terms[0].text, False)]] if self.terms else []
        for op, term in zip(self.ops, self.terms[1:], strict=True):
            if op == "OR":
                groups.append([])
            groups[-1].append((term.text, op == "NOT"))
        return [g for g in groups if any(not negated for _, negated in g)]

    def without_prefix(self) -> Query:
        return Query(tuple(replace(t, prefix=False) for t in self.terms), self.ops)


def parse(text: str) -> Query:
    """Balanced `"..."` is a phrase, an unmatched quote a separator, upper-case AND/OR/NOT between
    two terms an operator. A term with no character the tokenizer keeps is dropped, so it can never
    turn into an empty phrase that matches nothing."""
    text = text[:_MAX_CHARS]
    terms: list[Term] = []
    ops: list[Op | None] = []
    pending: Op | None = None
    for unit in _UNITS.finditer(text):
        phrase, word = unit.group(1), unit.group(2)
        if word is not None and word in _OPERATORS:
            pending = _OPERATORS[word] if terms else None
            continue
        # SQLite ends MATCH and LIKE at a NUL. Remove it inside the term, after recognizing
        # operators, so a split word stays whole and O<NUL>R cannot introduce a disjunction.
        literal = (phrase if phrase is not None else word).replace("\x00", "")
        term = Term(literal, quoted=True) if phrase is not None else _word(literal)
        if not any(map(_token_char, term.text)):
            continue
        if terms:
            ops.append(pending)
        terms.append(term)
        pending = None
    return Query(tuple(terms), tuple(ops))


def _word(word: str) -> Term:
    stem = word.rstrip("*")
    # Discovery may parse the rendered terms again when relaxing a query.
    return Term(stem, quoted=word in _OPERATORS, prefix=stem != word)
