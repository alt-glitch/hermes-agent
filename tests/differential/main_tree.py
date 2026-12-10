"""Where `main` is and how to run its `hermes`, for the CLI's differential tests.

`HERMES_MAIN` names `main`'s checkout. Its environment (interpreter, site-packages, runtime
tools) comes from `baseline.env` beside the checkout, as `b.sh` uses it. Tests that need `main`
carry `requires_main` and skip without it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

CHECKOUT = Path(os.environ["HERMES_MAIN"]) if os.environ.get("HERMES_MAIN") else None
requires_main = pytest.mark.skipif(CHECKOUT is None or not CHECKOUT.is_dir(), reason="HERMES_MAIN is not set")


def environment() -> dict[str, str]:
    """`baseline.env`: the variables `main`'s launcher sets."""
    assert CHECKOUT is not None
    lines = (CHECKOUT.parent / "baseline.env").read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


def venv() -> Path:
    """`main`'s virtualenv, from the site-packages entry of its PYTHONPATH."""
    site = next(p for p in environment()["PYTHONPATH"].split(":") if p.endswith("site-packages"))
    return Path(site).parents[2]


def hermes() -> Path:
    return venv() / "bin" / "hermes"


def launcher() -> Path:
    """`b.sh`: runs a command in `main`'s environment with `HERMES_HOME=$BENCH_HOME`."""
    assert CHECKOUT is not None
    return CHECKOUT.parent / "b.sh"
