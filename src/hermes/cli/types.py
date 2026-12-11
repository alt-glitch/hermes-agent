"""Value parsers for command arguments, named by the table's `Type` entries.

argparse prints an `ArgumentTypeError`'s message as given, and for a `ValueError` it names the
parser: "invalid validate_name value: 'X'". Those names and messages are what users read.
"""

from __future__ import annotations

import argparse
import re

_RESERVED_CHANNELS = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                                *(f"lpt{i}" for i in range(1, 10))})


def on_off(value: str) -> bool:
    """`cron --catch-up`: whether runs missed while the machine was off run once on return."""
    if value not in ("on", "off"):
        raise argparse.ArgumentTypeError("use 'on' (run missed runs once) or 'off' (skip them)")
    return value == "on"


def retention_days(value: str) -> int:
    """A retention window in days; a negative one would build a cutoff in the future."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("retention days must be >= 0 (0 disables that sweep)")
    return parsed


def keep_count(value: str) -> int:
    """How many backup archives to keep; a negative count would delete the newest ones."""
    if not value.isdecimal():
        raise argparse.ArgumentTypeError("must be a non-negative integer (0 keeps everything)")
    return int(value)


def validate_name(value: str) -> str:
    """An update channel name: lowercase words joined by single hyphens, at most 32 characters."""
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value, re.ASCII) is None or len(value) > 32 \
            or value in _RESERVED_CHANNELS:
        raise ValueError("Invalid channel name")
    return value
