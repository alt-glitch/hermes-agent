"""Startup tips and composer placeholders: `tips.tNNN` and `tips.placeholder.pNN` in the catalog.

English decides how many exist (a partial translation falls back key by key), so the pool never
shrinks with the language."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.i18n import Strings


def _keys(strings: Strings, prefix: str, width: int) -> list[str]:
    from hermes.core.i18n import Strings as Catalog

    english = strings if strings.language == "en" else Catalog("en")  # one parse of the catalog, not two
    keys = []
    for index in range(1, 10_000):
        key = f"{prefix}{index:0{width}d}"
        if english.get(key) is None:
            break
        keys.append(key)
    return keys


def random_tip(strings: Strings, rng: random.Random | None = None) -> str:
    keys = _keys(strings, "tips.t", 3)
    return strings((rng or random).choice(keys)) if keys else ""


def random_placeholder(strings: Strings, rng: random.Random | None = None) -> str:
    keys = _keys(strings, "tips.placeholder.p", 2)
    return strings((rng or random).choice(keys)) if keys else ""
