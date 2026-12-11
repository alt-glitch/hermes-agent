"""The rewrite's routes for the home in HERMES_HOME, resolved as a turn resolves them: the main model
(`inventory`), then each entry of `fallback_chain`."""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _route_names import emit, homes_of, names, scrub


def record(role: str, route, home: str, environ) -> None:
    secret = route.api_key.value if route.api_key else ""
    emit(
        {
            "role": role,
            "provider": route.provider,
            "base_url": route.endpoint.url.rstrip("/"),
            "api_mode": str(route.api_mode),
            "model": route.model,
            "credential": names(secret, environ, homes_of(home)),
            "source": route.credential.source if route.credential else "",
            "error": "",
        }
    )


def main() -> None:
    home = os.environ["HERMES_HOME"]
    try:
        from hermes.core.config.env import EnvFile
        from hermes.core.config.store import ConfigStore
        from hermes.model import AuthStore, RouteError, fallback_chain, inventory, resolve

        base = dict(os.environ)
        try:
            dotenv = EnvFile.parse((Path(home) / ".env").read_bytes()).resolve(base)
        except FileNotFoundError:
            dotenv = {}
        environ = {**base, **dotenv}
        config = ConfigStore(Path(home)).load(lookup=environ.get)
        view = inventory(home, config.data, environ)
    except BaseException as error:
        emit({"role": "model", "error": type(error).__name__, "message": scrub(str(error))})
        return
    if view.route is None:
        emit({"role": "model", "error": "RouteError", "message": scrub(view.problem)})
    else:
        record("model", view.route, home, environ)
    snapshot = AuthStore.at(home).read()
    delegation = config.data.get("delegation") if isinstance(config.data.get("delegation"), dict) else {}
    if str(delegation.get("provider") or "").strip():
        from hermes.model import RouteRequest

        agent = config.data.get("agent") if isinstance(config.data.get("agent"), dict) else {}
        try:
            record(
                "delegation",
                resolve(RouteRequest.from_section(delegation, agent), environ, auth=snapshot),
                home,
                environ,
            )
        except (RouteError, ValueError) as error:
            emit({"role": "delegation", "error": type(error).__name__, "message": scrub(str(error))})
    for index, request in enumerate(fallback_chain(config.data, environ)):
        try:
            record(f"fallback[{index}]", resolve(request, environ, auth=snapshot), home, environ)
        except (RouteError, ValueError) as error:
            emit({"role": f"fallback[{index}]", "error": type(error).__name__, "message": scrub(str(error))})


main()
