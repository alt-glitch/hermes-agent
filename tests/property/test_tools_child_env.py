"""TS12 (stdio MCP): a server's child process never inherits a name Hermes reads as a credential,
from the process environment or from an external secret source, unless the server's ``env:`` grants
it, and a failure deciding what to withhold never spawns the child with more.

The credential names come from the registries Hermes reads credentials by (provider key variables,
password settings) plus what the provider SDKs read on their own, in every case and ``_N`` spelling.
"""

import os
import re
from unittest.mock import patch

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes_cli.auth import PROVIDER_REGISTRY
from hermes_cli.config import OPTIONAL_ENV_VARS
from tools.mcp.transport import _build_safe_env

_SDK_READ = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "AWS_ACCESS_KEY_ID",
             "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_BEARER_TOKEN_BEDROCK", "GOOGLE_API_KEY",
             "GEMINI_API_KEY"}
_CREDENTIALS = sorted(
    {name for provider in PROVIDER_REGISTRY.values() for name in provider.api_key_env_vars}
    | {name for name, meta in OPTIONAL_ENV_VARS.items()
       if meta.get("password") and meta.get("category") != "skill"}  # a skill's key is the skill's to read
    | _SDK_READ)
_BENIGN = ["PATH", "HOME", "LANG", "XDG_CONFIG_HOME", "NOTION_TOKEN", "MY_SERVICE_API_KEY", "DATABASE_URL"]
_CANONICAL = {name.upper() for name in _CREDENTIALS}


def _is_credential(name: str) -> bool:
    upper = name.upper()
    return upper in _CANONICAL or re.sub(r"_\d+$", "", upper) in _CANONICAL


_spelling = st.sampled_from([str.upper, str.lower, str.title, lambda n: n + "_2", lambda n: n + "_10"])
_name = st.one_of(st.builds(lambda n, f: f(n), st.sampled_from(_CREDENTIALS), _spelling), st.sampled_from(_BENIGN))
_placement = st.sampled_from(["process", "secret_source", "both"])


def _child_env(process_env: dict, sources: dict, grants: dict):
    with patch.dict(os.environ, process_env), \
            patch("hermes_cli.env_loader.secret_source_names", lambda: tuple(sources)), \
            patch("agent.secret_scope.get_secret", lambda name, default=None: sources.get(name, default)):
        return _build_safe_env(grants)


@settings(max_examples=400, deadline=None)
@given(st.dictionaries(_name, _placement, min_size=1, max_size=8), st.sets(_name, max_size=3))
@example({"ANTHROPIC_AUTH_TOKEN": "both"}, set())
@example({"anthropic_auth_token": "secret_source", "ANTHROPIC_AUTH_TOKEN_2": "secret_source"}, set())
@example({"ANTHROPIC_AUTH_TOKEN": "secret_source"}, {"ANTHROPIC_AUTH_TOKEN"})
def test_stdio_child_gets_a_credential_only_when_its_server_grants_it(placed, granted):
    process_env = {n: f"process-{n}" for n, where in placed.items() if where in ("process", "both")}
    sources = {n: f"source-{n}" for n, where in placed.items() if where in ("secret_source", "both")}
    grants = {n: f"granted-{n}" for n in granted}
    child = _child_env(process_env, sources, grants)
    leaked = sorted(n for n in child if _is_credential(n) and n not in grants)
    assert leaked == []
    assert all(child[n] == grants[n] for n in grants)


@settings(max_examples=50, deadline=None)
@given(st.dictionaries(st.sampled_from(_CREDENTIALS), st.just("secret_source"), min_size=1, max_size=4))
def test_a_failure_deciding_what_to_withhold_never_spawns_with_more(placed):
    sources = {n: f"source-{n}" for n in placed}

    def broken(_names):
        raise RuntimeError("credential registry unreadable")

    with patch("terminal_backends.local_env_policy.hermes_consumed_credentials", broken):
        try:
            child = _child_env({}, sources, {})
        except RuntimeError:
            return
    assert not set(child) & set(sources)
