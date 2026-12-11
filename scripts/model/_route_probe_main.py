"""`main`'s routes for the home in HERMES_HOME (run in `main`'s environment, offline, on a copy): the
main model, then each fallback entry as `main`'s resolution-time walker resolves it."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _route_names import emit, homes_of, names, scrub


def wire_model(provider: str, model: str, base_url: str) -> str:
    try:
        from hermes_cli.anon_auth import pin_model_for_route
        from hermes_cli.model_normalize import _AGGREGATOR_PROVIDERS, normalize_model_for_provider

        if provider not in _AGGREGATOR_PROVIDERS:
            model = normalize_model_for_provider(model, provider)
        return str(pin_model_for_route(provider, base_url, model) or "")
    except Exception:
        return model


def one(role: str, home: str, resolve, model: str) -> None:
    try:
        runtime = resolve()
        provider = str(runtime.get("provider") or "")
        # `main`'s CLI takes a named entry's own model when the configured one is unset (cli_agent_setup_mixin).
        if isinstance(runtime.get("model"), str) and runtime["model"] and (not model or model == runtime.get("name")):
            model = runtime["model"]
        base_url = str(runtime.get("base_url") or "").rstrip("/")
        emit(
            {
                "role": role,
                "provider": provider,
                "base_url": base_url,
                "api_mode": str(runtime.get("api_mode") or ""),
                "model": wire_model(provider, model, base_url),
                "credential": names(runtime.get("api_key"), dict(os.environ), homes_of(home)),
                "source": str(runtime.get("source") or ""),
                "error": "",
            }
        )
    except BaseException as error:
        emit({"role": role, "error": type(error).__name__, "message": scrub(str(error))})


def main() -> None:
    home = os.environ["HERMES_HOME"]
    sys.path.insert(0, os.getcwd())
    try:
        from hermes_cli.env_loader import load_hermes_dotenv

        load_hermes_dotenv(hermes_home=home)
        # The homes are redacted copies: no stored token is a real JWT, so `main` would refresh every
        # login before resolving (and fail offline). Real homes hold live tokens; the judge asks which
        # route a live login takes, so `main` is told its tokens are usable (refresh is judged elsewhere).
        import hermes_cli.auth as auth

        auth._nous_invoke_jwt_status = lambda *a, **k: None
        auth._is_expiring = lambda *a, **k: False
        from hermes_cli.plugins import discover_plugins

        discover_plugins()
        from hermes_cli.config import load_config
        from hermes_cli.fallback_config import fallback_entry_runtime_kwargs, get_fallback_chain
        from hermes_cli.runtime_provider import resolve_runtime_provider

        config = load_config()
    except BaseException as error:
        emit({"role": "model", "error": type(error).__name__, "message": scrub(str(error))})
        return
    section = config.get("model")
    model = str((section.get("default") or section.get("model") or "") if isinstance(section, dict) else section or "")
    one("model", home, resolve_runtime_provider, model)
    delegation = config.get("delegation") if isinstance(config.get("delegation"), dict) else {}
    if str(delegation.get("provider") or "").strip():
        endpoint = {"explicit_base_url": delegation["base_url"]} if delegation.get("base_url") else {}
        one(
            "delegation",
            home,
            lambda: resolve_runtime_provider(
                requested=str(delegation["provider"]), target_model=str(delegation.get("model") or ""), **endpoint
            ),
            str(delegation.get("model") or ""),
        )
    for index, entry in enumerate(get_fallback_chain(config)):
        kwargs = fallback_entry_runtime_kwargs(entry)
        one(
            f"fallback[{index}]",
            home,
            lambda kwargs=kwargs: resolve_runtime_provider(**kwargs),
            str(entry.get("model") or ""),
        )


main()
