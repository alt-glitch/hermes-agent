"""`hermes config path` and `hermes config env-path`: where the profile's settings live."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context


def config_path(ctx: Context[object]) -> int:
    print(ctx.home.path / "config.yaml")
    return 0


def env_path(ctx: Context[object]) -> int:
    print(ctx.home.path / ".env")
    return 0
