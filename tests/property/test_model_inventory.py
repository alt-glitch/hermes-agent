"""READ-SURFACE-DIVERGENCE: the view status, doctor and the pickers read (`hermes.model.inventory`)
says a provider is usable exactly when a turn routed to it would send a credential, and reading it
changes nothing on disk.

Generated homes hold, per provider, an environment key or not, pool rows (fresh, benched a moment
ago, benched long ago, dead; for the provider's endpoint or another origin), a Codex login (live,
expired with a refresh token, expired without one, mid-refresh), and an endpoint override. For each
provider the view's `usable` must equal "the route a turn resolves for it carries a key", and the
store's bytes and the home's file list must be what they were.
"""
from __future__ import annotations

import base64
import json
import tempfile
import time
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.model import RouteRequest, inventory, resolve
from hermes.model.credentials import AuthStore
from hermes.model.credentials.store import fingerprint

PROVIDERS = ("deepseek", "openrouter", "openai-codex", "anthropic", "zai")
KEYS = {"deepseek": "DEEPSEEK_API_KEY", "openrouter": "OPENROUTER_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
        "zai": "GLM_API_KEY"}
OVERRIDES = {"deepseek": "DEEPSEEK_BASE_URL", "openai-codex": "HERMES_CODEX_BASE_URL"}


def jwt(exp: float) -> str:
    def part(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    return f"{part({'alg': 'none'})}.{part({'exp': int(exp)})}.sig"


ROW = st.fixed_dictionaries({
    "status": st.sampled_from([None, "fresh-bench", "old-bench", "dead"]),
    "elsewhere": st.booleans(),
})
LOGIN = st.sampled_from(["none", "live", "expired", "expired-no-refresh", "interrupted"])


def row(provider: str, n: int, spec: dict, now: float) -> dict:
    raw = {"id": f"{provider[:4]}{n}", "label": f"key-{n}", "auth_type": "api_key", "priority": n, "source": "manual",
           "access_token": f"sk-{provider}-row-{n}-secret", "request_count": 0}
    if spec["elsewhere"]:
        raw["base_url"] = "https://proxy.example.net/v1"
    status = spec["status"]
    if status == "dead":
        raw.update(last_status="dead", last_status_at=now - 10, last_error_code=401)
    elif status:
        at = now - 10 if status == "fresh-bench" else now - 10 * 3600
        raw.update(last_status="exhausted", last_status_at=at, last_error_code=429, cooldown_kind="quota")
    return raw


def login(kind: str, now: float) -> dict | None:
    if kind == "none":
        return None
    exp = now + 3600 if kind == "live" else now - 60
    tokens = {"access_token": jwt(exp), "refresh_token": "" if kind == "expired-no-refresh" else "rt-codex-0001"}
    state = {"tokens": tokens, "auth_mode": "chatgpt"}
    if kind == "interrupted":
        state["refresh_intent"] = {"refresh_token": fingerprint("rt-codex-0001"), "pid": 1, "at": "2026-01-01"}
    return state


@settings(max_examples=60, deadline=None)
@given(env=st.fixed_dictionaries({p: st.booleans() for p in KEYS}),
       rows=st.fixed_dictionaries({p: st.lists(ROW, max_size=3) for p in PROVIDERS}),
       codex=LOGIN, overridden=st.sampled_from([None, *OVERRIDES]))
@example(env=dict.fromkeys(KEYS, False), rows={p: [] for p in PROVIDERS}, codex="expired", overridden=None)
@example(env={**dict.fromkeys(KEYS, False), "deepseek": True}, rows={**{p: [] for p in PROVIDERS},
         "deepseek": [{"status": "fresh-bench", "elsewhere": False}]}, codex="none", overridden="deepseek")
def test_the_view_says_what_a_turn_would_send_and_writes_nothing(env: dict, rows: dict, codex: str,
                                                                 overridden: str | None) -> None:
    home = Path(tempfile.mkdtemp(prefix="inventory-"))
    now = time.time()  # a turn reads the clock: benches and expiries are set against the same one
    environ = {KEYS[p]: f"sk-{p}-env-secret" for p, on in env.items() if on}
    if overridden:
        environ[OVERRIDES[overridden]] = "https://mirror.example.org/v1"
    document: dict = {"version": 1, "providers": {}, "credential_pool": {
        p: [row(p, n, spec, now) for n, spec in enumerate(specs)] for p, specs in rows.items() if specs}}
    if (state := login(codex, now)) is not None:
        document["providers"]["openai-codex"] = state
    (home / "auth.json").write_text(json.dumps(document, indent=2))
    before = {path.name: path.read_bytes() for path in home.iterdir()}

    view = inventory(home, {"model": {"provider": "deepseek", "default": "deepseek-chat"}}, environ)

    assert {path.name: path.read_bytes() for path in home.iterdir()} == before
    snapshot = AuthStore.at(home).read()
    for provider in PROVIDERS:
        route = resolve(RouteRequest(provider=provider, model="some-model"), environ, auth=snapshot)
        shown = view.get(provider)
        assert shown is not None
        assert shown.usable == bool(route.api_key), (provider, shown, route.credential)
