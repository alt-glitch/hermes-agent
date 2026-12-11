"""Shared by both route probes: name where a credential came from without ever printing it.

`names(value, environ, homes)`: every environment variable and every `auth.json` (and Nous shared
store) path whose value equals *value*. Only names leave the probe."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


def _walk(value: Any, path: str):
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _walk(inner, f"{path}.{key}")
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            label = inner.get("id") if isinstance(inner, dict) and inner.get("id") else index
            yield from _walk(inner, f"{path}[{label}]")
    elif isinstance(value, str):
        yield path, value


def names(value: Any, environ: dict[str, str], homes: list[Path]) -> list[str]:
    if not isinstance(value, str) or not value.strip():
        return []
    found = sorted(f"env:{k}" for k, v in environ.items() if v == value and not k.startswith("_"))
    for home in homes:
        for name in ("auth.json", "shared/nous_auth.json", ".copilot_jwt.json"):
            try:
                document = json.loads((home / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            tag = "root" if home == homes[-1] and len(homes) > 1 else "home"
            found += [f"{tag}:{name}{path}" for path, text in _walk(document, "") if text == value]
    return found or ["(a value found in no file or variable)"]


def homes_of(home: str) -> list[Path]:
    path = Path(home)
    return [path, path.parent.parent] if path.parent.name == "profiles" else [path]


def scrub(text: str) -> str:
    import re

    line = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    line = re.sub(r"/[^\s'\"]+", "<path>", line)
    line = re.sub(r"REDACTED_[A-Za-z0-9_]+", "<redacted>", line)
    return line[:160]


def emit(record: dict[str, Any]) -> None:  # one line per route
    print("ROUTE " + json.dumps(record, sort_keys=True), flush=True)


ENVIRON = os.environ
