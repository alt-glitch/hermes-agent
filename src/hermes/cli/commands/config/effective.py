"""The profile's effective config as a display command reads it: the launch environment with the
profile's `.env` over it resolves `${VAR}`, and `--ignore-user-config` leaves only the defaults.
Nothing is written: no migration, no lock, no backup."""

from typing import TYPE_CHECKING

from hermes import secrets as secret_sources
from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.core.profiles.ownership import Marker


def secrets(ctx: Context[object]) -> dict[str, str]:
    """The launch environment with the profile's `.env` over it."""
    return environment(ctx.home, ctx.environ)[0]


def environment(home: Home, environ: Mapping[str, str]) -> tuple[dict[str, str], Marker | None]:
    """Report the same ownership decision used to withhold a remote profile's keys."""
    from hermes.core.config.env import EnvFile
    from hermes.core.profiles.ownership import marker

    if owner := marker(home):
        return dict(environ), owner
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(environ)
    except (FileNotFoundError, NotADirectoryError):
        dotenv = {}
    return secret_sources.for_home(home.path, {**environ, **dotenv}), None


def config(ctx: Context[object], what: str, seen: dict[str, str] | None = None) -> Config:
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
