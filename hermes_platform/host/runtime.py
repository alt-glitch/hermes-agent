"""WSL, container and Termux predicates: `hermes_core.platform`'s, under their old import path."""

from __future__ import annotations

import os
from collections.abc import Mapping

from hermes_core.platform import container_in, is_container, is_termux, is_wsl

__all__ = ["is_container", "is_container_in", "is_termux", "is_wsl"]


def is_container_in(environ: Mapping[str, str]) -> bool:
    """`is_container()` with *environ* in place of `os.environ` for its one variable marker, uncached."""
    return container_in(environ)


def _detect_container(environ: Mapping[str, str] | None = None) -> bool:
    """`hermes_constants._detect_container` delegates here: an uncached `is_container()`."""
    return container_in(os.environ if environ is None else environ)
