"""GD-12 (`notes/bugclasses/gateway-delivery.md`): a provider's wait hint parses to a finite instant
without raising, whatever the header or body holds, and the instant a provider names comes back as
named, in every form providers write it.

A refused limit names when it lifts in many places (`hermes.model.errors.limit_resets_at`): the
body (`resets_at`, `resets_in_seconds`, an aggregator's copied `x-ratelimit-reset`), `Retry-After`
(seconds or an HTTP date), `x-ratelimit-reset` (epoch seconds or milliseconds), Anthropic's ISO
resets, OpenAI's durations (`6m0s`), and the words ("resets in 4 hours"). The instant read goes to
`auth.json` as the key's bench (`last_error_reset_at`) and into the failure text, so a wrong one
benches a key for months or not at all.

Counterexamples from `main`: `parse_retry_after_seconds("inf")`, `("1e400")` return `inf` and
`parse_retry_after_seconds(10**400)` raises `OverflowError`; reproduced here as `@example`s.
"""

from __future__ import annotations

import math
from email.utils import formatdate

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.model.errors import limit_resets_at, wait_seconds

NOW = 1_797_000_000.0
JUNK = st.one_of(st.text(max_size=40), st.integers(), st.floats(allow_nan=True, allow_infinity=True), st.none(),
                 st.booleans(), st.sampled_from(["inf", "-inf", "nan", "1e400", "Infinity", "10" * 300]))
HEADERS = st.sampled_from(["retry-after", "x-ratelimit-reset", "x-ratelimit-reset-requests",
                           "anthropic-ratelimit-tokens-reset", "anthropic-ratelimit-unified-reset"])
FIELDS = st.sampled_from(["resets_at", "reset_at", "resets_in_seconds", "retry_after"])


def finite_or_none(value: float | None) -> bool:
    return value is None or math.isfinite(value)


@given(st.dictionaries(HEADERS, JUNK.map(str), max_size=3), st.dictionaries(FIELDS, JUNK, max_size=3),
       st.text(max_size=60))
@example({"retry-after": "inf"}, {}, "")
@example({"retry-after": "1e400"}, {}, "")
@example({"x-ratelimit-reset": "1" + "0" * 400}, {}, "")
@example({}, {"resets_at": 10**400}, "")
@example({}, {"resets_in_seconds": float("inf")}, "")
@example({"anthropic-ratelimit-unified-status": "rejected", "anthropic-ratelimit-unified-reset": "inf"}, {}, "")
@example({}, {}, "Please try again in 99999999999999999999999999999999999999999999999999999999h")
def test_any_hint_reads_as_a_finite_instant_or_none(headers: dict[str, str], fields: dict[str, object],
                                                     words: str) -> None:
    for body in (fields, {"error": fields}):
        assert finite_or_none(limit_resets_at(headers, body, words, NOW))


@given(JUNK)
@example("inf")
@example("1e400")
@example(10**400)
def test_a_retry_after_value_is_a_finite_wait_or_none(value: object) -> None:
    seconds = wait_seconds(value, NOW)
    assert seconds is None or (math.isfinite(seconds) and seconds >= 0)


def _forms(seconds: int) -> list[tuple[dict[str, str], object, str]]:
    """The same reset, `seconds` from NOW, as providers write it."""
    at = NOW + seconds
    return [
        ({"retry-after": str(seconds)}, None, ""),
        ({"retry-after": formatdate(at, usegmt=True)}, None, ""),
        ({"x-ratelimit-reset": str(int(at))}, None, ""),
        ({"x-ratelimit-reset": str(int(at * 1000))}, None, ""),
        ({"anthropic-ratelimit-tokens-reset": f"{seconds // 60}m{seconds % 60}s"}, None, ""),
        ({}, {"error": {"type": "usage_limit_reached", "resets_in_seconds": seconds}}, ""),
        ({}, {"error": {"resets_at": int(at)}}, ""),
        ({}, {"error": {"message": "x", "metadata": {"headers": {"X-RateLimit-Reset": str(int(at * 1000))}}}}, ""),
        ({}, None, f"Usage limit reached. Resets in {seconds // 3600} hours {seconds % 3600 // 60} minutes "
                   f"{seconds % 60} seconds."),
    ]


@given(st.integers(1, 30 * 86400))
@example(30995)
@example(3600)
def test_a_named_reset_reads_back_as_named(seconds: int) -> None:
    for headers, body, words in _forms(seconds):
        got = limit_resets_at(headers, body, words, NOW)
        assert got is not None and abs(got - (NOW + seconds)) <= 1, (headers, body, words, got)


@given(st.integers(60, 86400), st.integers(60, 86400))
def test_the_bodys_own_window_wins_over_a_header(body_seconds: int, header_seconds: int) -> None:
    """`main`'s order: a window the refusal's body names beats `Retry-After` and the reset headers."""
    headers = {"retry-after": str(header_seconds), "x-ratelimit-reset": str(int(NOW + header_seconds))}
    body = {"error": {"resets_in_seconds": body_seconds}}
    assert limit_resets_at(headers, body, "", NOW) == NOW + body_seconds
