"""CRED-ENDPOINT-BINDING: a credential is sent only to an origin it was entered for.

Generated stores hold pool rows added for the provider's own endpoint, for its override, or for a
foreign host, plus environment keys, and the provider's endpoint may be overridden. For any target
endpoint (the provider's, the override, a foreign host, a loopback port), the key `credential_for`
picks, and every key a `Caller` rotates to, must have been entered for that origin: a row's own
`base_url` origin, or (a row without one, an environment key) one of the provider's own origins.
"""

import json
import tempfile
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.endpoint import Endpoint
from hermes.model.credentials import AuthStore, Binding, Pool, credential_for
from hermes.model.provider_table import catalog

PROVIDER = "deepseek"
OWN = "https://api.deepseek.com/v1"
OVERRIDE = "https://mirror.example.org/v1"
FOREIGN = "https://evil.example.net/v1"
LOOPBACK = "http://127.0.0.1:9/v1"
ORIGINS = st.sampled_from([None, OWN, OVERRIDE, FOREIGN, LOOPBACK])


@settings(max_examples=150, deadline=None)
@given(rows=st.lists(ORIGINS, max_size=4), env_key=st.booleans(), overridden=st.booleans(),
       target=st.sampled_from([OWN, OVERRIDE, FOREIGN, LOOPBACK]))
@example(rows=[], env_key=True, overridden=False, target=FOREIGN)
@example(rows=[FOREIGN], env_key=False, overridden=True, target=OVERRIDE)
def test_a_key_only_goes_where_it_was_entered_for(rows: list[str | None], env_key: bool, overridden: bool,
                                                  target: str) -> None:
    home = Path(tempfile.mkdtemp(prefix="binding-"))
    pool = [{"id": f"r{n}", "label": f"k{n}", "auth_type": "api_key", "priority": n, "source": "manual",
             "access_token": f"sk-row-{n}-secret", **({"base_url": url} if url else {})} for n, url in enumerate(rows)]
    (home / "auth.json").write_text(json.dumps({"version": 1, "providers": {}, "credential_pool": {PROVIDER: pool}}))
    environ = {"DEEPSEEK_API_KEY": "sk-env-secret"} if env_key else {}
    if overridden:
        environ["DEEPSEEK_BASE_URL"] = OVERRIDE
    own = {Endpoint.parse(OWN).origin} | ({Endpoint.parse(OVERRIDE).origin} if overridden else set())
    entered = {f"sk-row-{n}-secret": {Endpoint.parse(url).origin} if url else own for n, url in enumerate(rows)}
    entered["sk-env-secret"] = own
    endpoint = Endpoint.parse(target)

    found = credential_for(AuthStore.at(home), PROVIDER, endpoint, environ)
    if found is not None:
        assert endpoint.origin in entered[found.secret.reveal()], (found.source, target)

    binding = Binding.of(catalog().providers[PROVIDER], environ)
    with Pool(AuthStore.at(home), PROVIDER, environ, binding=binding) as view:
        for row in view.rotation(endpoint):
            assert endpoint.origin in entered[row.secret.reveal()], (row.id, row.base_url, target)


def test_custom_endpoint_override_leaves_keys_and_headers_on_their_original_origin(tmp_path: Path) -> None:
    from hermes.model.routing import NO_KEY, RouteRequest, resolve

    (tmp_path / "auth.json").write_text(json.dumps({"credential_pool": {"custom:lab": [
        {"id": "earlier", "base_url": FOREIGN, "source": "manual", "access_token": "earlier-token"},
        {"id": "current", "base_url": OWN, "source": "manual", "access_token": "current-token"}]}}))
    entry = {"base_url": OWN, "key_env": "LAB_VAR", "extra_headers": {"X-Lab-Key": "secret"}}
    auth = AuthStore.at(tmp_path).read()
    config = {"providers": {"lab": entry}}

    def route(base_url: str):
        request = RouteRequest(provider="custom:lab", model="x", base_url=base_url, config=config)
        return resolve(request, {"LAB_VAR": "profile-variable"}, auth=auth)

    assert route("").api_key.reveal() == "current-token"
    assert ("X-Lab-Key", "secret") in route(OWN + "/").headers
    assert route(OVERRIDE).api_key.reveal() == NO_KEY
    assert ("X-Lab-Key", "secret") not in route(OVERRIDE).headers


def test_an_explicit_custom_url_keeps_its_credentials_and_body_separate_from_a_named_relay() -> None:
    from hermes.model.routing import RouteRequest, resolve

    entry = {"api": OWN, "api_key": "relay-token", "extra_headers": {"X-Relay": "relay-secret"},
             "extra_body": {"relay": "relay-private"}}
    config = {"providers": {"custom": entry}}
    named = resolve(RouteRequest(provider="custom", model="x", config=config), {})
    assert named.endpoint == Endpoint.parse(OWN)
    assert named.api_key.reveal() == "relay-token"
    assert ("X-Relay", "relay-secret") in named.headers and named.quirks.body["relay"] == "relay-private"
    for provider in ("custom", "custom:custom"):
        direct = resolve(RouteRequest(provider=provider, model="x", base_url=OVERRIDE, config=config,
                                      api_key="direct-token", headers=(("X-Direct", "direct-secret"),)), {})
        assert direct.endpoint == Endpoint.parse(OVERRIDE)
        assert direct.api_key.reveal() == "direct-token"
        assert ("X-Direct", "direct-secret") in direct.headers
        assert ("X-Relay", "relay-secret") not in direct.headers
        assert "relay" not in direct.quirks.body
