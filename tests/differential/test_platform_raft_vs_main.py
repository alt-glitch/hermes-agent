"""Raft against `main`, in `main`'s own interpreter: which wakes and activity events the endpoint takes.

1,500 generated wake payloads and 1,500 activity events go through `main`'s `_has_content_field`,
its wake-id lookup and `_validate_activity_event`, and the rewrite's `has_content`, `wake` and
`activity`: the same payloads are refused as content-bearing, the same wake ids are chosen, and the
same activity events are accepted (with the same stored form, truncation included) or refused with the
same reason. One intended difference: an unhashable `status` (an object) crashed `main`'s check with a
`TypeError` whose text it answered with; the rewrite refuses it as "status must be ok|error".

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import random
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway.platforms.raft import activity, has_content, wake

_MAIN = r"""
import json, sys
from plugins.platforms.raft import adapter as a
cases = json.load(sys.stdin)
out = {"content": [a._has_content_field(p) for p in cases["wakes"]],
       "ids": [str(next((p.get(k) for k in a._WAKE_ID_KEYS if p.get(k)), None)) for p in cases["wakes"]],
       "activity": []}
for event in cases["activity"]:
    try:
        out["activity"].append(["ok", a._validate_activity_event(event)])
    except ValueError as error:
        out["activity"].append(["error", str(error)])
    except TypeError:
        out["activity"].append(["error", "<crash>"])
print(json.dumps(out))
"""

KEYS = ["eventId", "attemptId", "messageId", "delivery_id", "wake_id", "id", "at", "text", "Body", "meta", "preview"]
FIELDS = ["schema", "eventId", "sessionId", "hookEventName", "status", "occurredAt", "toolName", "toolInput",
          "toolOutput", "truncated", "errorClass", "durationMs", "extra"]
VALUES: list[Any] = ["raft-activity.v1", "ok", "error", "e1", "s:1", "bad\nvalue", "", None, True, 3, -1, 2.5,
                     "x" * 5000, {"a": 1}, "y" * 121, "2026-12-01T10:00:00Z"]


def _wake(rng: random.Random) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key in rng.sample(KEYS, rng.randint(0, 4)):
        found[key] = rng.choice(["e1", "", None, 0, {"text": "x"}, [{"snippet": 1}], {"ok": 1}])
    return found


def _activity(rng: random.Random) -> dict[str, Any]:
    found: dict[str, Any] = {"schema": "raft-activity.v1", "eventId": "e1", "sessionId": "s1",
                             "hookEventName": "PreToolUse", "status": "ok", "occurredAt": "2026-12-01T10:00:00Z"}
    for key in rng.sample(FIELDS, rng.randint(0, 3)):
        found[key] = rng.choice(VALUES)
    return found


def _mine(event: dict[str, Any]) -> list[Any]:
    try:
        return ["ok", activity(event)]
    except ValueError as error:
        return ["error", str(error)]


@requires_baseline
def test_wakes_and_activity_are_taken_as_main_takes_them() -> None:
    rng = random.Random(2)
    cases = {"wakes": [_wake(rng) for _ in range(1500)], "activity": [_activity(rng) for _ in range(1500)]}
    main = run_baseline(_MAIN, cases)
    assert main["content"] == [has_content(p) for p in cases["wakes"]]
    chosen = [wake(p, "default").message_id for p in cases["wakes"]]
    assert [m for m in main["ids"] if m != "None"] == [c for c, m in zip(chosen, main["ids"], strict=True)
                                                       if m != "None"]
    mine = [_mine(e) for e in cases["activity"]]
    crashed = [i for i, (state, why) in enumerate(main["activity"]) if why == "<crash>"]
    assert all(mine[i][0] == "error" for i in crashed)
    assert [m for i, m in enumerate(main["activity"]) if i not in crashed] == [
        m for i, m in enumerate(mine) if i not in crashed]
