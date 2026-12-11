"""The model-facing wording of delegation (`texts.json`, `main`'s text verbatim)."""
from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any


@cache
def _all() -> dict[str, Any]:
    return json.loads((Path(__file__).parent / "texts.json").read_text(encoding="utf-8"))


def text(*path: str) -> str:
    node: Any = _all()
    for key in path:
        node = node[key]
    return str(node)
