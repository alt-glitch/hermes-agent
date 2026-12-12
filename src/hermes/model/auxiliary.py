"""One text response from a configured auxiliary route, with no tools or conversation."""

from collections.abc import Mapping

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.units import Seconds, seconds


def ask(
    home: Home, env: Mapping[str, str], config: Config, *, slot: str, system: str, user: str,
    max_tokens: int, timeout: Seconds,
) -> str:
    from hermes.model import (
        AuthStore,
        ChatRequest,
        ModelError,
        RouteError,
        RouteRequest,
        auxiliary_request,
        complete,
        resolve,
    )

    main = RouteRequest.from_section(config.get("model"), config.get("agent"))
    extra = config.get(f"auxiliary.{slot}.extra_body")
    configured = config.get(f"auxiliary.{slot}.timeout")
    request = ChatRequest(
        ({"role": "system", "content": system}, {"role": "user", "content": user}), (),
        max_tokens=max_tokens,
        timeout=seconds(configured if isinstance(configured, int) and configured > 0 else timeout),
        extra_body=extra if isinstance(extra, Mapping) else None,
    )
    try:
        route = resolve(auxiliary_request(config.data, slot, main), env, auth=AuthStore.at(home.path).read())
        return (complete(route, request, env).text or "").strip()
    except (RouteError, ModelError) as error:
        raise ValueError(f"LLM error: {type(error).__name__}") from None
