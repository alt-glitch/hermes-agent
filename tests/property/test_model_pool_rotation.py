"""Rotation terminates: a run of failures walks each usable credential once, then reports none left.

A pool of API-key rows on one ``auth.json``, some already benched with a cooldown still running. A generated
run of failures that bench a key (429 rate limit, 402 billing, 401 auth) is applied the way the turn loop
applies them: each failure names the credential that was in use and asks for the next one.

* No credential is handed out twice in one walk, and no row whose cooldown is still running is handed out.
* The walk ends with ``None`` after exactly as many rotations as there were usable rows.
* Every credential the walk used is benched in ``auth.json`` afterwards.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from hypothesis import given, settings, strategies as st

PROVIDER = "openrouter"
FAILURES = [429, 402, 401]


def _row(n: int, benched: bool) -> dict:
    row = {"id": f"k{n}", "label": f"key-{n}", "auth_type": "api_key", "priority": n, "source": "manual",
           "access_token": f"sk-or-v1-k{n}{'x' * 48}", "base_url": "https://openrouter.ai/api/v1"}
    if benched:
        row.update(last_status="exhausted", last_status_at=time.time() - 30, last_error_code=429,
                   last_error_reason="rate_limited", last_error_reset_at=time.time() + 3600)
    return row


@settings(max_examples=60, deadline=None)
@given(benched=st.lists(st.booleans(), min_size=1, max_size=5), failures=st.lists(st.sampled_from(FAILURES), min_size=8,
                                                                                   max_size=8))
def test_a_run_of_failures_walks_each_usable_key_once(benched, failures):
    home = Path(os.environ["HERMES_HOME"])
    rows = [_row(n, b) for n, b in enumerate(benched)]
    (home / "auth.json").write_text(json.dumps({"version": 1, "providers": {}, "credential_pool": {PROVIDER: rows}}))
    usable = {r["id"] for r in rows if "last_status" not in r}

    from agent.credential_pool import load_pool

    pool = load_pool(PROVIDER)
    current = pool.select()
    walked = []
    for status in failures:
        if current is None:
            break
        walked.append(current.id)
        current = pool.mark_exhausted_and_rotate(status_code=status, credential_id=current.id)

    assert current is None, f"still rotating after {len(failures)} failures: {walked} then {current.id}"
    assert len(walked) == len(set(walked)), f"a key was handed out twice: {walked}"
    assert set(walked) == usable, (walked, usable)
    stored = {r["id"]: r for r in json.loads((home / "auth.json").read_text())["credential_pool"][PROVIDER]}
    assert all(stored[i].get("last_status") == "exhausted" for i in walked), stored
