"""The config schema: what each key is, what it defaults to, how text becomes its value, and
which values are secrets that live in ``.env`` instead of ``config.yaml``.

The data is ``table.TABLE``; this module indexes it once on first use and answers questions
about paths. A path is a tuple of keys; list positions are decimal strings.
"""

from __future__ import annotations

import enum
import math
import re
from dataclasses import dataclass, replace
from functools import cache
from typing import Any

CONFIG_VERSION = 57


class Kind(enum.Enum):
    TEXT = "text"  # opaque text (ids, keys, URLs): a number-looking value keeps its spelling
    STR = "str"  # a string setting; YAML's reading of a hand-written value stands
    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    LIST = "list"
    MAP = "map"
    ANY = "any"  # no declared type: the YAML reading stands, `config set` guesses losslessly


@dataclass(frozen=True, slots=True)
class Field:
    path: tuple[str, ...]
    default: Any
    kind: Kind
    secret: bool = False
    seed: bool = True  # False: the runtime reads the key but the defaults do not hold it
    doc: str = ""
    nullable: bool = False  # null (and false) in the file mean "off": the typed view keeps None


def _kind_of(value: Any) -> Kind:
    if isinstance(value, bool):
        return Kind.BOOL
    for py, kind in ((int, Kind.INT), (float, Kind.FLOAT), (str, Kind.STR),
                     (list, Kind.LIST), (dict, Kind.MAP)):
        if isinstance(value, py):
            return kind
    return Kind.ANY


def F(default: Any, doc: str = "", *, kind: Kind | None = None, secret: bool = False,
      seed: bool = True, nullable: bool = False) -> Field:
    """A table leaf; the index fills in its path."""
    return Field((), default, kind or _kind_of(default), secret, seed, doc, nullable)


@cache
def _index() -> dict[tuple[str, ...], Field]:
    from hermes.core.config.table import TABLE, UNSEEDED

    index: dict[tuple[str, ...], Field] = {}

    def walk(node: dict, base: tuple[str, ...]) -> None:
        for key, value in node.items():
            path = (*base, key)
            if isinstance(value, Field):
                index[path] = replace(value, path=path)
            else:
                walk(value, path)

    walk(TABLE, ())
    for dotted, leaf in UNSEEDED.items():
        path = tuple(dotted.split("."))
        index[path] = replace(leaf, path=path, seed=False)
    return index


@cache
def _sections() -> frozenset[tuple[str, ...]]:
    return frozenset(p[:i] for p in _index() for i in range(1, len(p)))


def field(path: tuple[str, ...]) -> Field | None:
    return _index().get(path)


# Leaf names that hold opaque text wherever they appear in user-named blocks the table cannot
# enumerate (``custom_providers[i].api_key``, ``providers.<name>.base_url``).
_TEXT_LEAVES = frozenset({"base_url", "model", "provider", "key_env", "api_mode"})


def kind(path: tuple[str, ...]) -> Kind:
    """The declared kind of ``path``; outside the table, credential and endpoint leaf names are
    ``TEXT`` and everything else ``ANY``."""
    f = field(path)
    if f is not None:
        return f.kind
    leaf = path[-1].lower().replace("-", "_") if path else ""
    return Kind.TEXT if leaf in _TEXT_LEAVES or leaf in SECRET_LEAVES else Kind.ANY


def fields() -> tuple[Field, ...]:
    return tuple(_index().values())


def is_section(path: tuple[str, ...]) -> bool:
    """A mapping the schema enumerates (its children are fields or deeper sections)."""
    return path in _sections()


def _copy(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value


@cache
def _defaults_template() -> dict:
    tree: dict = {}
    for f in _index().values():
        if not f.seed:
            continue
        node = tree
        for key in f.path[:-1]:
            node = node.setdefault(key, {})
        node[f.path[-1]] = f.default
    tree["_config_version"] = CONFIG_VERSION
    return tree


def defaults() -> dict:
    """A fresh, caller-owned tree of every seeded default plus ``_config_version``."""
    return _copy(_defaults_template())


# --- secrets ---------------------------------------------------------------------------------

# Leaf names whose value is a credential wherever they appear under a credential-bearing block.
SECRET_LEAVES = frozenset({
    "api_key", "token", "access_token", "refresh_token", "secret", "client_secret",
    "password", "private_key", "bearer"})
# Blocks whose children are user-named and may carry their own credential leaves.
_SECRET_PATTERNS: tuple[tuple[str, ...], ...] = (
    ("model", "api_key"),
    ("providers", "*", "api_key"),
    ("custom_providers", "*", "api_key"),
    ("fallback_providers", "*", "api_key"),
    ("fallback_model", "api_key"),
    ("platforms", "*", "token"),
    ("platforms", "*", "api_key"),
    ("platforms", "*", "extra", "+"),
)


def _match(pattern: tuple[str, ...], path: tuple[str, ...]) -> bool:
    if len(pattern) != len(path):
        return False
    for want, got in zip(pattern, path, strict=True):
        if want == "+":
            if got.lower().replace("-", "_") not in SECRET_LEAVES:
                return False
        elif want not in ("*", got):
            return False
    return True


def is_secret(path: tuple[str, ...]) -> bool:
    """Whether a literal value at ``path`` must be stored in ``.env`` and referenced as ``${NAME}``."""
    known = field(path)
    if known is not None:
        return known.secret
    return any(_match(p, path) for p in _SECRET_PATTERNS)


_SLUG = re.compile(r"[^A-Z0-9]+")


def _digest(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8].upper()


def secret_env_name(path: tuple[str, ...]) -> str:
    """The deterministic ``.env`` name for a secret path that has no established name.

    The hash of the exact path keeps paths whose slugs coincide (``a.b-c`` / ``a.b_c``) apart.
    """
    slug = _SLUG.sub("_", "_".join(path).upper()).strip("_")
    return f"HERMES_SECRET_{slug}_{_digest('.'.join(path))}"


# --- text to value (`hermes config set`) ------------------------------------------------------

_WORDS: dict[str, Any] = {
    "true": True, "yes": True, "on": True, "false": False, "no": False, "off": False,
    "null": None, "none": None, "~": None}
_CANON_INT = re.compile(r"0|-?[1-9][0-9]*")
_DEC_INT = re.compile(r"[-+]?[0-9][0-9_]*")


def guess_scalar(text: str) -> Any:
    """The value a bare word means when no schema type says otherwise: booleans and null by
    word, numbers only when the text is their canonical spelling, everything else the text.

    ``0012345``, ``1e3``, ``0x1F`` and ``1_000`` stay strings: turning them into numbers would
    lose what the user typed.
    """
    stripped = text.strip()
    lower = stripped.lower()
    if lower in _WORDS:
        return _WORDS[lower]
    if _CANON_INT.fullmatch(stripped):
        return int(stripped)
    try:
        value = float(stripped)
    except ValueError:
        return text
    return value if math.isfinite(value) and repr(value) == stripped else text


# String settings whose documented values still include the YAML booleans (true -> full).
_BOOL_WORD_STR = frozenset({("updates", "pre_update_backup")})


def parse_value(path: tuple[str, ...], text: str) -> Any:
    """What ``hermes config set <path> <text>`` stores, typed by the schema.

    Text kinds store the text as typed; numbers and booleans parse by their kind; a key the
    schema does not type gets :func:`guess_scalar`. Structured literals (lists, mappings) are
    the caller's to parse, since the YAML reader lives above this module.
    """
    declared = kind(path)
    if declared in (Kind.TEXT, Kind.STR):
        word = text.strip().lower()
        if path in _BOOL_WORD_STR and word in ("true", "false"):
            return word == "true"
        return text
    if declared is Kind.BOOL:
        stripped = text.strip()
        if len(stripped) >= 2 and stripped[0] == stripped[-1] and stripped[0] in "'\"":
            stripped = stripped[1:-1].strip()  # a shell-quoted YAML word, '"true"'
        word = _WORDS.get(stripped.lower(), text)
        return word if isinstance(word, bool) else guess_scalar(text)
    if declared in (Kind.INT, Kind.FLOAT):
        number = parse_number(text, declared)
        return number if number is not None else guess_scalar(text)
    return guess_scalar(text)


def parse_number(text: str, kind: Kind) -> int | float | None:
    """A numeric field's value from text, or None when the text is not a number."""
    stripped = text.strip()
    if _DEC_INT.fullmatch(stripped):
        return int(stripped)
    try:
        value = float(stripped)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    if kind is Kind.INT and value.is_integer():
        return int(value)
    return value
