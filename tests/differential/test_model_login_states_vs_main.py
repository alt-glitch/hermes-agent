"""Logins in the states real homes hold them (expired, unrefreshable, not a JWT), as `main` reports them:
`hermes auth status <provider>` and `hermes status`'s provider lines must say what `main` says, offline.

The compat lead found on copies of real homes that an expired Nous login read as ready, and that a
Codex login held only by an expired pool row read as "no login" (never checked against `main`). Both
are prepared here as synthetic homes of the same shape and run through both programs in a network
namespace with only loopback, so a refresh either program attempts fails the same way.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from main_tree import hermes, launcher, requires_main

pytestmark = requires_main
NOW = time.time()


def jwt(claims: dict[str, Any]) -> str:
    def part(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def nous(access: str, refresh: str) -> dict[str, Any]:
    return {"version": 1, "providers": {"nous": {
        "portal_base_url": "https://portal.nousresearch.com", "inference_base_url": "https://inference-api.nousresearch.com/v1",
        "client_id": "hermes-cli", "scope": "inference:invoke", "token_type": "Bearer", "access_token": access,
        "refresh_token": refresh, "obtained_at": "2026-01-01T00:00:00+00:00", "expires_at": "2026-01-01T01:00:00+00:00",
        "agent_key": access, "agent_key_expires_at": "2026-01-01T01:00:00+00:00"}}, "active_provider": "nous"}


def codex(access: str) -> dict[str, Any]:
    return {"version": 1, "providers": {}, "credential_pool": {"openai-codex": [{
        "id": "aa11bb", "label": "c@example.com", "auth_type": "oauth", "priority": 0, "source": "manual:device_code",
        "access_token": access, "refresh_token": "codex-rt-1", "base_url": "https://chatgpt.com/backend-api/codex",
        "last_refresh": "2026-01-01T00:00:00Z"}]}}


EXPIRED = jwt({"exp": int(NOW - 3600), "iat": int(NOW - 7200), "scope": "inference:invoke"})
CASES = {
    "nous expired, no refresh token": ("nous", nous(EXPIRED, "")),
    "nous not a JWT, no refresh token": ("nous", nous("opaque-token", "")),
    "codex pool row expired, refresh token kept": ("openai-codex", codex(jwt({"exp": int(NOW - 3600)}))),
    "codex pool row live": ("openai-codex", codex(jwt({"exp": int(NOW + 3600)}))),
}


def run(side: str, home: Path, argv: list[str]) -> str:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parent), "LANG": "C.UTF-8", "TERM": "dumb",
           "NO_COLOR": "1", "BENCH_HOME": str(home), "HERMES_HOME": str(home), "HERMES_NO_UPDATE_CHECK": "1"}
    command = [str(launcher()), str(hermes())] if side == "main" else [str(Path(sys.executable).parent / "hermes")]
    done = subprocess.run(["unshare", "-rn", *command, *argv], env=env, capture_output=True, text=True, timeout=120)
    return done.stdout + done.stderr


@pytest.mark.parametrize("name", list(CASES))
def test_a_login_state_reads_as_main_reads_it(name: str, tmp_path: Path) -> None:
    provider, document = CASES[name]
    said = {}
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        home.mkdir(parents=True)
        (home / "auth.json").write_text(json.dumps(document, indent=2))
        model = "Hermes-4-70B" if provider == "nous" else "gpt-5.4"
        (home / "config.yaml").write_text(f"model:\n  provider: {provider}\n  default: {model}\n")
        said[side] = run(side, home, ["auth", "status", provider]).strip().splitlines()[-1]
    assert said["rewrite"] == said["main"]
