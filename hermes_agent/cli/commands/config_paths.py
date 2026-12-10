"""`hermes config path` and `hermes config env-path`: where the profile's settings live."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes_agent.cli.context import Context


def config_path(ctx: Context) -> int:
    print(ctx.home.path / "config.yaml")
    return 0


def env_path(ctx: Context) -> int:
    print(ctx.home.path / ".env")
    return 0
