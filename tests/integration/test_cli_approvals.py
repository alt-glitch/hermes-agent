"""Approval previews run with the profile's own command guards, and never run the input."""

import json
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import run
from tests.integration.test_tools_approval_gate import World


@pytest.mark.parametrize("backend", ["local", "docker"])
@pytest.mark.parametrize("raw", ["approvals: [", "approvals: malformed", "approvals: {deny: 17}"])
def test_unreadable_rules_block_even_in_a_sandbox(tmp_path: Path, backend: str, raw: str) -> None:
    (tmp_path / "config.yaml").write_text(raw)
    result = run(["approvals", "test", "--env-type", backend, "--json", "--", "git", "status"], tmp_path)
    assert result.returncode == 3, result.stderr
    data = json.loads(result.stdout)
    assert data["verdict"] == "user-deny"
    assert "could not be read" in data["rule"]
    assert "hermes config check" in data["detail"]
    assert (tmp_path / "config.yaml").read_text() == raw


def test_preview_is_a_read_even_with_old_config_and_never_executes(tmp_path: Path) -> None:
    original = "_config_version: 2\napprovals:\n  deny: ['git status']\n"
    config = tmp_path / "config.yaml"
    config.write_text(original)
    sentinel = tmp_path / "must-not-be-created"
    assert run(["approvals", "test", "--", "touch", str(sentinel)], tmp_path).returncode == 0
    result = run(["approvals", "test", "--json", "--", "git", 'st""atus'], tmp_path)
    assert result.returncode == 3
    assert "git status" in json.loads(result.stdout)["normalized_variants"]
    assert list(tmp_path.iterdir()) == [config]
    assert config.read_text() == original


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("config", ["approvals: invalid", "approvals: {deny: [17]}"])
def test_unreadable_deny_rules_block_before_execution(tmp_path: Path, config: str) -> None:
    world = World(tmp_path, config)
    world.state.approvals.yolo = True
    result = world.call("touch should-not-run")
    assert "approvals.deny rules could not be read" in result["error"]
    assert not (world.work / "should-not-run").exists()
    assert world.config_text == config
