"""`hermes status`: what a turn would use and what is running, read without writing anything.

The Model and Provider lines are the route a turn resolves: `hermes.model.resolve` over the config
and the environment with the home's `.env` applied, read the way `Session.open` reads them, never
a resolver of its own (READ-SURFACE-DIVERGENCE). Nothing here opens a store, takes a lock, makes a
directory or refreshes a credential.

Lines that need parts not rebuilt yet raise `NotBuilt` for the whole form before anything prints:
`Providers:` (every provider with usable credentials: the model package's credential store),
`Gateway:`/`Web:`/`Platforms:` (the gateway), and `--full`/`--deep` (key and login rows).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.model import Route, RouteError


@dataclass(frozen=True, slots=True)
class TurnView:
    """What a turn started now would resolve: its route, or why resolving fails."""

    config: Config
    route: Route | None
    failure: RouteError | None


def turn_view(home: Home, environ: Mapping[str, str], *, ignore_user_config: bool = False) -> TurnView:
    """The route `Session.open` would resolve for *home*, by the same steps (`hermes.agent._open.setup`):
    the launch environment with the home's `.env` over it, the effective config (defaults only when
    user config is ignored), `model` and `agent` handed to `hermes.model.resolve`."""
    from hermes.core.config.env import EnvFile
    from hermes.core.config.layers import effective
    from hermes.core.config.store import Config, ConfigStore, Unreadable
    from hermes.model import AuthStore, RouteError, RouteRequest, resolve

    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(environ)
    except FileNotFoundError:
        dotenv = {}
    seen = {**environ, **dotenv}
    if ignore_user_config:
        config = Config(effective({}, lookup=seen.get), {})
    else:
        try:
            config = ConfigStore(home.path).load(lookup=seen.get)
        except Unreadable:
            raise NotBuilt("hermes status (with an unreadable config.yaml)") from None
    section: Any = config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    try:
        request = RouteRequest.from_section(section, dict(config.get("agent") or {}))
        return TurnView(config, resolve(request, seen, auth=AuthStore.at(home.path).read()), None)
    except RouteError as failure:
        return TurnView(config, None, failure)
    except ValueError:  # an unparsable provider or base_url: the turn fails with a traceback today
        raise NotBuilt("hermes status (with a model section the resolver refuses)") from None


def model_line(view: TurnView) -> str:
    if view.route is not None:
        return view.route.model
    section = view.config.get("model")
    name = (section.get("default") or section.get("name") or "") if isinstance(section, dict) else section
    return (name.strip() if isinstance(name, str) else "") or "(not set)"


def provider_line(view: TurnView) -> str:
    """The provider a turn would call. Only `custom` resolves in this build, and main labels it by its id."""
    from hermes.model import RouteProblem

    if view.route is not None:
        return view.route.provider
    assert view.failure is not None
    if view.failure.problem is RouteProblem.MISSING:  # a known provider short of a value: still that provider
        return "custom"
    raise NotBuilt("hermes status (a provider other than custom)")


def main(ctx: Context) -> int:
    if ctx.args.full or ctx.args.deep:
        raise NotBuilt("hermes status --full")  # API key and login rows: the model package's credential store
    view = turn_view(ctx.home, ctx.environ, ignore_user_config=ctx.ignores_user_config)
    provider_line(view)
    raise NotBuilt("hermes status (the Providers line: credential discovery)")
