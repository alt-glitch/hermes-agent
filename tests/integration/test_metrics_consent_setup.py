"""The shared-metrics offer at the end of `hermes setup`, driven as the desktop and the RPC server drive
setup (`start`, then one answer per step). It reads the profile's answer the way every surface does
(`Consent`, `main`'s `consent_state`): a profile that answered is never asked, whatever it answered and
whether or not `offer_version` was written; an old "No thanks" is asked once more with the reason, and
leaving that second asking keeps it; leaving a first asking records nothing and setup still completes
(`main`'s `offer_consent_if_undecided` / `offer_consent`)."""

from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.core.metrics import REASK_NOTE
from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.steps import Answer, Cancel, Choice, Done, Keyed, Outcome, Picked, Step

OPENROUTER = 2
OWN_KEY = [Picked(2), Picked(OPENROUTER), Keyed(Secret("sk-or-v1-test")), Picked(0), Picked(2)]


def _run(home: Path, telemetry: str, answers: list[Answer]) -> tuple[list[Step], Done]:
    if telemetry:
        (home / "config.yaml").write_text(telemetry)
    wizard = start(home, {"HOME": str(home / "user")}, None)
    steps: list[Step] = []
    step = wizard.now
    for answer in answers:
        assert isinstance(step, Step), f"ended early: {step}"
        steps.append(step)
        step = wizard.answer(answer)
    assert isinstance(step, Done), f"still asking: {step}"
    return steps, step


def _shared(home: Path) -> object:
    return (ConfigStore(home).user().get("telemetry") or {}).get("shared_metrics")


@pytest.mark.parametrize("answered", [
    {"enabled": True, "send": False},                      # collect-only, written before offer_version
    {"enabled": True, "send": True},
    {"enabled": False, "send": False, "offer_version": 2},
])
def test_an_answered_profile_is_not_asked(tmp_path: Path, answered: dict) -> None:
    text = "telemetry:\n  shared_metrics:\n" + "".join(f"    {k}: {str(v).lower()}\n" for k, v in answered.items())
    steps, done = _run(tmp_path, text, OWN_KEY)
    assert done.outcome is Outcome.COMPLETED
    assert not any(isinstance(s.ask, Choice) and s.ask.title == "Help improve Hermes?" for s in steps)
    assert _shared(tmp_path) == answered


def test_an_old_no_thanks_is_asked_once_more_and_leaving_keeps_it(tmp_path: Path) -> None:
    old = "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n"
    steps, done = _run(tmp_path, old, [*OWN_KEY, Cancel()])
    offer = steps[-1].ask
    assert isinstance(offer, Choice) and offer.title == "Help improve Hermes?" and offer.default == 1
    assert offer.description.startswith(REASK_NOTE)
    assert done.outcome is Outcome.COMPLETED
    assert any('Kept "No thanks".' in line.text for line in done.said)
    assert _shared(tmp_path) == {"enabled": False, "send": False, "offer_version": 2}


def test_leaving_a_first_asking_records_nothing_and_setup_completes(tmp_path: Path) -> None:
    steps, done = _run(tmp_path, "", [*OWN_KEY, Cancel()])
    offer = steps[-1].ask
    assert isinstance(offer, Choice) and not offer.description.startswith(REASK_NOTE)
    assert done.outcome is Outcome.COMPLETED
    assert any("Not answered; Hermes will ask again." in line.text for line in done.said)
    assert _shared(tmp_path) is None
