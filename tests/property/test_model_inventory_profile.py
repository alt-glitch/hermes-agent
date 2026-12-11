"""READ-SURFACE-DIVERGENCE in a named profile: what `inventory` shows for `<root>/profiles/<name>` is
what a turn there would send, with the root's sign-ins borrowed exactly as `main` borrows them, and
reading it writes neither store.

Generated root and profile stores hold, per provider, pool rows (fresh, benched, dead, for another
origin) or none, and a Codex login (live, expired, spent, mid-refresh) or none, in either store. The
oracle is a plain home holding the per-provider merge `main` reads (`hermes_cli/auth.py`
`read_credential_pool`, `_load_provider_state`): the profile's rows when it has any, else the root's;
the profile's login when it has one, else the root's. For each provider the profile's view and the
plain home's must agree (state, source, cooling-until), a turn in the profile must carry the same key
from the same source, and both stores' bytes must be what they were.
"""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.test_model_inventory import KEYS, LOGIN, PROVIDERS, ROW, login, row

from hermes.model import RouteRequest, inventory, resolve
from hermes.model.credentials import AuthStore

CONFIG = {"model": {"provider": "openai-codex", "default": "gpt-5"}}
SIDE = st.fixed_dictionaries({"rows": st.fixed_dictionaries({p: st.lists(ROW, max_size=2) for p in PROVIDERS}),
                              "codex": LOGIN})


def document(side: dict[str, Any], tag: str, now: float) -> dict[str, Any]:
    pool = {p: [{**row(p, n, spec, now), "id": f"{tag}{p[:3]}{n}", "access_token": f"sk-{tag}-{p}-{n}-secret"}
                for n, spec in enumerate(specs)] for p, specs in side["rows"].items() if specs}
    state = login(side["codex"], now)
    return {"version": 1, "providers": {"openai-codex": state} if state else {}, "credential_pool": pool}


def merged(own: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """`main`'s per-provider shadowing, written out independently of the code under test."""
    pool = dict(root["credential_pool"]) | {p: rows for p, rows in own["credential_pool"].items() if rows}
    return {"version": 1, "providers": root["providers"] | own["providers"], "credential_pool": pool}


@settings(max_examples=60, deadline=None)
@given(root=SIDE, profile=SIDE, env=st.fixed_dictionaries({p: st.booleans() for p in KEYS}),
       profile_file=st.booleans())
@example(root={"rows": {p: [] for p in PROVIDERS} | {"openrouter": [{"status": None, "elsewhere": False}]},
               "codex": "live"},
         profile={"rows": {p: [] for p in PROVIDERS}, "codex": "none"}, env=dict.fromkeys(KEYS, False),
         profile_file=False)
def test_a_profile_view_borrows_as_a_turn_does_and_writes_nothing(
        root: dict[str, Any], profile: dict[str, Any], env: dict[str, bool], profile_file: bool) -> None:
    scratch = Path(tempfile.mkdtemp(prefix="inventory-profile-"))
    now = time.time()
    environ = {KEYS[p]: f"sk-{p}-env-secret" for p, on in env.items() if on}
    root_home, profile_home, plain = scratch / "root", scratch / "root" / "profiles" / "work", scratch / "plain"
    for folder in (profile_home, plain):
        folder.mkdir(parents=True)
    root_doc = document(root, "r", now)
    own_doc = document(profile, "p", now) if profile_file else {"version": 1, "providers": {}, "credential_pool": {}}
    (root_home / "auth.json").write_text(json.dumps(root_doc))
    if profile_file:
        (profile_home / "auth.json").write_text(json.dumps(own_doc))
    (plain / "auth.json").write_text(json.dumps(merged(own_doc, root_doc)))
    before = {p: p.read_bytes() for p in root_home.rglob("*") if p.is_file()}

    seen = inventory(profile_home, CONFIG, environ, now=now)
    oracle = inventory(plain, CONFIG, environ, now=now)

    assert {p: p.read_bytes() for p in root_home.rglob("*") if p.is_file()} == before
    snapshot, expected = AuthStore.at(profile_home).read(), AuthStore.at(plain).read()
    for provider in PROVIDERS:
        assert seen.get(provider) == oracle.get(provider), provider
        route = resolve(RouteRequest(provider=provider, model="m"), environ, auth=snapshot)
        want = resolve(RouteRequest(provider=provider, model="m"), environ, auth=expected)
        assert route.api_key == want.api_key, provider
        shown = seen.get(provider)
        assert shown is not None and shown.usable == bool(route.api_key), (provider, shown, route.credential)
        if route.credential is not None:
            assert shown.source == route.credential.source, (provider, shown, route.credential)
    assert (seen.route and seen.route.api_key) == (oracle.route and oracle.route.api_key)
