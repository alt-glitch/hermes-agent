"""A section of `config.yaml` as a typed, frozen value: the runtime under the generated `views`.

`views.py` declares one class per section of the schema (generated from `table.TABLE` by
`scripts/core/config_views.py`; a test keeps it equal to the generator's output). This module
turns the effective tree into those classes, one rule for every field:

- a value of the field's kind is taken (copied: a view never shares a list or a mapping with
  its `Config`); a number written as its canonical text is the number, a YAML word where a boolean
  goes is the boolean, a number where text goes is its text;
- null, or no key, is the field's default; for a field the schema marks `nullable` (null means
  "off" there), null and `false` are `None`;
- anything else is a `Problem` on the view's `problems` and the field takes its default: the
  user's wrong value never crashes a reader and is said once, where the view is parsed;
- a key the schema does not know is kept in `unknown`, opaque, for writing back; no reader gets it
  as an attribute;
- a secret field (`model.api_key`) is a `Secret`.

`Section.parse(tree)` parses one section's mapping; `Config.view(cls)` finds the section's mapping
in the effective tree by `cls.PATH` and caches the result on the `Config`.
"""

from collections.abc import Mapping
from functools import cache
from typing import TYPE_CHECKING, ClassVar, Final, NoReturn, Self, assert_never

from hermes.core.config import schema
from hermes.core.json import JsonObject, JsonValue, NotJson, to_json
from hermes.core.secret import Secret

if TYPE_CHECKING:
    from hermes.core.config.schema import Field

__all__ = ["Problem", "Section"]

_WORDS: Final = {"true": True, "yes": True, "on": True, "false": False, "no": False, "off": False}


class Problem:
    """A value in the file that is not of its field's kind; the default was used instead."""

    __slots__ = ("found", "kind", "path")
    path: str
    kind: str
    found: str

    def __init__(self, path: tuple[str, ...], kind: schema.Kind, found: object) -> None:
        object.__setattr__(self, "path", ".".join(path))
        object.__setattr__(self, "kind", kind.value)
        object.__setattr__(self, "found", type(found).__name__)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("Problem is immutable")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Problem) and (self.path, self.kind, self.found) == (other.path, other.kind,
                                                                                     other.found)

    def __hash__(self) -> int:
        return hash((self.path, self.kind, self.found))

    def __repr__(self) -> str:
        return f"Problem({self.path!r}: expected {self.kind}, found {self.found})"

    def __str__(self) -> str:
        return f"config.yaml: {self.path} should be {self.kind}, found {self.found}; using the default"


class _Bad:
    """The parse of one value failed."""


_BAD: Final = _Bad()


class Section:
    """One section of the config. Subclasses are generated; they add `__slots__`, `PATH` and `FIELDS`."""

    __slots__ = ("problems", "unknown")
    PATH: ClassVar[tuple[str, ...]] = ()
    # (attribute, key in the file, child section class or None), in the schema's order.
    FIELDS: ClassVar[tuple[tuple[str, str, type[Section] | None], ...]] = ()
    problems: tuple[Problem, ...]
    unknown: JsonObject

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError(f"{type(self).__name__} is a read-only view of config.yaml")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(f"{type(self).__name__} is a read-only view of config.yaml")

    @classmethod
    def of(cls, config: object) -> Self:
        """This section read from a whole config tree (the effective `Mapping` a caller holds, or
        the file's own): its `PATH` is walked, a missing or non-mapping step reads as absent. For a
        `Config`, `Config.view(cls)` caches the same."""
        tree = config
        for key in cls.PATH:
            tree = tree.get(key) if isinstance(tree, Mapping) else None
        return cls.parse(tree)

    @classmethod
    def parse(cls, tree: object) -> Self:
        """This section from its mapping in the effective tree (None or absent: every default)."""
        view = object.__new__(cls)
        problems: list[Problem] = []
        source = _as_mapping(tree, cls.PATH, problems)
        known = {key for _attr, key, _child in cls.FIELDS}
        for attr, key, child in cls.FIELDS:
            present = key in source
            if child is not None:
                value: object = child.parse(source.get(key) if present else None)
                problems.extend(value.problems if isinstance(value, Section) else ())
            else:
                value = _value(_field((*cls.PATH, key)), source.get(key), present, problems)
            object.__setattr__(view, attr, value)
        unknown: JsonObject = {}
        for key, value in source.items():
            if key not in known:
                unknown[str(key)] = _json(value)
        object.__setattr__(view, "unknown", unknown)
        object.__setattr__(view, "problems", tuple(problems))
        return view

    def to_tree(self) -> JsonObject:
        """The section as a mapping again: every field, then the unknown keys as they were. A secret
        is revealed here, since the tree is what a writer stores."""
        out: JsonObject = {}
        for attr, key, _child in self.FIELDS:
            value = getattr(self, attr)
            if isinstance(value, Section):
                out[key] = value.to_tree()
            elif isinstance(value, Secret):
                out[key] = value.reveal()
            elif isinstance(value, tuple):
                out[key] = list(value)
            else:
                out[key] = _json(value)
        for key, value in self.unknown.items():
            out[key] = _json(value)
        return out

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return all(getattr(self, a) == getattr(other, a) for a in (*(f[0] for f in self.FIELDS), "unknown"))

    def __repr__(self) -> str:
        shown = ", ".join(f"{attr}={getattr(self, attr)!r}" for attr, _key, _child in self.FIELDS)
        return f"{type(self).__name__}({shown})"


@cache
def _field(path: tuple[str, ...]) -> Field:
    found = schema.field(path)
    if found is None:  # the generated file and the table disagree: the generator's test fails first
        raise LookupError(f"config field {'.'.join(path)} is not in the schema")
    return found


def _as_mapping(tree: object, path: tuple[str, ...], problems: list[Problem]) -> Mapping[str, object]:
    if tree is None:
        return {}
    if isinstance(tree, Mapping):
        return tree
    if path == ("model",) and isinstance(tree, (str, int, float)) and not isinstance(tree, bool):
        return {"default": str(tree)}  # `model: <id>`, the short form
    problems.append(Problem(path, schema.Kind.MAP, tree))
    return {}


def _json(value: object) -> JsonValue:
    try:
        return to_json(value)
    except NotJson:
        return str(value)  # YAML's dates and the like: kept as their text


def _value(field: Field, raw: object, present: bool, problems: list[Problem]) -> object:
    if raw is None or (field.nullable and raw is False):
        if present and field.nullable:
            return None
        return _default(field)
    parsed = _parse(field.kind, raw)
    if isinstance(parsed, _Bad):
        problems.append(Problem(field.path, field.kind, raw))
        return _default(field)
    if field.secret:
        return Secret(parsed) if isinstance(parsed, str) else _default(field)
    return parsed


def _default(field: Field) -> object:
    value = field.default
    if field.secret:
        return Secret(value if isinstance(value, str) else "")
    if isinstance(value, list):
        return tuple(_json(v) for v in value)
    if isinstance(value, dict):
        return _json(value)
    return value


def _parse(kind: schema.Kind, raw: object) -> object:
    match kind:
        case schema.Kind.TEXT | schema.Kind.STR:
            if isinstance(raw, str):
                return raw
            if isinstance(raw, bool):
                return "true" if raw else "false"
            return str(raw) if isinstance(raw, (int, float)) else _BAD
        case schema.Kind.INT:
            if isinstance(raw, bool):
                return _BAD
            if isinstance(raw, int):
                return raw
            if isinstance(raw, float):
                return int(raw) if raw.is_integer() else _BAD
            number = schema.parse_number(raw, kind) if isinstance(raw, str) else None
            return number if isinstance(number, int) else _BAD
        case schema.Kind.FLOAT:
            if isinstance(raw, bool):
                return _BAD
            if isinstance(raw, (int, float)):
                return float(raw)
            number = schema.parse_number(raw, kind) if isinstance(raw, str) else None
            return float(number) if number is not None else _BAD
        case schema.Kind.BOOL:
            if isinstance(raw, bool):
                return raw
            if isinstance(raw, str):
                word = _WORDS.get(raw.strip().lower())
                return _BAD if word is None else word
            return bool(raw) if isinstance(raw, int) and raw in (0, 1) else _BAD
        case schema.Kind.LIST:
            return tuple(_json(v) for v in raw) if isinstance(raw, list) else _BAD
        case schema.Kind.MAP:
            return _json(raw) if isinstance(raw, Mapping) else _BAD
        case schema.Kind.ANY:
            return _json(raw)
        case _:
            assert_never(kind)
