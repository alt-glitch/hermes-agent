"""GD-12 (rate-limit / Retry-After parsing and honoring) for Mattermost's REST answers.

Invariants: whatever a 429 carries in `Retry-After` or `X-Ratelimit-Reset` (seconds to the reset),
reading it never raises and the wait is absent or finite in [0, 3600]; `Retry-After` wins when it is
usable; an answer that is not a 429 carries no wait. `main` swallowed every refusal (`_api` returned
`{}`), so a 429 was a lost post; the `@example` is the unbounded header `main`'s shared parser let
through (`notes/bugclasses/gateway-delivery.md` GD-12: `"1e400"` parsed to `inf`).
"""

import math

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.http_client import Reply
from hermes.gateway.platforms.mattermost import _refused

HEADERS = st.one_of(st.none(), st.text(max_size=12),
                    st.sampled_from(["1", "1e400", "Infinity", "-3", "2.5", "NaN", "  7 ", "1700000000"]))


@settings(max_examples=2000, deadline=None)
@given(HEADERS, HEADERS, st.sampled_from([429, 403, 404, 500]), st.binary(max_size=40))
@example("1e400", None, 429, b"{}")
@example("0\x1f", None, 429, b"")   # the counterexample the oracle itself could not read
def test_any_wait_hint_is_finite_and_capped(retry: str | None, reset: str | None, status: int, body: bytes) -> None:
    headers = {k: v for k, v in (("retry-after", retry), ("x-ratelimit-reset", reset)) if v is not None}
    result = _refused(Reply(status, headers, body))
    wait = result.retry_after
    assert result.outcome.value == "refused"
    if status != 429:
        assert wait is None
    elif wait is not None:
        assert math.isfinite(wait.seconds) and 0 <= wait.seconds <= 3600
    # The oracle reads the header as the parser does: stripped (`str.strip` also takes \x1c-\x1f, which `int` keeps).
    if status == 429 and retry is not None and retry.isascii() and retry.strip().isdigit() \
            and int(retry.strip()) <= 3600:
        assert wait is not None and wait.seconds == float(retry.strip())
