"""A platform's settings never show a credential, however they are printed, and a failure the gateway
reports never quotes one back (bug class LOG-2, `notes/bugclasses/cron-time-misc.md`: a secret in
cleartext in a log line).

For any token and password, written in the profile's `.env` or in the platform's block of
`config.yaml`: `repr`, `str`, an f-string and a `%s` log argument of the `PlatformSettings` hold no 8
characters of either; `env()` refuses a credential-named variable (the convenient path cannot hand
one out as text); `secret()` and `token` give the value back only through `reveal()`. And for any
text a server answers with, wrapped around a credential, `masked` leaves none of it.

Baseline counterexample: before this slice `PlatformSettings` held `token: str` and its repr showed
`secrets` whole (`repr(settings)` printed `TELEGRAM_BOT_TOKEN`'s value). Broken variants
(`_refs/tmp/gateway-types/broken/`): `secrets` back in the repr (`settings-repr-secrets.txt`) fails
the first property; a `masked` that skips values under 12 characters (`masked-short.txt`) fails the
second.
"""
import logging

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.process.supervisor import masked
from hermes.gateway.config import platform_settings

CREDENTIAL = st.text(alphabet="abcdefXYZ0123456789:_-.~+/=", min_size=8, max_size=48)
AROUND = st.text(min_size=0, max_size=40)


def _leaks(text: str, value: str) -> bool:
    return any(value[i:i + 8] in text for i in range(len(value) - 7))


@given(CREDENTIAL, CREDENTIAL, st.booleans())
@example("7000000001:AAsecret-token", "hunter2-password", False)
def test_settings_never_print_a_credential(token: str, password: str, in_block: bool) -> None:
    env = {"MATRIX_HOMESERVER": "https://m.example", "MATRIX_PASSWORD": password}
    block: dict[str, object] = {"user_id": "@bot:m.example"}
    if in_block:
        block["token"] = token
    else:
        env["MATRIX_ACCESS_TOKEN"] = token
    user = {"matrix": block}
    settings = platform_settings(user, user, env, "matrix", ("MATRIX_ACCESS_TOKEN", "MATRIX_PASSWORD"), "MATRIX")
    assert settings is not None
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "settings %s %r", (settings, settings), None)
    for shown in (repr(settings), str(settings), f"{settings}", f"{settings.token}", record.getMessage()):
        assert not _leaks(shown, token) and not _leaks(shown, password), shown
    assert settings.token is not None and settings.token.reveal() == token.strip()
    found = settings.secret("MATRIX_PASSWORD")
    assert found is not None and found.reveal() == password.strip()
    with pytest.raises(ValueError, match="credential"):
        settings.env("MATRIX_PASSWORD")


@given(CREDENTIAL, AROUND, AROUND, st.integers(min_value=1, max_value=3))
@example("tk_0123456789", "HTTP 401: ", " was refused", 1)
@example("syt_short", "auth=Bearer ", "", 2)
def test_a_quoted_credential_is_masked(value: str, before: str, after: str, times: int) -> None:
    assume(not _leaks(before + after + before, value))   # only the credential itself is quoted
    text = (before + value + after) * times
    shown = masked(text, (Secret(value), Secret("unrelated-credential")))
    assert not _leaks(shown, value), shown
