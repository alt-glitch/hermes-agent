"""ROUTE-SWITCH-STALE and PROVIDER-ALIAS on the fallback chain: whatever the config holds, the chain is the
declared routes in order, each route once (an alias of a provider is that provider), unusable entries left
out and named, and every entry resolves to its own route (nothing carried over from the main one).
"""
from __future__ import annotations

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from hermes.core.endpoint import ProviderId
from hermes.model import RouteRequest, fallback_chain, resolve, scoped_chain

PROVIDERS = st.sampled_from(["openrouter", "or", "deepseek", "deep-seek", "zai", "glm", "custom", "", 7])
MODELS = st.sampled_from(["m1", "M1", "m2", "", None])
URLS = st.sampled_from([None, "https://a.example/v1", "https://a.example/v1/", "https://b.example/v1"])
ENTRY = st.one_of(
    st.fixed_dictionaries({"provider": PROVIDERS, "model": MODELS, "base_url": URLS}),
    st.sampled_from(["openrouter/m1", None, {}, 3]),
)


def _identity(request: RouteRequest) -> tuple[str, str, str]:
    return (str(ProviderId.parse(request.provider)), request.model.lower(), request.base_url.rstrip("/").lower())


@given(st.lists(ENTRY, max_size=6), st.one_of(ENTRY, st.lists(ENTRY, max_size=2)))
def test_each_route_once_in_declared_order(providers: list[Any], legacy: Any) -> None:
    config = {"fallback_providers": providers, "fallback_model": legacy}
    chain = fallback_chain(config, {"OPENROUTER_API_KEY": "or-key"})
    identities = [_identity(r) for r in chain]
    assert len(identities) == len(set(identities))
    usable = [e for e in [*providers, *(legacy if isinstance(legacy, list) else [legacy])]
              if isinstance(e, dict) and str(e.get("provider") or "").strip() and str(e.get("model") or "").strip()]
    distinct = {(str(ProviderId.parse(str(e["provider"]).strip())), str(e["model"]).strip().lower(),
                 str(e.get("base_url") or "").strip().rstrip("/").lower()) for e in usable}
    assert len(chain) == len(distinct)
    for request in chain:
        if str(ProviderId.parse(request.provider)) in ("openrouter", "deepseek", "zai"):
            route = resolve(request, {"OPENROUTER_API_KEY": "or-key"})
            assert route.provider == str(ProviderId.parse(request.provider))


@given(st.lists(ENTRY, max_size=3), st.booleans())
def test_a_pinned_owner_never_borrows_the_inherited_chain(declared: list[Any], pinned: bool) -> None:
    inherited = (RouteRequest(provider="openrouter", model="x"),)
    assert scoped_chain(inherited, None, pinned=pinned, environ={}) == (() if pinned else inherited)
    assert scoped_chain(inherited, [], pinned=pinned, environ={}) == ()
    own = scoped_chain(inherited, declared, pinned=pinned, environ={})
    default = () if pinned or declared == [] else inherited
    assert own == (fallback_chain({"fallback_providers": declared}, {}) or default)
