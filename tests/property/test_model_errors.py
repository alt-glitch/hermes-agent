"""AC16: a provider error is classified by its cause, whatever path it took.

The same message gets the same class with its HTTP status or without one (a stream error event, a
cut connection carrying the provider's text), and the class decides the recovery: overflow
compresses, rate limits back off, billing rotates or stops, auth refreshes. Classification is total
and deterministic for any status and any text.

Counterexample from `main`: a status-less "Rate limit exceeded, please slow down." classified as
billing (rotate, no retry), and "Token limit exceeded" / "Context length limit exceeded" too, instead of
backoff and compression (`_by_message` sent any "limit exceeded" to `_classify_402`).
"""
from __future__ import annotations

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.model import Action, Reason, classify

CORPUS: dict[Reason, tuple[str, ...]] = {
    Reason.context_overflow: (
        "This model's maximum context length is 128000 tokens. However, your messages resulted in 130000 tokens.",
        "prompt is too long: 210000 tokens > 200000 maximum", "Input is too long for requested model.",
        "Token limit exceeded", "Context length limit exceeded",
        "the request exceeds the available context size, try increasing it (n_ctx_slot)",
    ),
    Reason.rate_limit: (
        "Rate limit exceeded, please slow down.",
        "Rate limit reached for gpt-4o in organization org-x on tokens per min (TPM): Limit 30000. Please try again "
        "in 1.2s.", "Too Many Requests", "Resource has been exhausted (e.g. check quota).",
        "ThrottlingException: Too many requests, please wait before trying again.",
    ),
    Reason.billing: (
        "You exceeded your current quota, please check your plan and billing details.",
        "Insufficient credits. Add more using https://openrouter.ai/credits",
        "Your credit balance is too low to access the Anthropic API.",
    ),
    Reason.overloaded: ("Overloaded", "The server is overloaded, please try again later."),
    Reason.auth: ("Incorrect API key provided: sk-abc. You can find your API key at platform.openai.com.",
                  "invalid x-api-key", "Unauthorized"),
}
CANONICAL_STATUS = {Reason.context_overflow: 400, Reason.rate_limit: 429, Reason.billing: 402,
                    Reason.overloaded: 529, Reason.auth: 401}
LABELLED = st.sampled_from([(reason, text) for reason, texts in CORPUS.items() for text in texts])
STATUSES = st.one_of(st.none(), st.sampled_from([400, 401, 402, 403, 404, 408, 413, 422, 429, 500, 502, 503, 504,
                                                  529]), st.integers(100, 999))


@given(LABELLED, st.booleans())
@example((Reason.rate_limit, "Rate limit exceeded, please slow down."), False)
@example((Reason.context_overflow, "Token limit exceeded"), False)
@example((Reason.context_overflow, "Context length limit exceeded"), False)
def test_a_message_keeps_its_cause_with_or_without_a_status(labelled: tuple[Reason, str], with_status: bool) -> None:
    reason, text = labelled
    status = CANONICAL_STATUS[reason] if with_status else None
    assert classify(status, text).reason is reason


# Statuses that do not state a cause themselves (402 says billing, 401 auth: those win).
NEUTRAL = st.sampled_from([None, 400, 413, 422, 429, 500, 502, 503, 504, 529])


@given(LABELLED, NEUTRAL)
def test_no_cause_turns_into_a_costlier_one(labelled: tuple[Reason, str], status: int | None) -> None:
    """Whatever neutral status a gateway puts on it: overflow never reads as billing or auth, a rate limit
    never as billing (a wrong billing verdict benches a good key; a wrong auth one drops the login)."""
    reason, text = labelled
    got = classify(status, text).reason
    if reason is Reason.context_overflow:
        assert got not in (Reason.billing, Reason.auth)
    if reason is Reason.rate_limit:
        assert got is not Reason.billing


@given(STATUSES, st.text(max_size=80), st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", max_size=24))
def test_classification_is_total_and_deterministic(status: int | None, text: str, code: str) -> None:
    first = classify(status, text, code=code)
    assert first == classify(status, text, code=code)
    assert isinstance(first.reason, Reason) and first.ladder and first.action is first.ladder[0]
    assert all(isinstance(step, Action) for step in first.ladder)
