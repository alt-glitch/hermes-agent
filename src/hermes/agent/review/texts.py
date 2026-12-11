"""The review's wording (`texts.json`): `main`'s prompts and refusals verbatim, and the English of
the `display.review.*` locale keys its notices use."""
from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any


@cache
def _all() -> dict[str, Any]:
    return json.loads(resources.files("hermes.agent.review").joinpath("texts.json").read_text(encoding="utf-8"))


def text(*path: str) -> str:
    node: Any = _all()
    for key in path:
        node = node[key]
    return str(node)


def english(key: str) -> str | None:
    """The English of a `display.review.*` locale key, None for any other key."""
    return _all()["words"].get(key)
