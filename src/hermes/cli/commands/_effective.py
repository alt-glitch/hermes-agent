"""The profile's effective config as a display command reads it: the launch environment with the
profile's `.env` over it resolves `${VAR}`, and `--ignore-user-config` leaves only the defaults.
Nothing is written: no migration, no lock, no backup."""

from __future__ import annotations

from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.store import Config


def secrets(ctx: Context) -> dict[str, str]:
    """The launch environment with the profile's `.env` over it."""
    from hermes.core.config.env import EnvFile

    try:
        dotenv = EnvFile.parse((ctx.home.path / ".env").read_bytes()).resolve(ctx.environ)
    except (FileNotFoundError, NotADirectoryError):
        dotenv = {}
    return {**ctx.environ, **dotenv}


def config(ctx: Context, what: str, seen: dict[str, str] | None = None) -> Config:
    """*what* names the command in the refusal for a config.yaml that does not parse."""
    from hermes.core.config.layers import effective
    from hermes.core.config.store import Config, ConfigStore, Unreadable

    lookup = (seen if seen is not None else secrets(ctx)).get
    if ctx.ignores_user_config:
        return Config(effective({}, lookup=lookup), {})
    try:
        return ConfigStore(ctx.home.path).load(lookup=lookup)
    except Unreadable:
        raise NotBuilt(f"{what} (with an unreadable config.yaml)") from None
