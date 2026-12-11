"""GD-12 (rate-limit / Retry-After parsing and honoring) for Discord's REST answers.

Invariants: whatever a 429 carries (the JSON body's `retry_after`, the `Retry-After` and
`X-RateLimit-Reset-After` headers, in any shape), reading it never raises and the wait is absent or
finite in [0, 3600]; the body's value wins when it is a usable number (Discord gives fractions
there and whole seconds in the header); the pacing the client learns from it is finite too.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-12): `main`'s
`_extract_discord_retry_after` passed `inf` through `max(1.0, ·)` and the typing loop slept on it;
a body `{"retry_after": 1e400}` parses to `inf` in Python's JSON, which the `@example` feeds.
"""

import asyncio
import contextlib
import json
import math

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.platforms.http_client import Reply
from hermes.gateway.platforms.discord.rest import Rest, refusal
from hermes.gateway.platforms.http_client import Reply

VALUES = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True, allow_infinity=True),
                   st.text(max_size=12), st.sampled_from(["1e400", "inf", "-1", "0.25", "  3 ", "NaN"]),
                   st.lists(st.integers(), max_size=2), st.dictionaries(st.text(max_size=3), st.integers(), max_size=2))
HEADERS = st.one_of(st.none(), st.text(max_size=12), st.sampled_from(["2", "1e400", "Infinity", "-5", "1.5"]))


def _body(value: object) -> bytes:
    try:
        return json.dumps({"message": "You are being rate limited.", "retry_after": value, "global": False},
                          allow_nan=True).encode()
    except (TypeError, ValueError):
        return b"{\"retry_after\": [}"


@settings(max_examples=2000, deadline=None)
@given(VALUES, HEADERS, HEADERS, st.sampled_from([429, 403, 400, 500]))
@example(1e400, "2", None, 429)
@example(None, "1e400", "Infinity", 429)
def test_any_wait_hint_is_finite_and_capped(value: object, retry: str | None, reset: str | None, status: int) -> None:
    headers = {k: v for k, v in (("retry-after", retry), ("x-ratelimit-reset-after", reset)) if v is not None}
    raw = b'{"retry_after": 1e400}' if value == 1e400 else _body(value)
    reply = Reply(status, headers, raw)
    found = refusal(reply)
    wait = found.retry_after
    if status != 429:
        assert wait is None
    elif wait is not None:
        assert math.isfinite(wait.seconds) and 0 <= wait.seconds <= 3600
    if status == 429 and isinstance(value, int | float) and not isinstance(value, bool) \
            and math.isfinite(value) and 0 <= value <= 3600:
        assert wait is not None and wait.seconds == float(value)
    result = found.result()
    assert result.retry_after == (wait if status == 429 else None)


@settings(max_examples=300, deadline=None)
@given(VALUES, HEADERS)
def test_the_pacing_learned_from_an_answer_is_finite(value: object, remaining_reset: str | None) -> None:
    now = [1000.0]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    rest = Rest(Secret("token"), "http://127.0.0.1:9", clock=lambda: now[0], sleep=sleep)
    headers = {"x-ratelimit-remaining": "0"} | ({"x-ratelimit-reset-after": remaining_reset} if remaining_reset else {})
    rest._learn("POST /channels/1/messages", Reply(429, headers, _body(value)))
    assert all(math.isfinite(t) and t <= now[0] + 3600 for t in rest._open_at.values())

    async def probe() -> None:
        with contextlib.suppress(Exception):
            await rest.call("POST", "/channels/1/messages", body={})

    asyncio.run(probe())
    assert all(math.isfinite(s) and 0 <= s <= 3600 for s in slept)
