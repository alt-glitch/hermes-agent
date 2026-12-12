"""Quick and messaging setup by the same step protocol available to every client."""

from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.steps import (
    Checked,
    Checklist,
    Confirmed,
    Done,
    Keyed,
    Masked,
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
