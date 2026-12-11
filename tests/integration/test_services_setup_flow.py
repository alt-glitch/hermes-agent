"""Setup driven as the desktop and the RPC server drive it: `start`, then one `answer` per step, no
terminal. The same answers leave the same files as `main`'s captured terminal run of the same scenario
(`contracts/setup/<scenario>.txt`), and branches another package builds end the step with words, never a
dead end.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.steps import (
    Answer,
    Cancel,
    Choice,
    Confirmed,
    Done,
    Keyed,
    Masked,
    Note,
    Outcome,
    Picked,
    Step,
    Text,
    Typed,
    YesNo,
)
from hermes.services.setup.wizard import Request

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "setup"
OPENROUTER = 2  # the provider menu's row (main's order)


def _file(scenario: str, name: str) -> str:
    """One file of `main`'s record, with the home path as `<HOME>`."""
    text = (CONTRACTS / f"{scenario}.txt").read_text()
    match = re.search(rf"^=== file {re.escape(name)} ===\n(.*?)(?=^=== |\Z)", text, re.M | re.S)
    assert match, name
    return match.group(1).rstrip("\n") + "\n"


def _run(home: Path, answers: list[Answer], request: Request = Request.SETUP) -> tuple[list[Step], Done]:
    wizard = start(home, {"HOME": str(home / "user")}, request)
    steps: list[Step] = []
    step = wizard.now
    for answer in answers:
        assert isinstance(step, Step), f"ended early: {step}"
        steps.append(step)
        step = wizard.answer(answer)
    assert isinstance(step, Done), f"still asking: {step}"
    return steps, step


def test_own_key_through_the_steps_writes_mains_files(tmp_path: Path) -> None:
    steps, done = _run(tmp_path, [
        Picked(2),  # Use my own API key
        Picked(OPENROUTER),
        Keyed(Secret("sk-or-v1-test")),
        Picked(0),  # the first model
        Picked(2),  # medium
        Picked(1),  # No thanks
    ])
    assert [type(s.ask) for s in steps] == [Choice, Choice, Masked, Choice, Choice, Choice]
    assert steps[0].ask == Choice("How do you want to power Hermes?", steps[0].ask.options)
    assert done.outcome is Outcome.COMPLETED and done.code == 0
    assert (tmp_path / "config.yaml").read_text() == _file("first-own-openrouter", "config.yaml")
    assert (tmp_path / ".env").read_text() == _file("first-own-openrouter", ".env")
    auth = json.loads((tmp_path / "auth.json").read_text())
    assert auth["active_provider"] is None
    assert "sk-or-v1-test" not in (tmp_path / "config.yaml").read_text()


def test_a_said_line_never_holds_the_key(tmp_path: Path) -> None:
    steps, done = _run(tmp_path, [Picked(2), Picked(OPENROUTER), Keyed(Secret("sk-or-v1-secret")), Picked(0),
                                  Picked(2), Picked(1)])
    said = [line.text for step in steps for line in step.said] + [line.text for line in done.said]
    assert not any("sk-or-v1-secret" in text for text in said)


def test_esc_at_the_chooser_writes_nothing(tmp_path: Path) -> None:
    _steps, done = _run(tmp_path, [Cancel()])
    assert done.outcome is Outcome.CANCELLED
    assert [line.text for line in done.said][-1].strip() == "Setup cancelled. Remaining sections were not changed."
    assert sorted(p.name for p in tmp_path.iterdir()) == []


@pytest.mark.parametrize("pick", [0, 1], ids=["free", "portal"])
def test_a_branch_this_build_lacks_says_so_and_offers_another_way(tmp_path: Path, pick: int) -> None:
    wizard = start(tmp_path, {}, Request.SETUP)
    step = wizard.answer(Picked(pick))
    assert isinstance(step, Step)
    said = " ".join(line.text for line in step.said)
    assert "not in this build of Hermes yet" in said
    while isinstance(step, Step) and isinstance(step.ask, Note):
        step = wizard.answer(Typed(""))
    assert isinstance(step, Step) and isinstance(step.ask, Choice)  # a menu again, never a dead end


def test_terminal_section_ssh_through_the_steps(tmp_path: Path) -> None:
    wizard = start(tmp_path, {"HOME": "/home/u", "USER": "u"}, Request.SECTION_TERMINAL)
    step = wizard.now
    asked: list[type] = []
    for answer in (Picked(3), Typed("box.example"), Typed("me"), Typed("2222"), Typed(""), Confirmed(False)):
        assert isinstance(step, Step)
        asked.append(type(step.ask))
        step = wizard.answer(answer)
    assert asked == [Choice, Text, Text, Text, Text, YesNo]
    assert isinstance(step, Done) and step.outcome is Outcome.COMPLETED
    env = (tmp_path / ".env").read_text().splitlines()
    assert "TERMINAL_SSH_HOST=box.example" in env and "TERMINAL_SSH_PORT=2222" in env
    assert "backend: ssh" in (tmp_path / "config.yaml").read_text()


def test_without_a_terminal_only_guidance(tmp_path: Path) -> None:
    wizard = start(tmp_path, {}, Request.SETUP, interactive=False)
    assert isinstance(wizard.now, Done) and wizard.now.outcome is Outcome.REFUSED and wizard.now.code == 0
    assert not (tmp_path / "config.yaml").exists()
