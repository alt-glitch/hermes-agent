"""A gateway profile's sessions mask the values its secret sources supplied, like a `chat -q` one.

The gateway builds each profile's environment with the sources already applied (`profile_environ`), then opens
the session, which applies them again. With `override_existing: false` that second pass applies nothing (every
name already has a value), yet the values are the vault's: main's tool results still scrub them
(agent/redact_secret_sources, published at load time whichever pass set them).
"""

import json
import os
import threading
import time
from pathlib import Path

import pytest
from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session
from hermes.core.home import Home
from hermes.gateway.process.serve import profile_environ

PROJECT = "0d5b2bd6-1c2f-4d73-9b1e-3a4c5d6e7f80"
BWS = """#!/usr/bin/env python3
import json, os, sys
runs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")
with open(runs, "a") as log:
    log.write("x")
if os.path.exists(os.path.join(os.path.dirname(runs), "fail-after-first")) and os.path.getsize(runs) > 1:
    sys.stderr.write("Error: 0: Unauthorized\\n")
    sys.exit(1)
print(json.dumps([{"key": "SERVICE_TOKEN", "value": "q7Rz2vLx9TmPw4Ks"}]))
"""


CONFIG = ("terminal:\n  env_passthrough: [SERVICE_TOKEN]\nsecrets:\n  bitwarden:\n    enabled: true\n"
          f"    project_id: {PROJECT}\n    override_existing: false\n    cache_ttl_seconds: 0\n"
          "auxiliary:\n  background_review:\n    enabled: false\n")
SHOW = 'printf "%s" "$SERVICE_TOKEN"'


def _served(tmp_path: Path, home: Home, environ: dict[str, str], *, then_fail: bool = False) -> dict[str, str]:
    """The profile's environment as the gateway builds it: the sources already applied. *then_fail*: every later
    pull fails (the vault went away after the gateway started)."""
    tools = tmp_path / "tools"
    tools.mkdir()
    if then_fail:
        (tools / "fail-after-first").write_text("")
    (tools / "bws").write_text(BWS)
    (tools / "bws").chmod(0o755)
    (home.path / ".env").write_text("BWS_ACCESS_TOKEN=0.machine-token\n")
    served = profile_environ(home, {**environ, "PATH": f"{tools}{os.pathsep}{environ['PATH']}"})
    assert served["SERVICE_TOKEN"] == "q7Rz2vLx9TmPw4Ks"   # the gateway's pass applied it
    return served


def test_a_served_profiles_source_values_are_masked_when_the_second_pass_applies_nothing(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": SHOW}}]}, {"text": "done"}]
    with provider(tmp_path, steps, CONFIG) as (home, environ, log), \
            Session.open(home, environ=_served(tmp_path, home, environ), cwd=tmp_path / "work") as session:
        assert session.run_turn("show it").text == "done"
    result = next(m for b in bodies(log) for m in b["messages"] if m.get("role") == "tool")
    assert json.loads(result["content"])["output"] == "«redacted:secret-source»"


def test_a_background_processs_notice_masks_them_too(tmp_path: Path) -> None:
    """A finished background process reaches the model as a notice, not a tool result: masked the same way."""
    started = {"tool_calls": [{"name": "terminal", "arguments": {"command": SHOW, "background": True,
                                                                  "notify_on_complete": True}}]}
    with provider(tmp_path, [started, {"text": "started"}, {"text": "seen"}], CONFIG) as (home, environ, _log), \
            Session.open(home, environ=_served(tmp_path, home, environ), cwd=tmp_path / "work") as session:
        session.run_turn("run it in the background")
        offered, waited, deadline = [], threading.Event(), time.monotonic() + 30
        while not offered and time.monotonic() < deadline:
            waited.wait(0.2)
            offered = session.notices()
    (notice,) = offered
    assert "q7Rz2vLx9TmPw4Ks" not in notice.body and "«redacted:secret-source»" in notice.body


@pytest.mark.parametrize("override", ["true", "false"])
def test_values_an_earlier_pass_applied_stay_masked_when_the_sessions_own_pull_fails(tmp_path: Path,
                                                                                     override: str) -> None:
    """The gateway pulled the vault at start; at the session's open the pull fails (token revoked, network down).
    The values the first pass put in the environment are still the vault's: masked."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": SHOW}}]}, {"text": "done"}]
    config = CONFIG.replace("override_existing: false", f"override_existing: {override}")
    with provider(tmp_path, steps, config) as (home, environ, log), \
            Session.open(home, environ=_served(tmp_path, home, environ, then_fail=True),
                         cwd=tmp_path / "work") as session:
        assert session.run_turn("show it").text == "done"
    assert (tmp_path / "tools" / "runs").read_text() == "xx"   # the session's own pull ran, and failed
    result = next(m for b in bodies(log) for m in b["messages"] if m.get("role") == "tool")
    assert json.loads(result["content"])["output"] == "«redacted:secret-source»"
