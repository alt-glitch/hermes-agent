"""Deliberately broken variants of the backends, one per conformance property, chosen with
`HERMES_CONFORMANCE_BREAK=<name>`. Each must make its property's tests fail on every backend."""
from __future__ import annotations

import os

import pytest

VARIANTS: dict[str, str] = {}


def apply(monkeypatch: pytest.MonkeyPatch) -> None:
    name = os.environ.get("HERMES_CONFORMANCE_BREAK", "")
    if not name:
        return
    if name not in VARIANTS:
        raise KeyError(f"no broken variant {name!r}; known: {sorted(VARIANTS)}")
