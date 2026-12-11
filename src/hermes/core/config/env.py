"""``.env``: one grammar for reading and writing secrets.

The grammar is python-dotenv's (what users and older Hermes wrote): ``[export ]NAME=value``,
``#`` comments, single- or double-quoted values that may span lines, unquoted values that end at
`` #``. The last assignment of a name wins.

``${NAME}`` and ``${NAME:-default}`` expand in unquoted and double-quoted values, never in
single-quoted ones; the writer single-quotes any value holding ``$``, so a written value always
reads back as written (ENV-ROUNDTRIP). An edit replaces only the assignment it changes: every
other byte of the file stays.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Characters no .env value can hold: line breaks end the assignment (python-dotenv and
# str.splitlines readers split on NEL/LS/PS too) and os.environ cannot hold NUL.
UNWRITABLE = re.compile("[\r\n\x00\x85  ]")

_WS = r"[^\S\r\n]*"
_ASSIGNMENT = re.compile(
    rf"""(?P<lead>\s*)
         (?:export[^\S\r\n]+)?
         (?:'(?P<qkey>[^']+)'|(?P<key>[^=\#\s]+))
         {_WS}
         (?:(?P<eq>={_WS})
            (?:'(?P<single>(?:\\.|[^'\\])*)'
              |"(?P<double>(?:\\.|[^"\\])*)"
              |(?P<bare>(?!['"])[^\r\n]*))
         )?
         (?:{_WS}\#[^\r\n]*)?{_WS}(?:\r\n|\n|\r|$)""",
    re.VERBOSE | re.DOTALL)
_SKIP = re.compile(r"\s*(?:#[^\r\n]*)?(?:\r\n|\n|\r|$)|[^\r\n]*(?:\r\n|\n|\r)?")
_SINGLE_ESCAPES = re.compile(r"\\[\\']")
_DOUBLE_ESCAPES = re.compile(r"\\[\\'\"abfnrtv]")
_DOUBLE_DECODE = {"\\\\": "\\", "\\'": "'", '\\"': '"', "\\a": "\a", "\\b": "\b", "\\f": "\f",
                  "\\n": "\n", "\\r": "\r", "\\t": "\t", "\\v": "\v"}
_VARIABLE = re.compile(r"\$\{(?P<name>[^}:]*)(?::-(?P<default>[^}]*))?\}")


@dataclass(frozen=True, slots=True)
class Assignment:
    name: str
    value: str | None  # None: a bare ``NAME`` line with no ``=``
    literal: bool  # single-quoted: never expanded
    start: int  # span of the whole assignment in the text, line break included
    end: int


def _tokenize(text: str) -> list[Assignment]:
    out: list[Assignment] = []
    pos = 0
    while pos < len(text):
        match = _ASSIGNMENT.match(text, pos)
        if match is None or match.end() == pos or not (match["key"] or match["qkey"]):
            skip = _SKIP.match(text, pos)
            pos = skip.end() if skip and skip.end() > pos else len(text)
            continue
        name = match["qkey"] or match["key"]
        if match["eq"] is None:
            value, literal = None, False
        elif match["single"] is not None:
            value, literal = _SINGLE_ESCAPES.sub(lambda m: m[0][1], match["single"]), True
        elif match["double"] is not None:
            value, literal = _DOUBLE_ESCAPES.sub(lambda m: _DOUBLE_DECODE[m[0]], match["double"]), False
        else:
            bare = match["bare"]
            # `KEY= # note` is empty; `KEY=#x` is "#x"; a ` #` later starts a comment.
            if len(match["eq"]) > 1 and bare.startswith("#"):
                bare = ""
            value, literal = re.sub(r"\s+#.*", "", bare).rstrip(), False
        out.append(Assignment(name, value, literal, match.start() + len(match["lead"]), match.end()))
        pos = match.end()
    return out


def decode(raw: bytes) -> str:
    """The text of ``.env`` bytes: a BOM picks the codec, else UTF-8, else Latin-1; NULs dropped."""
    for bom, codec in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if raw.startswith(bom):
            text = raw[len(bom):].decode(codec, "replace")
            break
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1")
    return text.replace("\x00", "")


def quote(value: str) -> str:
    """How the writer spells ``value``: bare when nothing in it is special, double quotes for
    spaces, ``#`` and quotes (as older Hermes wrote, and shells read), single quotes when it holds
    ``$`` so it is never expanded."""
    if UNWRITABLE.search(value):
        raise ValueError("a .env value cannot hold a line break or NUL")
    if "$" in value:
        return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    if value and not any(c in value for c in "#'\"") and not any(c.isspace() for c in value):
        return value
    if not value:
        return ""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class EnvFile:
    """A ``.env`` text and the assignments it holds. Names compare case-insensitively when
    ``fold_case`` (Windows environments do)."""

    def __init__(self, text: str = "", *, fold_case: bool = False) -> None:
        self.text = text
        self._fold = fold_case
        self._assignments = _tokenize(text)

    @classmethod
    def parse(cls, raw: bytes, *, fold_case: bool = False) -> EnvFile:
        return cls(decode(raw), fold_case=fold_case)

    @property
    def assignments(self) -> tuple[Assignment, ...]:
        """Every assignment in file order, duplicates and bare names included."""
        return tuple(self._assignments)

    def _key(self, name: str) -> str:
        return name.upper() if self._fold else name

    @property
    def raw(self) -> dict[str, str]:
        """Each name's last value as written, ``${..}`` unexpanded; bare names omitted."""
        out: dict[str, str] = {}
        for a in self._assignments:
            if a.value is not None:
                out[a.name] = a.value
        return out

    def get(self, name: str) -> str | None:
        last = next((a for a in reversed(self._assignments)
                     if a.value is not None and self._key(a.name) == self._key(name)), None)
        return None if last is None else last.value

    def resolve(self, env: Mapping[str, str]) -> dict[str, str]:
        """Every name's value with ``${NAME}`` / ``${NAME:-default}`` expanded; a name the file
        set earlier wins over ``env`` (python-dotenv's override)."""
        out: dict[str, str] = {}

        def lookup(match: re.Match[str]) -> str:
            name, default = match["name"], match["default"]
            found = out.get(name, env.get(name))
            return found if found is not None else (default or "")

        for a in self._assignments:
            if a.value is not None:
                out[a.name] = a.value if a.literal else _VARIABLE.sub(lookup, a.value)
        return out

    def set(self, name: str, value: str) -> None:
        """Make ``name`` read back as ``value``: its last assignment is replaced in place, or a
        line is appended. Earlier duplicates stay (later lines may expand them)."""
        if not NAME.fullmatch(name):
            raise ValueError(f"Invalid environment variable name: {name!r}")
        line = f"{name}={quote(_clean(name, value))}"
        matches = [a for a in self._assignments if self._key(a.name) == self._key(name)]
        text = self.text
        if matches:
            last = matches[-1]
            tail = text[last.start:last.end]
            ending = tail[len(tail.rstrip("\r\n")):] if tail.endswith(("\n", "\r")) else ""
            text = text[:last.start] + line + ending + text[last.end:]
        else:
            newline = "\r\n" if "\r\n" in text and "\n" not in text.replace("\r\n", "") else "\n"
            if text and not text.endswith(("\n", "\r")):
                text += newline
            text += line + newline
        self._replace(text)

    def delete(self, name: str) -> bool:
        """Remove every assignment of ``name`` (whole multi-line values included)."""
        matches = [a for a in self._assignments if self._key(a.name) == self._key(name)]
        if not matches:
            return False
        text = self.text
        for a in reversed(matches):
            line = text.rfind("\n", 0, a.start) + 1
            start = line if not text[line:a.start].strip() else a.start
            text = text[:start] + text[a.end:]
        self._replace(text)
        return True

    def render(self) -> bytes:
        return self.text.encode("utf-8")

    def _replace(self, text: str) -> None:
        self.text = text
        self._assignments = _tokenize(text)


_CREDENTIAL_SUFFIXES: Final = ("_API_KEY", "_TOKEN", "_SECRET", "_KEY")


def _clean(name: str, value: str) -> str:
    """What a write stores (`main` 0368a44b60): a credential loses every C0 control and DEL (a key
    pasted with a NUL, a tab or a newline inside it); any other value loses only CR and LF."""
    if name.upper().endswith(_CREDENTIAL_SUFFIXES):
        return "".join(ch for ch in value if ord(ch) >= 32 and ord(ch) != 127)
    return value.replace("\n", "").replace("\r", "")

