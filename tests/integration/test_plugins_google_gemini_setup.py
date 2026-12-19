"""The google port's Gemini key check in the setup wizard (`hermes model` / `hermes setup`), against the stand-in
Google (tests/integration/google_standin.py).

main's google plugin refused a free-tier Gemini API key during setup (`GeminiProfile.validate_setup_api_key`:
the tier probe reads `x-ratelimit-limit-requests-per-day` on a generateContent answer; 1000 or less a day is the
free tier, a success without it is paid) and printed why, saving no provider; a paid key, or a probe that cannot
tell (an error answer), goes on.
"""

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
