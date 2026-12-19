"""(1.6) A transport provider keyed by API key variables (`[[provider]] keys`), through the real `hermes` process.

What `main`'s API-key provider plugins had (`ProviderProfile(auth_type="api_key", env_vars=(...))`, the google
plugin's `gemini`: GOOGLE_API_KEY before GEMINI_API_KEY): Hermes picks the key as for a built-in (a `hermes auth
add` row first, else the first variable set) and hands it to the plugin's transport; `hermes auth add <id>` asks
for a key ("Paste your API key:", main's words) because the provider has no sign-in of its own.
"""

import json
from pathlib import Path

from tests.e2e.test_plugins_provider_accounts import run

MANIFEST = """\
[plugin]
id = "keyprov"
name = "Key provider"
version = "1.0.0"
api = "1.6"

[[provider]]
id = "keyprov"
label = "Key provider"
names = ["keys-old"]
transport = "prov:stream"
keys = ["FIRST_KEY", "SECOND_KEY"]
"""

CODE = """\
def stream(call):
    said = "none" if call.credential is None else call.credential.kind + ":" + call.credential.secret
    yield {"choices": [{"index": 0, "delta": {"content": said}, "finish_reason": "stop"}]}
"""


def keyed_home(root: Path, env_lines: str = "") -> Path:
    plugin = root / "plugins" / "keyprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST)
    (plugin / "prov.py").write_text(CODE)
    (root / "config.yaml").write_text("model:\n  provider: keyprov\n  default: any-model\n")
    if env_lines:
        (root / ".env").write_text(env_lines)
    return root


def turn(home: Path) -> str:
    done = run(home, "-z", "Hi.", HERMES_DISABLE_LAZY_INSTALLS="1")
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.strip()


def test_the_first_key_variable_set_wins_and_reaches_the_transport(tmp_path: Path) -> None:
    both = keyed_home(tmp_path / "both", "SECOND_KEY=second-key-value\nFIRST_KEY=first-key-value\n")
    assert turn(both) == "api_key:first-key-value"
    second = keyed_home(tmp_path / "second", "SECOND_KEY=second-key-value\n")
    assert turn(second) == "api_key:second-key-value"


def test_auth_add_asks_for_a_key_and_the_stored_key_is_used(tmp_path: Path) -> None:
    home = keyed_home(tmp_path / "home")
    assert turn(home) == "none"   # no key anywhere: the transport says so in its own words
    added = run(home, "auth", "add", "keys-old", stdin="stored-key-value\n")
    assert added.returncode == 0, added.stdout + added.stderr
    assert "Paste your API key:" in added.stdout + added.stderr
    rows = json.loads((home / "auth.json").read_text())["credential_pool"]["keyprov"]
    assert [(r["auth_type"], r["access_token"], r["source"]) for r in rows if r["source"] == "manual"] == [
        ("api_key", "stored-key-value", "manual")]
    assert turn(home) == "api_key:stored-key-value"
    empty = run(home, "auth", "add", "keyprov", stdin="\n")
    assert empty.returncode != 0 and "No API key provided." in empty.stdout + empty.stderr


def test_a_transport_with_neither_keys_nor_sign_in_never_asks_for_a_key(tmp_path: Path) -> None:
    home = tmp_path / "home"
    plugin = home / "plugins" / "bareprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST.replace("keyprov", "bareprov").replace(
        'keys = ["FIRST_KEY", "SECOND_KEY"]\n', ""))
    (plugin / "prov.py").write_text(CODE)
    done = run(home, "auth", "add", "bareprov", stdin="typed-key\n")
    assert done.returncode != 0 and "Paste your API key" not in done.stdout + done.stderr
    assert not (home / "auth.json").exists() or "typed-key" not in (home / "auth.json").read_text()


ENDPOINT_CODE = """\
def stream(call):
    said = "none" if call.credential is None else call.credential.secret
    yield {"choices": [{"index": 0, "delta": {"content": said + "@" + call.base_url}, "finish_reason": "stop"}]}
"""


def test_a_transport_naming_its_endpoint_gets_it_and_the_keys_stored_for_it(tmp_path: Path) -> None:
    """(1.6) `base_url` + `base_url_env` on a transport: `call.base_url` follows the variable; `auth add` stores the
    key for that endpoint (as `main` stored a Gemini key for generativelanguage), and a key stored for another
    endpoint is not handed over there."""
    home = keyed_home(tmp_path / "home")
    manifest = (home / "plugins" / "keyprov" / "plugin.toml")
    manifest.write_text(manifest.read_text() + 'base_url = "https://api.keyprov.example/v1"\n'
                        'base_url_env = "KEYPROV_BASE_URL"\n')
    (home / "plugins" / "keyprov" / "prov.py").write_text(ENDPOINT_CODE)
    added = run(home, "auth", "add", "keyprov", stdin="stored-key-value\n")
    assert added.returncode == 0, added.stdout + added.stderr
    rows = json.loads((home / "auth.json").read_text())["credential_pool"]["keyprov"]
    assert [r["base_url"] for r in rows] == ["https://api.keyprov.example/v1"]
    assert turn(home) == "stored-key-value@https://api.keyprov.example/v1"
    (home / ".env").write_text("KEYPROV_BASE_URL=https://proxy.example/v1\n")
    assert turn(home) == "none@https://proxy.example/v1"   # the stored key was for the other endpoint


REFUSING_CODE = """\
from hermes_plugin.provider import ProviderError


def stream(call):
    words = "Teapot HTTP 418 (I_AM_A_TEAPOT): " + "short and stout " * 40 + "Fix: use a kettle."
    raise ProviderError(words, reason="auth", status=418, retryable=False, as_is=call.model == "whole")
    yield {}
"""


def test_a_transports_own_account_of_a_failure_is_shown_as_written(tmp_path: Path) -> None:
    """(1.6) `ProviderError(as_is=True)`: the plugin's one-liner already names the status and the fix (main's
    GeminiAPIError, shown whole up to 1,000 characters by api_error_summary.py:211); without it Hermes shows
    "HTTP <status>: " and the first 300 characters, as for a built-in provider's body."""
    home = keyed_home(tmp_path / "home", "FIRST_KEY=first-key-value\n")
    (home / "plugins" / "keyprov" / "prov.py").write_text(REFUSING_CODE)
    words = "Teapot HTTP 418 (I_AM_A_TEAPOT): " + "short and stout " * 40 + "Fix: use a kettle."
    said = {}
    for model in ("whole", "cut"):
        (home / "config.yaml").write_text(f"model:\n  provider: keyprov\n  default: {model}\nfallback_providers: []\n")
        done = run(home, "-z", "Hi.", HERMES_DISABLE_LAZY_INSTALLS="1")
        said[model] = next(line for line in done.stdout.splitlines() if line.startswith("Provider said: "))
    assert said["whole"] == f"Provider said: {words}"
    assert said["cut"] == f"Provider said: HTTP 418: {words[:300]}"


AUTH_REFUSED = """\
from hermes_plugin.provider import ProviderError


def sign_in(ui):
    raise ProviderError("not used here")


def stream(call):
    raise ProviderError("HTTP 401: token rejected", reason="auth_permanent", status=401, retryable=False)
    yield {}
"""


def test_a_refused_sign_in_says_to_sign_in_again_and_a_refused_key_to_update_it(tmp_path: Path) -> None:
    """main's two auth leads (agent/error_surface.py auth_kind): a provider a person signs in to (`sign_in`, main's
    accounts-tab providers) is told to sign in again with the command that does; a keyed one to update its key."""
    said = {}
    for kind, extra in (("signed", 'sign_in = "prov:sign_in"\n'), ("keyed", "")):
        home = keyed_home(tmp_path / kind, "FIRST_KEY=first-key-value\n")
        manifest = home / "plugins" / "keyprov" / "plugin.toml"
        manifest.write_text(manifest.read_text() + extra)
        (home / "plugins" / "keyprov" / "prov.py").write_text(AUTH_REFUSED)
        (home / "config.yaml").write_text("model:\n  provider: keyprov\n  default: any-model\nfallback_providers: []\n")
        done = run(home, "-z", "Hi.", HERMES_DISABLE_LAZY_INSTALLS="1")
        said[kind] = done.stdout.splitlines()[0] if done.stdout else done.stderr
    assert said == {
        "signed": "Key provider rejected your sign-in, so the model can't be reached. Sign in again: "
                  "`hermes auth add keyprov --type oauth`.",
        "keyed": "Key provider rejected your API key, so the model can't be reached. Update it in Settings → "
                 "Providers, or run `hermes setup` in a terminal.",
    }
