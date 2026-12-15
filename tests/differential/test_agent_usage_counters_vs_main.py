"""What a reply's cached prompt tokens add to the session's counters, against `main` (harness item 66).

`main` (`agent/usage_pricing.py` `normalize_usage`) stores `input_tokens` as the prompt tokens neither read from nor
written to the cache, with the cache's reads and writes in their own columns: Chat Completions and Responses
totals include the cache's part, so it is subtracted; Anthropic reports the uncached input apart. Reports then
add the buckets back up (`input + cache_read + cache_write`), so an inclusive `input_tokens` counted the cache
twice.

`hermes -z` through both trees against the scripted provider (`tests/differential/oneshot.py`), the provider
reporting cache reads and writes; the sessions row's counters and the `--usage-file` report are compared.
"""

import sqlite3
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.test_agent_oneshot_vs_main import report

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

COUNTERS = ("api_call_count", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
            "reasoning_tokens")
CASES = {
    "chat_cache_read": ([{"text": "hello there", "cached": 4}], ""),
    "chat_cache_read_and_write": ([{"text": "hello there", "cached": 3, "cache_write": 5}], ""),
    "chat_tool_round": ([{"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}], "cached": 6},
                         {"text": "read it", "cached": 8, "cache_write": 2}], ""),
}


def counters(root: Path, side: str) -> list[tuple[int, ...]]:
    with sqlite3.connect(root / side / "home" / "state.db") as db:
        return db.execute(f"SELECT {', '.join(COUNTERS)} FROM sessions").fetchall()


@pytest.mark.parametrize("case", sorted(CASES))
def test_the_cache_is_counted_once_as_main_counts_it(tmp_path: Path, case: str) -> None:
    steps, config = CASES[case]
    args = ("--usage-file", "$HOME_DIR/../out/usage.json")
    for side in ("main", "ours"):
        code, _out, _requests = oneshot.invoke(side, tmp_path, "go", steps, config, lambda w: (w / "a.txt").write_text(
            "x\n"), args)
        assert code == 0
    main = counters(tmp_path, "main")
    assert main and main[0][3] > 0   # the provider's cache reads reached main's row
    assert counters(tmp_path, "ours") == main
    assert report(tmp_path, "ours") == report(tmp_path, "main")
