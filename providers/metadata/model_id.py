"""Model ids parsed once into tokens, and context tables matched on token boundaries.

A model id is free text: ``anthropic/claude-opus-4.6``, ``claude-opus-4-6-20260101``,
``Qwen/Qwen3.5-397B-A17B``, ``gemma4:31b-cloud``, ``x-ai/grok-4:nitro``. ``ModelId.parse`` lowercases
it and splits it into tokens, runs of letters and runs of digits, each remembering the boundary before
it: soft (``-``, ``.``, ``_``, ``@``, a letter/digit change), a path ``/`` or a variant ``:``. Soft
boundaries are interchangeable, so ``claude-opus-4.6`` is ``claude-opus-4-6`` and ``gemma4`` is
``gemma-4``. A trailing date (``-YYYYMMDD``, ``-MMDD``, ``-YYYY-MM-DD``) is metadata, not version.

A table key matches an id when the key's tokens occur in the id as one contiguous run with the same
boundaries. Only the first key token may end a longer letter run (``gpt`` in ``chatgpt``, ``llama`` in
``codellama``), and a one-word family key may also begin one (``kimi`` in ``kimik3``); every later
token must be equal, so ``glm-5.2`` never answers ``glm-5`` and ``grok-4.20`` never matches the date
of ``grok-4-20260101``. A match in the bare name beats one found only in the vendor (``deepseek`` in
``deepseek-ai/solar-pro``); then the key naming the most of the model wins, counting its name tokens and
not its own vendor (``glm-5.3`` beats ``zai-org/glm-5`` for ``zai-org/glm-5.3``), then the most tokens,
the longest spelling and table order. Keys are lowercased when a table is built, never at lookup.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Mapping
from dataclasses import dataclass

Token = tuple[str, str]  # (boundary before it: "" start, "~" glued, "-" soft, "/" path, ":" variant; text)

_PIECE_RE = re.compile(r"[a-z]+|[0-9]+|[^a-z0-9]+")
_DATE_RE = re.compile(
    r"[-_.@]((?:19|20)\d{6}|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])"
    r"|(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]))$")
_SOFT = frozenset({"~", "-"})
# Families whose generation digit is part of the name: ``solar-mini4`` is a new model, not a version of
# ``solar-mini``. Their keys end on a real separator, and an alphabetic key end is not followed by a
# short generation number (``solar-mini-4``); a key spelled with a trailing ``-`` is the lineup's
# default for bare names that continue with a letter (``solar-pro``).
_GENERATION_IN_NAME = frozenset({"solar"})


def _tokens(text: str) -> tuple[Token, ...]:
    out: list[Token] = []
    boundary = ""
    for piece in _PIECE_RE.findall(text):
        if piece[0].isalnum():
            out.append((boundary if boundary or not out else "~", piece))
            boundary = ""
        elif out:
            boundary = ":" if ":" in piece else "/" if "/" in piece else "-"
    return tuple(out)


@dataclass(frozen=True, slots=True)
class ModelId:
    """One model id, parsed: what every lookup takes instead of the raw string."""

    text: str  # lowercased, stripped
    vendor: str  # "" or everything before the last "/" (``anthropic``, ``accounts/fireworks/models``)
    name: str  # the bare name without vendor, date or variant
    date: str  # "" or the trailing date
    variant: str  # "" or what follows the first ":" of the bare name (``nitro``, ``free``, ``31b-cloud``)
    tokens: tuple[Token, ...]  # the whole id without the date
    name_tokens: tuple[Token, ...]
    vendor_size: int  # how many of ``tokens`` belong to the vendor

    @classmethod
    def parse(cls, raw: str) -> ModelId:
        text = str(raw or "").strip().lower()
        head, sep, variant = text.partition(":")
        vendor, _, bare = head.rpartition("/")
        date_match = _DATE_RE.search(bare)
        name = bare[: date_match.start()] if date_match else bare
        rebuilt = (f"{vendor}/{name}" if vendor else name) + (f":{variant}" if sep else "")
        return cls(text, vendor, name, date_match.group(1) if date_match else "", variant,
                   _tokens(rebuilt), _tokens(name), len(_tokens(vendor)))

    @property
    def version(self) -> tuple[int, ...]:
        """The digit tokens of the bare name: ``glm-5.2`` -> (5, 2); the date is not a version."""
        return tuple(int(text) for _, text in self.name_tokens if text.isdigit())


@dataclass(frozen=True, slots=True)
class _Key:
    spelling: str
    value: int
    tokens: tuple[Token, ...]
    lineup_default: bool
    name_size: int  # tokens after the key's own vendor (``zai-org/glm-5``: 2)


def _boundary_equal(key_boundary: str, probe_boundary: str) -> bool:
    return key_boundary == probe_boundary or (key_boundary in _SOFT and probe_boundary in _SOFT)


def _generation_end_ok(key: _Key, probe: tuple[Token, ...], end: int) -> bool:
    if end >= len(probe):
        return True
    boundary, text = probe[end]
    if key.tokens[-1][1].isdigit():
        return boundary != "~"
    return not (text.isdigit() and (boundary == "~" or len(text) <= 2))


def _word_matches(first: str, text: str, alone: bool) -> bool:
    if text == first:
        return True
    if not (first.isalpha() and text.isalpha()):
        return False
    return text.endswith(first) or (alone and text.startswith(first))


_IN_VENDOR, _IN_NAME = 1, 2  # where a key matches an id (0: it does not)


def _occurs(key: _Key, probe: ModelId) -> int:
    if key.lineup_default:
        name, size = probe.name_tokens, len(key.tokens)
        return _IN_NAME if len(name) > size and name[:size] == key.tokens and name[size][1].isalpha() else 0
    tokens, want = probe.tokens, key.tokens
    first, alone = want[0][1], len(want) == 1
    scoped = key.name_size < len(want)
    best = 0
    for start in range(len(tokens) - len(want) + 1):
        if not _word_matches(first, tokens[start][1], alone):
            continue
        end = start + len(want)
        if not all(_boundary_equal(want[j][0], tokens[start + j][0]) and want[j][1] == tokens[start + j][1]
                   for j in range(1, len(want))):
            continue
        if first in _GENERATION_IN_NAME and not _generation_end_ok(key, tokens, end):
            continue
        if scoped or start >= probe.vendor_size:
            return _IN_NAME
        best = _IN_VENDOR
    return best


@dataclass(frozen=True, slots=True)
class ContextTable:
    """A model -> context-window table, keys lowercased and tokenized once, most specific first."""

    keys: tuple[_Key, ...]

    @classmethod
    def of(cls, mapping: Mapping[str, int]) -> ContextTable:
        return _compiled(tuple(mapping.items()))

    def _graded(self, model: str | ModelId) -> list[tuple[int, _Key]]:
        probe = model if isinstance(model, ModelId) else ModelId.parse(model)
        graded = [(grade, key) for key in self.keys if key.tokens and (grade := _occurs(key, probe))]
        return sorted(graded, key=lambda pair: -pair[0])  # stable: specificity order within a grade

    def matches(self, model: str | ModelId) -> list[tuple[str, int]]:
        """Every key that matches *model*, best first."""
        return [(key.spelling, key.value) for _, key in self._graded(model)]

    def lookup(self, model: str | ModelId) -> tuple[str, int] | None:
        """The best ``(key, window)`` for *model*, or None."""
        graded = self._graded(model)
        return (graded[0][1].spelling, graded[0][1].value) if graded else None


@functools.lru_cache(maxsize=16)
def _compiled(items: tuple[tuple[str, int], ...]) -> ContextTable:
    keys = []
    for order, (raw, value) in enumerate(items):
        spelling = str(raw).strip().lower()
        tokens = _tokens(spelling)
        vendor = max((i for i, (boundary, _) in enumerate(tokens) if boundary == "/"), default=0)
        keys.append((order, _Key(spelling, value, tokens, spelling.endswith("-"), len(tokens) - vendor)))
    keys.sort(key=lambda pair: (-pair[1].name_size, -len(pair[1].tokens), -len(pair[1].spelling), pair[0]))
    return ContextTable(tuple(key for _, key in keys))


def longest_key_match(table: Mapping[str, int], model: str) -> tuple[str, int] | None:
    """``(key, window)`` of the most specific key of *table* matching *model* on token boundaries."""
    return ContextTable.of(table).lookup(model)
