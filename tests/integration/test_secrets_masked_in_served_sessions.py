"""A gateway profile's sessions mask the values its secret sources supplied, like a `chat -q` one.

The gateway builds each profile's environment with the sources already applied (`profile_environ`), then opens
the session, which applies them again. With `override_existing: false` that second pass applies nothing (every
name already has a value), yet the values are the vault's: main's tool results still scrub them
(agent/redact_secret_sources, published at load time whichever pass set them).
"""

import json
import os
from pathlib import Path

from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session
from hermes.gateway.process.serve import profile_environ

PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
BWS = """#!/usr/bin/env python3
import json, os, sys
print(json.dumps([{"key": "SERVICE_TOKEN", "value": "q7Rz2vLx9TmPw4Ks"}]))
"""


def test_a_served_profiles_source_values_are_masked_when_the_second_pass_applies_nothing(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "bws").write_text(BWS)
    (tools / "bws").chmod(0o755)
    config = ("terminal:\n  env_passthrough: [SERVICE_TOKEN]\nsecrets:\n  bitwarden:\n    enabled: true\n"
              f"    project_id: {PROJECT}\n    override_existing: false\n    cache_ttl_seconds: 0\n")
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": 'printf "%s" "$SERVICE_TOKEN"'}}]},
             {"text": "done"}]
    with provider(tmp_path, steps, config) as (home, environ, log):
        (home.path / ".env").write_text("BWS_ACCESS_TOKEN=0.machine-token\n")
        launch = {**environ, "PATH": f"{tools}{os.pathsep}{environ['PATH']}"}
        served = profile_environ(home, launch)
        assert served["SERVICE_TOKEN"] == "q7Rz2vLx9TmPw4Ks"   # the gateway's pass applied it
        with Session.open(home, environ=served, cwd=tmp_path / "work") as session:
            assert session.run_turn("show it").text == "done"
    result = next(m for b in bodies(log) for m in b["messages"] if m.get("role") == "tool")
    assert json.loads(result["content"])["output"] == "«redacted:secret-source»"
