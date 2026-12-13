"""Keyless Microsoft Entra ID for Azure Foundry (`model.auth_mode: entra_id`, `main`'s azure_identity_adapter): the
real `hermes chat -q`, Azure AD's token endpoint played by `teams_standin` behind its HTTPS proxy, the Foundry
endpoint by `tests/e2e/fake_provider.py` (which logs each request's headers).

What a user observes: with a service principal in the profile's `.env` and no API key, each model call carries the
token Azure AD granted for Foundry's inference scope (or `model.entra.scope`); a refused client secret fails the
turn with Azure AD's reason; an explicit `--api-key`-style key in the config is never replaced.
"""

import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from teams_standin import APP_ID, SECRET, TENANT, StandIn

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_entra", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def azure(tmp_path: Path) -> Iterator[tuple[StandIn, int, Path]]:
    server = fake_provider.serve([
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo entra"}}]},
        {"text": "answered with Entra"},
    ], tmp_path / "requests.jsonl")
    standin = StandIn()
    try:
        yield standin, server.server_address[1], tmp_path
    finally:
        standin.close()
        server.shutdown()
        server.server_close()


def _chat(tmp: Path, standin: StandIn, port: int, *, secret: str = SECRET, extra: str = "") -> str:
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(
        f"model:\n  provider: azure-foundry\n  default: gpt-test\n  base_url: http://127.0.0.1:{port}/v1\n"
        f"  auth_mode: entra_id\n{extra}")
    (home / ".env").write_text(f"AZURE_TENANT_ID={TENANT}\nAZURE_CLIENT_ID={APP_ID}\nAZURE_CLIENT_SECRET={secret}\n")
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("HERMES_", "AZURE_", "HTTPS_PROXY", "https_proxy", "NO_PROXY"))}
    env |= {"HERMES_HOME": str(home), "HOME": str(tmp), "TZ": "UTC", **standin.proxy_env()}
    done = subprocess.run([HERMES, "chat", "-q", "run it"], env=env, cwd=tmp, capture_output=True, text=True,
                          timeout=120)
    return done.stdout + done.stderr


def _authorizations(tmp: Path) -> list[str]:
    log = tmp / "requests.jsonl"
    rows: list[dict[str, Any]] = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return [row["headers"].get("authorization", "") for row in rows]


def test_each_call_carries_the_token_azure_ad_granted_for_foundrys_scope(azure) -> None:
    standin, port, tmp = azure
    standin.scope = "https://ai.azure.com/.default"
    said = _chat(tmp, standin, port)
    assert "answered with Entra" in said, said
    assert _authorizations(tmp) == [f"Bearer {standin.token}"] * 2


def test_the_configured_scope_is_asked_for(azure) -> None:
    standin, port, tmp = azure
    standin.scope = "api://my-foundry/.default"
    said = _chat(tmp, standin, port, extra="  entra:\n    scope: api://my-foundry/.default\n")
    assert "answered with Entra" in said, said
    assert _authorizations(tmp) == [f"Bearer {standin.token}"] * 2


def test_a_refused_secret_fails_the_turn_with_azure_ads_reason(azure) -> None:
    standin, port, tmp = azure
    standin.scope = "https://ai.azure.com/.default"
    said = _chat(tmp, standin, port, secret="wrong")
    assert "AADSTS7000215" in said, said
    assert not _authorizations(tmp)
