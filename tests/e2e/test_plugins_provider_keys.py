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
