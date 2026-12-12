"""Startup tips and composer placeholders: `tips.tNNN` and `tips.placeholder.pNN` in the catalog.

English decides how many exist (a partial translation falls back key by key), so the pool never
shrinks with the language."""

import random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.core.i18n import Strings


def random_tip(strings: Strings, rng: random.Random | None = None) -> str:
    return strings.random_tip(rng)


def random_placeholder(strings: Strings, rng: random.Random | None = None) -> str:
    return strings.random_numbered("tips.placeholder.p", 2, rng)
