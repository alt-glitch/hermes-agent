"""Two model limits make different promises about the user's configured fallback."""

import time
from pathlib import Path

import pytest
from main_tree import requires_main
from test_model_recovery_vs_main import (
    CODEX,
    CODEX_AUTH,
    CODEX_ENV,
    FALLBACK,
    NO_CYCLES,
    OK,
    Case,
    check,
    nous_case,
    run,
)
from tests.e2e.failing_provider import requests

pytestmark = requires_main
CODEX_LIMIT = {"status": 400, "body": {"error": {
    "message": "The 'gpt-6-sol' model is not supported when using Codex with a ChatGPT account."}}}
NOUS_LIMIT = {"status": 402, "body": {"error": {
    "message": "Usage limit reached. Try again in 5 hours", "code": "usage_window_and_credits_exhausted",
    "display_message": "Plan allowance reached. Retry later."}}}


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("provider", ["openai-codex", "nous"])
def test_a_model_exclusion_can_use_the_backup_but_a_plan_limit_requires_user_action(
        tmp_path: Path, fallback: bool, provider: str) -> None:
    config = FALLBACK if fallback else NO_CYCLES
    if provider == "nous":
        scenario = nous_case([NOUS_LIMIT, OK], config=config)
        model, kind, duration = "deepseek/deepseek-v4.1-flash", "window", 5 * 3600
        expected = [(model, 402)]
    else:
        scenario = Case(CODEX + config, CODEX_ENV, [CODEX_LIMIT, OK], CODEX_AUTH)
        model, kind, duration = "gpt-6-sol", "entitlement", 365 * 86400
        expected = [(model, 400), ("backup-model", 200)] if fallback else [(model, 400)]
    results = []
    for side in ("main", "ours"):
        result = run(side, tmp_path, scenario)
        ended = time.time()
        # `sent` rows are (key, model, stream, stream_options, status, client): the model and the status it got
        sent = [(model_sent, status) for _key, model_sent, _stream, _options, status, _client in result["sent"]]
        assert sent == expected
        assert not result["tokens"]
        assert result["exit"] == (0 if len(expected) == 2 else 2)
        if provider == "nous":
            assert result["stdout"].startswith("Plan allowance reached. Retry later.\n\n")
        row, = result["auth"]["credential_pool"][provider]
        assert row.get("last_status") is None and row["model_cooldown_kinds"] == {model: kind}
        # The client computes its reset after receiving the refusal and before returning.
        # Check each absolute clock against its own run, then compare both policy durations.
        received = next(r["at"] for r in requests(tmp_path / side / "requests.jsonl") if r.get("turn"))
        assert received + duration <= row["model_cooldowns"][model] <= ended + duration
        row["model_cooldowns"][model] = duration
        results.append(result)
    check(*results)
