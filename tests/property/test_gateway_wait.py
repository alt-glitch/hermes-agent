"""GD-12 (Retry-After parsing and honoring) over `hermes.gateway.Wait.parse`, the one parser every
adapter hands a platform's wait hint to.

Invariant: any value a server may send parses to None or a finite wait in [0, cap], and parsing
never raises.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-12): `main`'s
`parse_retry_after_seconds("inf")` and `("1e400")` return `inf`, and `(10**400)` raises
`OverflowError`; the `@example`s are those inputs.
"""
from __future__ import annotations

import math

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.gateway import Wait

raw_values = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=True, allow_infinity=True),
    st.text(max_size=40), st.binary(max_size=40), st.dictionaries(st.text(max_size=5), st.integers(), max_size=2),
    st.sampled_from(["inf", "-inf", "nan", "1e400", " 30 ", "Infinity", "5.5"]),
)


@given(raw_values, st.floats(min_value=0, max_value=86400))
@example("inf", 3600.0)
@example("1e400", 3600.0)
@example(10**400, 3600.0)
def test_any_hint_is_a_finite_capped_wait(raw: object, cap: float) -> None:
    wait = Wait.parse(raw, cap=cap)
    if wait is not None:
        assert math.isfinite(wait.seconds)
        assert 0 <= wait.seconds <= cap
