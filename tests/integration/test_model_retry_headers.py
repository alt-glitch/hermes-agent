"""The same provider cooldown grammar applies at sign-in, during refresh and during a turn."""

from email.utils import formatdate

import pytest

from hermes.core.units import epoch_seconds
from hermes.model import client
from hermes.model.credentials import TokenReply
from hermes.model.credentials.login import codex, flow, free_tier


@pytest.mark.parametrize("value", ["inf", "-inf", "NaN", "1e400"])
def test_bad_retry_header_does_not_break_login_or_return_a_nonfinite_delay(value: str) -> None:
    reply = TokenReply(429, b'{"error":"too_many_requests"}', {"retry-after": value})
    error = codex._throttled(reply)
    assert "Wait a minute" in str(error)
    with pytest.raises(free_tier.Refused) as failure:
        free_tier._verdict(reply)
    assert failure.value.retry_after is None
    assert flow.retry_after(reply) is None


def test_date_header_is_measured_from_the_response_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    now = epoch_seconds(1_800_000_000)
    monkeypatch.setattr(flow.time, "time", lambda: now)
    reply = TokenReply(429, b"{}", {"Retry-After": formatdate(now + 91, usegmt=True)})
    assert flow.retry_after(reply) == 91
    assert "91s" in str(codex._throttled(reply))
    assert client._retry_after(reply.header("Retry-After"), {"retry_after": 99}, now) == 91
    expired = TokenReply(429, b"{}", {"Retry-After": formatdate(now - 1, usegmt=True)})
    assert flow.retry_after(expired) == 0
    assert client._retry_after(expired.header("Retry-After"), {}, now) is None


def test_retry_body_falls_back_to_the_top_level_only_for_unusable_nested_values() -> None:
    now = epoch_seconds(1_800_000_000)
    for bad in [False, 10**400, "bad", None]:
        assert client._retry_after(None, {"error": {"retry_after": bad}, "retry_after": "31"}, now) == 31
    assert client._retry_after(None, {"error": {"retry_after": "4.5"}, "retry_after": 31}, now) == 4.5
    assert client._retry_after(None, {"error": {"retry_after": 0}, "retry_after": 31}, now) is None
    assert client._retry_after("0", {"retry_after": 31}, now) is None
    assert client._retry_after("invalid", {"retry_after": 31}, now) == 31
