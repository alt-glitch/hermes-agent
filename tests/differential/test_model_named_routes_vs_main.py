"""Named endpoints (`providers:` v12 keys and the legacy `custom_providers:` list) resolve as `main`
resolves them: provider, URL, wire, model and which credential, for every name a user may give one.

The homes are synthetic, in the shapes the real homes hold (a keyed entry with `key_env` and a
`transport`, a legacy entry with its own key, an entry whose name is also a built-in's alias, a
`providers:` key equal to a built-in id without a URL beside an entry whose display name is that id, a
switched-off entry, a pool `custom:<key>` row beside the entry's own `api_key`). Both programs run the
route probes the real-home judge uses (`scripts/model/_route_probe_*.py`), offline, and the records are
compared field by field.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import launcher, requires_main, venv

pytestmark = requires_main
PROBES = Path(__file__).resolve().parents[2] / "scripts" / "model"

CONFIG = """\
model:
  provider: {provider}
  default: {model}
providers:
  flex:
    name: Flex Relay
    api: https://relay.example.com/v1
    key_env: FLEX_KEY
    transport: codex_responses
    default_model: gpt-5.4
  pooled:
    api: https://pooled.example.com/v1
    api_key: pooled-config-key-9
    default_model: pooled-1
  deepseek:
    request_timeout_seconds: 30
  myds:
    name: deepseek
    api: https://deepseek-proxy.example.com/v1
  quiet:
    api: https://quiet.example.com/v1
    enabled: false
  overlay:
    models:
      a-model: {{}}
custom_providers:
  - name: nemotron
    base_url: http://localhost:30000/v1
    api_key: local-key-1234
    model: nemotron-3
  - name: Team Box
    base_url: https://team.example.org/v1
    key_env: TEAM_KEY
"""
ENV = "FLEX_KEY=flex-secret-0001\nTEAM_KEY=team-secret-0002\nDEEPSEEK_API_KEY=ds-secret-0003\n"
AUTH = {"version": 1, "providers": {}, "credential_pool": {"custom:pooled": [
    {"id": "abc123", "label": "pooled", "auth_type": "api_key", "priority": 0, "source": "manual",
     "access_token": "pooled-secret-0004", "base_url": "https://pooled.example.com/v1"}]}}

CASES = [
    ("custom:flex", "gpt-5.4"), ("flex", ""), ("Flex Relay", "x-1"), ("custom:pooled", ""), ("pooled", "p-2"),
    ("deepseek", "deepseek-chat"), ("custom:deepseek", "deepseek-chat"), ("myds", "m-1"), ("custom:quiet", "q-1"),
    ("nemotron", ""), ("custom:nemotron", "nemotron-3"), ("custom:team-box", "t-1"), ("team box", "t-1"),
]


def probe(side: str, home: Path) -> dict:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parent / "account"), "LANG": "C.UTF-8",
           "BENCH_HOME": str(home), "HERMES_HOME": str(home)}
    if side == "main":
        command = [str(launcher()), str(venv() / "bin" / "python"), str(PROBES / "_route_probe_main.py")]
    else:
        command = [sys.executable, str(PROBES / "_route_probe_rewrite.py")]
    done = subprocess.run(["unshare", "-rn", *command], env=env, capture_output=True, text=True, timeout=120)
    line = next((x for x in done.stdout.splitlines() if x.startswith("ROUTE ")), "")
    assert line, done.stderr[-2000:]
    record = json.loads(line[6:])
    record.pop("role")
    record.pop("source", None)
    return record


@pytest.mark.parametrize("provider, model", CASES)
def test_a_named_endpoint_resolves_as_main(provider: str, model: str, tmp_path: Path) -> None:
    routes = {}
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        (home.parent / "account").mkdir()
        (home / "config.yaml").write_text(CONFIG.format(provider=json.dumps(provider), model=json.dumps(model)))
        (home / ".env").write_text(ENV)
        (home / "auth.json").write_text(json.dumps(AUTH, indent=2))
        routes[side] = probe(side, home)
    main, mine = routes["main"], routes["rewrite"]
    if main.get("error"):
        assert mine.get("error"), (main, mine)
        return
    assert {k: mine.get(k) for k in main} == main


@pytest.mark.parametrize("entry", ["", "    key_env: RELAY_KEY\n"])
def test_a_builtin_name_with_its_own_url_uses_the_named_route(tmp_path: Path, entry: str) -> None:
    routes = {}
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        (home.parent / "account").mkdir()
        (home / "config.yaml").write_text("model:\n  provider: deepseek\n  default: m\nproviders:\n  deepseek:\n"
                                          "    api: http://127.0.0.1:7/v1\n" + entry)
        (home / ".env").write_text("DEEPSEEK_API_KEY=sk-invented\nDEEPSEEK_BASE_URL=http://127.0.0.1:9/v1\n"
                                   "RELAY_KEY=sk-test-credential\n")
        routes[side] = probe(side, home)
    main, mine = routes["main"], routes["rewrite"]
    assert {k: mine.get(k) for k in main} == main
    assert main["provider"] == "custom" and main["base_url"] == "http://127.0.0.1:7/v1"
    assert ("env:RELAY_KEY" in main["credential"]) == bool(entry)
    assert "env:DEEPSEEK_API_KEY" not in main["credential"]


@pytest.mark.parametrize(("provider", "fields"), [
    ("custom", {"providers": {"custom": {"api": "https://relay.example/v1", "key_env": "RELAY_KEY"}}}),
    ("custom:lab", {"providers": {"lab": {"baseUrl": "https://relay.example/v1", "key_env": "RELAY_KEY"}}}),
    ("custom:lab", {"providers": {"lab": {"api": "https://disabled.example/v1", "enabled": " OFF "}},
                    "custom_providers": [{"name": "Lab", "url": "https://relay.example/v1", "key_env": "RELAY_KEY"}]}),
    ("custom:lab", {"custom_providers": [{"name": "Lab", "api": "https://relay.example/v1", "key_env": "RELAY_KEY"}]}),
])
def test_custom_endpoint_aliases_use_the_same_credential_as_main(
        tmp_path: Path, provider: str, fields: dict) -> None:
    routes = {}
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        (home.parent / "account").mkdir()
        (home / "config.yaml").write_text(json.dumps({"model": {"provider": provider, "default": "x"}, **fields}))
        (home / ".env").write_text("RELAY_KEY=synthetic-test-key\n")
        routes[side] = probe(side, home)
    main, mine = routes["main"], routes["rewrite"]
    assert main["provider"] == "custom" and main["base_url"] == "https://relay.example/v1"
    assert {k: mine.get(k) for k in main} == main


@pytest.mark.parametrize(("model", "env"), [
    ({}, "OPENAI_API_KEY=sk-direct-openai-1\n"),
    ({}, "OPENAI_API_KEY=sk-proxy-key-0002\nOPENAI_BASE_URL=https://proxy.example.com/v1/\n"),
    ({"base_url": "https://own.example.com/v1"}, "OPENAI_API_KEY=sk-direct-openai-1\n"),
    ({}, "OPENROUTER_API_KEY=sk-or-v1-routerkey\n"),
    ({"provider": "OpenAI"}, "OPENAI_API_KEY=sk-direct-openai-1\n"),
])
def test_provider_openai_is_the_direct_openai_endpoint_as_main(tmp_path: Path, model: dict, env: str) -> None:
    """`provider: openai` (`main` #116055 `expand_direct_api_alias`) is the custom route at the user's OpenAI
    endpoint (the model's URL, else `OPENAI_BASE_URL`, else api.openai.com/v1) with the OpenAI key; never
    "not served", and never OpenRouter's key."""
    routes = {}
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        (home.parent / "account").mkdir()
        (home / "config.yaml").write_text(json.dumps({"model": {"provider": "openai", "default": "gpt-5.4", **model}}))
        (home / ".env").write_text(env)
        routes[side] = probe(side, home)
    main, mine = routes["main"], routes["rewrite"]
    assert main["provider"] == "custom" and not main.get("error"), main
    assert {k: mine.get(k) for k in main} == main
