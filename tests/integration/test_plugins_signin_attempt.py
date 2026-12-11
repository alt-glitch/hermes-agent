"""A plugin provider's sign-in runs as every sign-in does (`hermes.plugins.signin.flow` on the model layer's
`begin_sign_in`): a client polls it, sees the device code the plugin passed to `ui.open(url, code)`, answers its
question, and finds the credential stored as a row of the provider's pool, worded as `hermes auth add` words it.
"""

import json
import time
from pathlib import Path

from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.model import AuthStore, SignInOptions, SignInSources, SignInState, begin_sign_in
from hermes.plugins import signin

MANIFEST = """\
[plugin]
id = "deviceprov"
name = "Device provider"
version = "1.0.0"
api = "1.1"

[[provider]]
id = "deviceprov"
label = "Device provider"
transport = "prov:stream"
sign_in = "prov:sign_in"
"""

CODE = """\
from hermes_plugin.provider import Credential


def sign_in(ui):
    ui.open("https://device.example/activate", code="WXYZ-42")
    answer = ui.ask("Paste the token the page shows: ")
    return Credential(kind="oauth", secret="token-" + answer, label="device account")


def stream(call):
    yield {"choices": [{"index": 0, "delta": {"content": "hi"}, "finish_reason": "stop"}]}
"""


def until(attempt, *states: SignInState, within: float = 20.0):
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        progress = attempt.progress(wait=seconds(0.2))
        if progress.kind in states:
            return progress
    raise AssertionError(f"never reached {states}: {attempt.progress()}")


def test_a_plugin_device_sign_in_runs_as_an_attempt(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "plugins" / "deviceprov").mkdir(parents=True)
    (home / "plugins" / "deviceprov" / "plugin.toml").write_text(MANIFEST)
    (home / "plugins" / "deviceprov" / "prov.py").write_text(CODE)
    environ = {"HERMES_HOME": str(home), "HOME": str(tmp_path)}
    found = signin.provider(Home.at(home), environ, "deviceprov")
    assert found is not None

    attempt = begin_sign_in("deviceprov", AuthStore.at(home), SignInSources(environ, {}, home, tmp_path),
                            SignInOptions(open_browser=False), flow=signin.flow(found))
    shown = until(attempt, SignInState.POLLING, SignInState.AWAITING_ANSWER)
    if shown.kind is SignInState.POLLING:
        assert (shown.url, shown.user_code) == ("https://device.example/activate", "WXYZ-42")
    asked = until(attempt, SignInState.AWAITING_ANSWER)
    assert asked.url == "https://device.example/activate"
    assert any("WXYZ-42" in line for line in asked.lines)
    attempt.answer("abc")
    done = until(attempt, SignInState.DONE)

    assert done.signed_in.label == "device account"
    rows = json.loads((home / "auth.json").read_text())["credential_pool"]["deviceprov"]
    assert [(r["label"], r["source"], r["access_token"]) for r in rows] == [
        ("device account", "manual:deviceprov", "token-abc")]
    assert any(line == 'Added deviceprov credential #1: "device account"' for line in done.lines)
