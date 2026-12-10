"""TS11: no cut of tool output keeps a contiguous fragment of a secret the output's redactor masks.

A cap that runs before redaction leaves a fragment (``k-ant-api03-Zq7x…``) no pattern or
registered value matches any more. Every cut in ``tools.results`` takes text its redactor saw whole.
"""

from hypothesis import example, given, settings
from hypothesis import strategies as st

from agent.redact_vault_values import clear_vault_redaction_values, register_vault_redaction_value
from hermes_core.redact import Mode, RedactPolicy, Redactor, Source
from tools.results import (
    DEFAULT_PREVIEW_SIZE_CHARS,
    capped,
    head_tail_split,
    maybe_persist_tool_result,
    truncate_head_tail,
)

_SECRETS = {
    "sk-ant": "sk-ant-api03-" + "Zq7xP2mN9vB4kL8wR3tY6uI1oA5sD0fGhJ" * 2 + "AA",
    "ghp": "ghp_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5",
    "jwt": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0Ijo"
           "xNTE2MjM5MDIyfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
}
_FRAGMENT = 8


def _leaks(out: str, secret: str) -> bool:
    """True when *out* shares a substring of at least ``_FRAGMENT`` characters with *secret*."""
    return any(secret[i:i + _FRAGMENT] in out for i in range(len(secret) - _FRAGMENT + 1))


def _straddling(secret: str, side: str, cut: int, limit: int, sep: str) -> str:
    """Text longer than *limit* whose head (or tail) window ends *cut* characters into *secret*."""
    head, tail = head_tail_split(limit)
    if side == "head":
        return " " * (head - cut) + secret + sep + "y " * (limit * 2)
    return "y " * (limit * 2) + sep + secret + " " * (tail - cut)


_TERMINAL = Redactor(RedactPolicy())
_TERMINAL_MODE = Mode(Source.TERMINAL, force=True)


def _terminal_policy(text: str) -> str:
    return _TERMINAL.redact(text, _TERMINAL_MODE)


@settings(max_examples=400, deadline=None)
@given(st.sampled_from(sorted(_SECRETS)), st.sampled_from(["head", "tail"]), st.integers(1, 200),
       st.sampled_from([200, 2000, 5000]), st.sampled_from([" ", "\n", "\t"]))
@example("sk-ant", "tail", 20, 2000, " ")
@example("sk-ant", "head", 12, 2000, " ")
def test_capped_output_never_holds_a_fragment_of_a_masked_secret(kind, side, cut, limit, sep):
    secret = _SECRETS[kind]
    cut = 1 + cut % (len(secret) - 1)
    text = _straddling(secret, side, cut, limit, sep)
    assert not _leaks(_terminal_policy(text), secret)
    out = capped(text, limit, redactor=_TERMINAL, mode=_TERMINAL_MODE)
    assert "TRUNCATED" in out and not _leaks(out, secret)


# Upper-case hex: no 8-character run of it can occur in the fixed English of the spill message, so
# a fragment found in the output came from the value.
_registered_value = st.text("0123456789ABCDEF", min_size=12, max_size=80)


@settings(max_examples=300, deadline=None)
@given(_registered_value, st.sampled_from(["head", "tail"]), st.integers(1, 200), st.sampled_from([200, 2000]))
def test_truncation_and_spill_preview_never_hold_a_fragment_of_a_registered_value(value, side, cut, limit):
    cut = 1 + cut % (len(value) - 1)
    clear_vault_redaction_values()
    register_vault_redaction_value(value)
    try:
        assert not _leaks(truncate_head_tail(_straddling(value, side, cut, limit, " "), limit), value)
        # The spill preview keeps the first DEFAULT_PREVIEW_SIZE_CHARS characters.
        spilled = " " * (DEFAULT_PREVIEW_SIZE_CHARS - cut) + value + " " + "y" * 5000
        assert not _leaks(maybe_persist_tool_result(spilled, "probe", f"id-{cut}", threshold=0), value)
    finally:
        clear_vault_redaction_values()
