"""Quick and messaging setup by the same step protocol available to every client."""

import os
import sys
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.flow import Wizard
from hermes.services.setup.steps import (
    Cancel,
    Checked,
    Checklist,
    Confirmed,
    Done,
    Keyed,
    Masked,
    Outcome,
    Picked,
    Step,
    Text,
    Typed,
)
from hermes.services.setup.wizard import Request


def pick(step: Step | Done, *labels: str) -> Checked:
    assert isinstance(step, Step) and isinstance(step.ask, Checklist), step
    found = []
    for label in labels:
        indices = [i for i, item in enumerate(step.ask.items) if label in item]
        assert len(indices) == 1, (label, step.ask.items)
        found.extend(indices)
    return Checked(frozenset(found))


def test_quick_only_missing_answers_retry_and_skip(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    store.env_path.write_text("OPENROUTER_API_KEY=existing-router\nEXA_API_KEY=existing-web\n")
    wizard = start(tmp_path, {"PARALLEL_API_KEY": "existing-env"}, Request.QUICK)
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Checklist)
    assert all("Exa API key" not in item and "Parallel API key" not in item for item in step.ask.items)
    step = wizard.answer(pick(step, "FAL API key", "Krea API key"))
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    step = wizard.answer(Keyed(Secret("fal-private")))
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    step = wizard.answer(Keyed(Secret("")))
    step = wizard.answer(pick(step, "Telegram"))
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    step = wizard.answer(Keyed(Secret("bad-token")))
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    assert "BotFather" in repr(step) and "bad-token" not in repr(step)
    token = "1000:" + "a" * 35
    step = wizard.answer(Keyed(Secret(token)))
    assert isinstance(step, Step) and isinstance(step.ask, Text)
    step = wizard.answer(Typed("x"))
    assert "numeric" in repr(step)
    step = wizard.answer(Typed("123,456"))
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    step = wizard.answer(Keyed(Secret("https://user:private@example.invalid")))
    assert isinstance(step, Step) and step.key == "offer"
    assert "Image Generation" in repr(step) and "Video Generation" in repr(step)
    assert token not in repr(step) and "private" not in repr(step)
    assert isinstance(wizard.answer(Picked(1)), Done)
    assert store.env().raw == {"OPENROUTER_API_KEY": "existing-router", "EXA_API_KEY": "existing-web",
                               "FAL_KEY": "fal-private", "TELEGRAM_BOT_TOKEN": token,
                               "TELEGRAM_ALLOWED_USERS": "123,456", "TELEGRAM_PROXY": "https://user:private@example.invalid"}
    assert not (tmp_path / "auth.json").exists()
    assert "private" not in store.config_path.read_text()


@pytest.mark.parametrize("full", (False, True))
def test_blank_slate_seeds_essential_or_full_catalog(tmp_path: Path, full: bool) -> None:
    bundle, home = tmp_path / "bundled", tmp_path / "profile"
    home.mkdir()
    for name in ("hermes-agent", "field-notes"):
        folder = bundle / "reference" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: test\n---\nRead {name}.\n")
    marker = home / ".no-bundled-skills"
    if full:
        marker.touch()
    wizard = start(home, {"HERMES_BUNDLED_SKILLS": str(bundle)})
    for answer in (Picked(4), Picked(2), Keyed(Secret("sk-or-v1-test")), Picked(0), Picked(0), Picked(0),
                   Picked(1), Confirmed(full), Confirmed(False), Confirmed(False), Confirmed(False), Confirmed(False)):
        step = wizard.answer(answer)
    assert isinstance(step, Step) and step.key == "offer"
    assert "Image Generation (OpenRouter)" in repr(step) and "Video Generation (OpenRouter)" in repr(step)
    assert isinstance(wizard.answer(Picked(1)), Done)
    assert marker.exists() != full
    assert (home / "skills/reference/hermes-agent/SKILL.md").is_file()
    assert (home / "skills/reference/field-notes/SKILL.md").is_file() == full


def finish(wizard: Wizard) -> str:
    step = wizard.now
    text = repr(step)
    if isinstance(step, Step) and step.key == "gateway.background":
        step = wizard.answer(Confirmed(False))
    assert isinstance(step, Done) and step.outcome is Outcome.COMPLETED, step
    return text


def test_gateway_validates_and_saves_fields_together(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    wizard = start(tmp_path, {}, Request.SECTION_GATEWAY)
    step = wizard.answer(pick(wizard.now, "Slack"))
    assert isinstance(step, Step) and isinstance(step.ask, Masked)
    step = wizard.answer(Keyed(Secret("invalid-hidden")))
    assert "xoxb-" in repr(step) and "invalid-hidden" not in repr(step)
    wizard.answer(Keyed(Secret("xoxb-private")))
    wizard.answer(Keyed(Secret("xapp-private")))
    wizard.answer(Typed("CABC"))
    wizard.answer(Typed(""))
    wizard.answer(Typed("UABC"))
    assert not store.env_path.exists()
    store.set_secret("UNRELATED_TOKEN", "untouched")
    step = wizard.answer(Typed("CABC"))
    assert "private" not in repr(step)
    finish(wizard)
    assert store.env().raw == {"SLACK_BOT_TOKEN": "xoxb-private", "SLACK_APP_TOKEN": "xapp-private",
                               "SLACK_ALLOWED_CHANNELS": "CABC", "SLACK_ALLOWED_USERS": "UABC",
                               "SLACK_HOME_CHANNEL": "CABC", "UNRELATED_TOKEN": "untouched"}
    assert "private" not in store.config_path.read_text()
    wizard = start(tmp_path, {}, Request.SECTION_GATEWAY)
    menu = wizard.now
    assert isinstance(menu, Step) and isinstance(menu.ask, Checklist)
    assert menu.ask.selected == pick(menu, "Slack").indices
    step = wizard.answer(Checked(menu.ask.selected))
    assert isinstance(step, Step) and step.key == "gateway.edit"
    wizard.answer(Picked(2))
    finish(wizard)
    assert store.user()["slack"]["enabled"] is False and store.env().raw["SLACK_BOT_TOKEN"] == "xoxb-private"


def test_gateway_cancel_partial_conflict_and_relay(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    for answer in (Cancel(), Keyed(Secret(""))):
        wizard = start(tmp_path, {}, Request.SECTION_GATEWAY)
        wizard.answer(pick(wizard.now, "Slack"))
        wizard.answer(Keyed(Secret("xoxb-bot")))
        step = wizard.answer(answer)
        if isinstance(answer, Cancel):
            assert isinstance(step, Done) and step.outcome is Outcome.CANCELLED
        else:
            assert "is required" in finish(wizard)
        assert not store.env_path.exists()
    wizard = start(tmp_path, {}, Request.SECTION_GATEWAY)
    wizard.answer(pick(wizard.now, "Mattermost"))
    wizard.answer(Keyed(Secret("before-conflict")))
    store.set_secret("MATTERMOST_TOKEN", "other-editor")
    wizard.answer(Typed("https://example.invalid"))
    wizard.answer(Typed("allow"))
    wizard.answer(Typed(""))
    assert "changed while" in finish(wizard)
    assert store.env().raw == {"MATTERMOST_TOKEN": "other-editor"}
    wizard = start(tmp_path, {"GATEWAY_RELAY_URL": "wss://example.invalid"}, Request.SECTION_GATEWAY)
    assert "Team Gateway disables direct messaging" in finish(wizard)


def test_gateway_policies_are_scoped_to_the_selected_platform(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    wizard = start(tmp_path, {}, Request.SECTION_GATEWAY)
    wizard.answer(pick(wizard.now, "Telegram"))
    wizard.answer(Keyed(Secret("1203:" + "z" * 32)))
    wizard.answer(Keyed(Secret("")))
    wizard.answer(Typed(""))
    step = wizard.answer(Typed(""))
    assert isinstance(step, Step) and step.key == "gateway.access"
    wizard.answer(Picked(2))
    finish(wizard)
    assert store.user()["telegram"]["unauthorized_dm_behavior"] == "decline"
    assert set(store.env().raw) == {"TELEGRAM_BOT_TOKEN"}


def test_gateway_reviews_the_exact_shipped_platform_before_it_is_enabled(tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    for approval in ("", "homeassistant"):
        wizard = start(tmp_path, {}, Request.SECTION_GATEWAY)
        step = wizard.answer(pick(wizard.now, "homeassistant"))
        assert isinstance(step, Step) and step.key == "gateway.plugin.confirm"
        assert "HASS_TOKEN" in repr(step) and "same permissions" in repr(step)
        assert not (tmp_path / "plugins/homeassistant").exists()
        step = wizard.answer(Typed(approval))
        if not approval:
            finish(wizard)
            assert not (tmp_path / "plugins/homeassistant").exists()
    assert isinstance(step, Step) and step.key == "setup.key.HASS_TOKEN" and isinstance(step.ask, Masked)
    wizard.answer(Keyed(Secret("hass-private")))
    wizard.answer(Typed("https://example.invalid"))
    wizard.answer(Typed("approved"))
    wizard.answer(Typed(""))
    finish(wizard)
    assert store.env().raw["HASS_TOKEN"] == "hass-private"
    assert store.env().raw["HASS_URL"] == "https://example.invalid"
    assert "homeassistant" in store.user()["plugins"]["enabled"]
    assert "hass-private" not in store.config_path.read_text()


@pytest.mark.skipif(os.name != "posix", reason="The terminal harness uses termios.")
def test_gateway_setup_completes_from_a_real_terminal(tmp_path: Path) -> None:
    from tests.e2e.repl_pty import Terminal

    env = {"PATH": os.environ["PATH"], "HERMES_HOME": str(tmp_path), "HOME": str(tmp_path),
           "TERM": "xterm-256color", "LANG": "C.UTF-8"}
    argv = [str(Path(sys.executable).with_name("hermes")), "gateway", "setup"]
    with Terminal.spawn(argv, env=env, cwd=tmp_path) as term:
        term.wait_text("Select platforms to configure", timeout=10)
        term.type(" \r")
        term.wait_text("MATTERMOST_TOKEN:", timeout=6)
        term.type("private-mattermost\r")
        term.wait_text("MATTERMOST_URL:", timeout=6)
        term.type("https://example.invalid\r")
        term.wait_text("MATTERMOST_ALLOWED_USERS:", timeout=6)
        term.type("owner\r")
        term.wait_text("MATTERMOST_HOME_CHANNEL:", timeout=6)
        term.type("test-channel\r")
        term.wait_for(lambda t: b"Run Hermes in the background" in t.raw or b"configuration complete!" in t.raw,
                      timeout=6, what="background service choice or setup complete")
        if b"Run Hermes in the background" in term.raw:
            term.press("enter")
        assert term.wait_exit(10) == 0
        assert b"Mattermost configured." in term.raw and b"private-mattermost" not in term.raw
    assert ConfigStore(tmp_path).env().raw == {"MATTERMOST_URL": "https://example.invalid",
                                             "MATTERMOST_TOKEN": "private-mattermost",
                                             "MATTERMOST_ALLOWED_USERS": "owner",
                                             "MATTERMOST_HOME_CHANNEL": "test-channel"}
