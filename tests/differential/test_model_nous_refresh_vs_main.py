"""A Nous inference login can still be valid but close enough to expiry to refresh before the call."""

from pathlib import Path

import pytest
from main_tree import requires_main
from test_model_recovery_vs_main import OK, check, nous_case, run
from tests.e2e.failing_provider import requests

pytestmark = requires_main


@pytest.mark.parametrize("age,override", [(2100, ""), (3490, ""), (4010, ""), (3500, "1")])
def test_inference_starts_after_one_refresh_of_a_short_or_expired_grant(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age: int, override: str) -> None:
    if override:
        monkeypatch.setenv("HERMES_NOUS_MIN_KEY_TTL_SECONDS", override)
    scenario = nous_case([OK], renew=True, age=age)
    assert scenario.tokens
    fresh = scenario.tokens[0]["body"]["access_token"]
    results = []
    for side in ("main", "ours"):
        result = run(side, tmp_path, scenario)
        assert result["tokens"] == [
            ("portal.nousresearch.com", "/api/oauth/token", "refresh_token", "rt-nous-1", 200)], side
        assert [entry[0] for entry in result["sent"]] == [fresh]
        sequence = [r for r in requests(tmp_path / side / "requests.jsonl") if r.get("turn") or r.get("token")]
        assert len(sequence) == 2 and sequence[0]["token"] and sequence[1]["turn"]
        assert result["auth"]["providers"]["nous"]["refresh_token"] == "rt-nous-2"
        results.append(result)
    check(*results)
