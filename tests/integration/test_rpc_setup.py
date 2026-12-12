"""Opening or revisiting desktop setup checks the effective route without opening a chat."""

import json
from pathlib import Path

from tests.integration.test_rpc_settings import Client


def test_setup_checks_the_configured_route_and_chain_without_echoing_credentials(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    secrets = tmp_path / ".env"
    primary = "model: {provider: deepseek, default: explicit}\n"
    config.write_text(primary)
    secrets.write_text("OPENAI_API_KEY=synthetic-unrelated\n")
    client = Client(tmp_path)
    try:
        assert client.ok("setup.runtime_check") == {"choice": None}
        config.write_text(primary + """fallback_providers:
  - {provider: custom, model: invalid, base_url: synthetic-broken-url}
  - {provider: custom, model: backup, base_url: 'http://127.0.0.1:1/v1', api_key: synthetic-fallback}
""")
        before = config.read_bytes()
        selected = client.ok("setup.runtime_check")
        assert selected == {"choice": {"provider": "custom", "model": "backup"}}
        assert "synthetic" not in json.dumps(selected)
        secrets.write_text("DEEPSEEK_API_KEY=synthetic-rerun\n")
        assert client.ok("setup.runtime_check") == {"choice": {"provider": "deepseek", "model": "explicit"}}
        assert config.read_bytes() == before
        assert secrets.read_text() == "DEEPSEEK_API_KEY=synthetic-rerun\n"
        assert not client.ok("sessions.list")["sessions"]
        assert not client.events
    finally:
        client.close()


def test_setup_never_returns_expanded_secret_or_invalid_endpoint(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("model: {provider: custom, default: known, base_url: '${PRIVATE_URL}'}\n")
    env = tmp_path / ".env"
    env.write_text("PRIVATE_URL=not-a-url-with-synthetic-secret\n")
    client = Client(tmp_path)
    try:
        assert client.ok("setup.runtime_check") == {"choice": None}
        env.write_text("PRIVATE_URL=http://127.0.0.1:1/v1\n")
        assert client.ok("setup.runtime_check") == {"choice": {"provider": "custom", "model": "known"}}
        assert "PRIVATE_URL" in config.read_text()
        config.write_text("model: {provider: custom, default: '${PRIVATE_NAME}', base_url: '${PRIVATE_URL}'}\n")
        env.write_text("PRIVATE_URL=http://127.0.0.1:1/v1\nPRIVATE_NAME=synthetic-custom-model\n")
        assert client.ok("setup.runtime_check") == {"choice": {"provider": "custom", "model": ""}}
    finally:
        client.close()
