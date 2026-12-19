"""`main`'s `hermes_cli.colors.color`: ANSI codes only on a terminal that wants them (no NO_COLOR, no TERM=dumb)."""

import sys
from collections.abc import Callable, Mapping

RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
RED, GREEN, YELLOW, MAGENTA, CYAN = "\033[31m", "\033[32m", "\033[33m", "\033[35m", "\033[36m"

type Paint = Callable[..., str]


def _plain(text: str, *codes: str) -> str:
    return text


def _ansi(text: str, *codes: str) -> str:
    return "".join(codes) + text + RESET


def painter(environ: Mapping[str, str]) -> Paint:
    if environ.get("NO_COLOR") is not None or environ.get("TERM") == "dumb" or not sys.stdout.isatty():
        return _plain
    return _ansi
