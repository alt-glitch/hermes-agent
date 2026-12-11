"""Home channels as users set them, read back (`config.platform_settings`), `main`'s rules
(`gateway/platform_env.py` `env_home_channel`): the variable (`<PREFIX>_HOME_CHANNEL`, or the
platform's own name such as `EMAIL_HOME_ADDRESS`, `MATRIX_HOME_ROOM`) holds the chat id whole,
`_THREAD_ID` and `_NAME` beside it; the variable wins over `home_channel` in config.yaml; with
neither, the platform's default home (IRC's channel, ntfy's topic) is the home.

Baseline counterexample (platforms plan, needs 1 and 11a): the run-2 reader ignored
`EMAIL_HOME_ADDRESS` (an email user was told no home is set) and split `SIGNAL_HOME_CHANNEL=group:<id>`
at the `:` into chat `group`, thread `<id>`. Broken variant (the id split at `:` again):
`_refs/tmp/gateway/broken/run3/home-split.txt`.
"""
from __future__ import annotations

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.gateway.config import platform_settings
from hermes.gateway.platforms import BY_NAME

IDS = st.text(alphabet="ab1:!@.#+/=-", min_size=1, max_size=12).filter(lambda s: s.strip() == s)
SPECS = st.sampled_from([BY_NAME[n] for n in ("telegram", "signal", "email", "matrix", "irc", "ntfy", "slack")])


def _settings(spec, secrets, block=None):
    user = {spec.name: block or {}}
    return platform_settings(user, user, {spec.env[0]: "x", **secrets}, spec.name, spec.env, spec.env_prefix,
                             home_env=spec.home_env, home_default=spec.home_default)


@given(SPECS, IDS, st.one_of(st.none(), IDS), st.one_of(st.none(), IDS), st.one_of(st.none(), IDS))
@example(BY_NAME["signal"], "group:aGVsbG8=", None, None, None)
@example(BY_NAME["email"], "me@example.com", None, None, None)
def test_the_home_variable_is_read_whole(spec, chat, thread, name, yaml_chat) -> None:
    variable = spec.home_env or f"{spec.env_prefix}_HOME_CHANNEL"
    secrets = {variable: chat} | ({f"{variable}_THREAD_ID": thread} if thread else {}) | (
        {f"{variable}_NAME": name} if name else {})
    block = {"home_channel": {"chat_id": yaml_chat, "name": "yaml"}} if yaml_chat else None
    settings = _settings(spec, secrets, block)
    assert settings is not None and settings.home_channel is not None
    home = settings.home_channel
    assert (home.chat_id, home.thread_id, home.name) == (chat, thread, name or "Home")


@given(SPECS, IDS)
def test_without_a_variable_the_yaml_or_the_default_is_the_home(spec, chat) -> None:
    settings = _settings(spec, {}, {"home_channel": {"chat_id": chat}})
    assert settings is not None and settings.home_channel is not None and settings.home_channel.chat_id == chat
    bare = _settings(spec, {spec.home_default: chat} if spec.home_default else {})
    assert bare is not None
    assert (bare.home_channel.chat_id if bare.home_channel else None) == (chat if spec.home_default else None)
