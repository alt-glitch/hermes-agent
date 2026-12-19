"""The google port's Gemini key check in the setup wizard (`hermes model` / `hermes setup`), against the stand-in
Google (tests/integration/google_standin.py).

main's google plugin refused a free-tier Gemini API key during setup (`GeminiProfile.validate_setup_api_key`:
the tier probe reads `x-ratelimit-limit-requests-per-day` on a generateContent answer; 1000 or less a day is the
free tier, a success without it is paid) and printed why, saving no provider; a paid key, or a probe that cannot
tell (an error answer), goes on.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.google_standin import StandIn

from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.steps import Choice, Done, Keyed, Picked, Step
from hermes.services.setup.wizard import Request

KEY = "AIzaSyGEMINIgeminiGEMINIgeminiGEMINI1234"


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[StandIn]:
    standin = StandIn()
    for name, value in standin.env().items():   # the plugin's HTTP client reads the process environment
        monkeypatch.setenv(name, value)
    try:
        yield standin
    finally:
        standin.close()


def pick_gemini_and_give(home: Path, key: str) -> Step | Done:
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("plugins:\n  enabled: [google]\n")
    wizard = start(home, {}, Request.MODEL)
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    [row] = [i for i, label in enumerate(step.ask.options) if label.startswith("Gemini API key")]
    step = wizard.answer(Picked(row))
    assert isinstance(step, Step)
    return wizard.answer(Keyed(Secret(key)))


@pytest.mark.parametrize("limit, verdict", [("1000", "free"), ("1500", "paid"), ("", "paid"), ("down", "unknown")])
def test_a_free_tier_key_is_refused_with_mains_words(tmp_path: Path, google: StandIn, limit: str,
                                                      verdict: str) -> None:
    google.api_keys = {KEY}
    if limit == "down":
        google.replies = [(503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "down"}})]
    else:
        google.tier_limit = limit
    home = tmp_path / "home"
    step = pick_gemini_and_give(home, KEY)
    said = [line.text for line in step.said]
    assert google.requests and google.requests[-1]["path"].endswith(":generateContent")
    if verdict == "free":
        assert isinstance(step, Done)
        assert "❌ This Gemini API key is on the free tier (limited daily requests for Gemini Flash models)." in said
        assert said[-1] == "Not saving Gemini as the default provider."
        assert "provider: gemini" not in (home / "config.yaml").read_text()
    else:
        assert isinstance(step, Step) and isinstance(step.ask, Choice)   # on to the model menu
        unknown = "  Tier check: could not verify (proceeding anyway)."
        assert ("  Tier check: paid ✓" if verdict == "paid" else unknown) in said


@pytest.mark.parametrize("model, levels", [("gemini-4-carbon", ("low", "medium", "high")),
                                           ("gemini-3.5-flash-lite", ("minimal", "low", "medium", "high"))])
def test_the_ultra_plan_offers_each_models_own_thinking_levels(tmp_path: Path, model: str,
                                                                levels: tuple[str, ...]) -> None:
    """main's google-ai-ultra declared setup_reasoning_efforts: `hermes model` offers exactly the model's levels."""
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("plugins:\n  enabled: [google]\n")
    (home / "auth.json").write_text(json.dumps({"version": 1, "credential_pool": {"google-ai-ultra": [{
        "id": "a1b2c3", "label": "ultra.user@example.com", "auth_type": "oauth", "priority": 0,
        "source": "manual:loopback_pkce", "access_token": "ya29.signed-in", "google_sub": "1100223344"}]}}))
    wizard = start(home, {}, Request.MODEL)
    step = wizard.now
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    [row] = [i for i, label in enumerate(step.ask.options) if label.startswith("Google AI Ultra plan")]
    step = wizard.answer(Picked(row))
    assert isinstance(step, Step) and isinstance(step.ask, Choice)
    step = wizard.answer(Picked(step.ask.options.index(model)))
    assert isinstance(step, Step) and isinstance(step.ask, Choice) and step.ask.title == "Select reasoning effort:"
    assert step.ask.options[:-2] == levels
