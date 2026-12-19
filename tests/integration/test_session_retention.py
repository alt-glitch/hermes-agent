"""Opt-in to automatic history deletion belongs to one profile across all clients."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.integration.rpc_slash import TABLE as TERMINAL

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.gateway.inbound.slash_host import TABLE as CHAT
from hermes.slash.dispatch import dispatch
from hermes.slash.registry import Surface


def command(root: Path, option: str, surface: Surface = Surface.CLI, **env: str) -> str:
    """`/autoprune` in a chat's table or the terminal UI's (its server's `commands.run`), on a host that holds only
    the profile: the answer never opens the session store."""
    host = SimpleNamespace(home=Home.at(root), environ=env, surface=surface)
    table = CHAT if surface is Surface.GATEWAY else TERMINAL
    return dispatch("/autoprune " + option, host, table).plain().strip()


def test_answer_is_shared_reversible_and_confined_to_the_current_profile(tmp_path: Path) -> None:
    home = tmp_path / "profiles/work"
    home.mkdir(parents=True)
    store = ConfigStore(home)
    store.config_path.write_text("sessions:\n  retention_days: 42 # keep this comment\n")
    assert "off (default), retention 42 days" in command(home, "status")
    assert "ask again in a week" in command(home, "later", Surface.GATEWAY)
    assert store.user() == {"sessions": {"retention_days": 42}}
    path = home / ".auto_prune_prompt.json"
    assert json.loads(path.read_text())["snoozed_until"] > 0
    assert "is on:" in command(home, "yes")
    assert not path.exists() and store.user()["sessions"]["auto_prune"] is True
    assert "is on (your setting)" in command(home, "status", Surface.GATEWAY)
    assert "is off and" in command(home, "disable", Surface.GATEWAY)
    assert store.user()["sessions"] == {"retention_days": 42, "auto_prune": False}
    assert "# keep this comment" in store.config_path.read_text()
    assert not (tmp_path / "config.yaml").exists()
    assert not (home / "state.db").exists()


@pytest.mark.parametrize("option", ["on", "later", "off"])
def test_admin_policy_wins_and_a_broken_policy_never_grants_deletion(tmp_path: Path, option: str) -> None:
    policy = tmp_path / "admin"
    policy.mkdir()
    config = policy / "config.yaml"
    config.write_text("sessions:\n  auto_prune: false\n")
    assert "set by your administrator" in command(tmp_path, option, HERMES_MANAGED_DIR=str(policy))
    config.write_text("sessions: [")
    assert "Could not" in command(tmp_path, option, HERMES_MANAGED_DIR=str(policy))
    assert not (tmp_path / "config.yaml").exists()
    assert not (tmp_path / ".auto_prune_prompt.json").exists()


def test_handed_off_profile_accepts_no_pruning_commands(tmp_path: Path) -> None:
    folder = tmp_path / "profiles_run_elsewhere"
    folder.mkdir()
    (folder / "default.json").write_text("{}")
    assert "runs elsewhere" in command(tmp_path, "on")
    assert "runs elsewhere" in command(tmp_path, "later")
    assert not (tmp_path / "config.yaml").exists()
    assert not (tmp_path / ".auto_prune_prompt.json").exists()


@pytest.mark.parametrize("days", ["-1", "[]", "3.5", "false", ".inf", "null", "99999999999999999999"])
def test_a_broken_window_cannot_enable_pruning_but_opt_out_still_works(tmp_path: Path, days: str) -> None:
    config = tmp_path / "config.yaml"
    original = f"sessions:\n  retention_days: {days}\n"
    config.write_text(original)
    assert "Could not" in command(tmp_path, "on")
    assert config.read_text() == original
    assert "is off and" in command(tmp_path, "off")
    assert ConfigStore(tmp_path).user()["sessions"]["auto_prune"] is False


def test_profile_values_cannot_take_over_an_administrator_choice(tmp_path: Path) -> None:
    policy = tmp_path / "admin"
    policy.mkdir()
    (policy / "config.yaml").write_text('sessions:\n  auto_prune: "${POLICY}"\n')
    (policy / ".env").write_text("POLICY=false\n")
    (tmp_path / ".env").write_text("POLICY=true\n")
    env = {"HERMES_MANAGED_DIR": str(policy)}
    assert "is off, set by your administrator" in command(tmp_path, "on", **env)
    assert not (tmp_path / "config.yaml").exists()


@pytest.mark.parametrize("replacement", ["auto_prune: false", "retention_days: 1"])
def test_a_late_yes_cannot_change_a_new_decision_or_shorten_the_offer(tmp_path: Path, replacement: str) -> None:
    from hermes.core.config import retention
    from hermes.core.profiles.ownership import ProfileOwner

    owner = ProfileOwner.bind(tmp_path)
    shown = retention.choice(tmp_path, {})
    text = f"sessions:\n  {replacement}\n"
    config = tmp_path / "config.yaml"
    config.write_text(text)
    with pytest.raises(ValueError):
        retention.save(owner, {}, True, offered_days=shown.days)
    assert config.read_text() == text


def test_snooze_cannot_follow_a_link_to_the_profile_config(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    original = "sessions:\n  retention_days: 47\n"
    config.write_text(original)
    (tmp_path / ".auto_prune_prompt.json").symlink_to(config)
    message = command(tmp_path, "later")
    assert config.read_text() == original
    assert "Could not" in message


def test_admin_environment_wins_for_user_and_managed_windows(tmp_path: Path) -> None:
    policy = tmp_path / "admin"
    policy.mkdir()
    (tmp_path / ".env").write_text("DAYS=1\n")
    (policy / ".env").write_text("DAYS=365\n")
    cfg = 'sessions:\n  retention_days: "${DAYS}"\n'
    (tmp_path / "config.yaml").write_text(cfg)
    assert "retention 365 days" in command(tmp_path, "status", HERMES_MANAGED_DIR=str(policy))
    (policy / "config.yaml").write_text(cfg)
    assert "retention 365 days" in command(tmp_path, "status", HERMES_MANAGED_DIR=str(policy))


def test_snooze_and_decisions_serialize_across_simultaneous_offers(tmp_path: Path) -> None:
    from hermes.core.config import retention
    from hermes.core.profiles.ownership import ProfileOwner

    owner = ProfileOwner.bind(tmp_path)
    retention.later(owner, {}, offered_days=90)
    with pytest.raises(ValueError):
        retention.save(owner, {}, True, offered_days=90)
    assert not (tmp_path / "config.yaml").exists()
    retention.save(owner, {}, False)
    with pytest.raises(ValueError):
        retention.later(owner, {}, offered_days=90)
    assert not (tmp_path / ".auto_prune_prompt.json").exists()
