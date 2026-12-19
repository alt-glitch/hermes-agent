"""A plugin model provider's account commands (plugin API 1.6), through the real `hermes` process.

What `main`'s provider plugins did through `ProviderProfile` (`auth_handler`, `aliases`, the plugin PKCE login of
hermes_cli/auth_oauth_pkce_plugin.py), on API 1.6:
- `hermes auth add` runs a browser sign-in that comes back to a loopback listener (`SignIn.redirect`); over SSH the
  person pastes the address the browser ended on instead;
- another spelling of the provider (`[[provider]] names`) selects it in `model.provider` and in `hermes auth`;
- `hermes auth status|logout|disconnect` print the plugin's own words, and the pool rows it names go;
- a named profile's plugin sees the root profile's directory (`plugin.root_home`).
"""

import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "acctprov"
name = "Account provider"
version = "1.0.0"
api = "1.6"

[[provider]]
id = "acctprov"
label = "Account provider"
names = ["acct-old", "acct-legacy"]
transport = "prov:stream"
sign_in = "prov:sign_in"
status = "prov:status"
sign_out = "prov:sign_out"
"""

CODE = """\
import json

from hermes_plugin.provider import Credential, ProviderStatus, SignedOut

STATE = "state-1"


def sign_in(ui):
    answer = ui.redirect(lambda uri: "https://accounts.example/authorize?state=" + STATE + "&redirect_uri=" + uri,
                         callback="/oauth2callback", label="Account provider")
    if answer.get("state") != STATE:
        raise SystemExit("state mismatch")
    if answer.get("error"):
        raise SystemExit("denied: " + answer["error"])
    code = answer["code"]
    return Credential(kind="oauth", secret="tok-" + code, label=code + "@example.com",
                      extra={"account": code, "source": "manual:loopback_pkce"})


def status(credentials, plugin):
    accounts = sorted(c.extra.get("account", "?") for c in credentials)
    lines = ["acctprov: " + ("signed in" if accounts else "logged out")]
    lines += ["  - " + a for a in accounts]
    lines.append("  root " + ("is home" if plugin.root_home == plugin.home else str(plugin.root_home)))
    return ProviderStatus(logged_in=bool(accounts), label=accounts[0] if accounts else "", lines=lines)


def sign_out(credentials, plugin, *, revoke, account):
    gone = [c for c in credentials if not account or c.extra.get("account") == account]
    with open(plugin.data_dir / "signed-out.jsonl", "a") as log:
        log.write(json.dumps({"revoke": revoke, "account": account, "ids": [c.id for c in gone]}) + "\\n")
    verb = "Disconnected" if revoke else "Signed out on this device"
    return SignedOut(removed=tuple(c.id for c in gone), message=f"{verb} ({len(gone)} account(s) removed).")


def stream(call):
    token = call.credential.secret if call.credential else "none"
    yield {"choices": [{"index": 0, "delta": {"content": call.provider + " " + token}, "finish_reason": "stop"}]}
"""


def plugin_home(root: Path) -> Path:
    plugin = root / "plugins" / "acctprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST)
    (plugin / "prov.py").write_text(CODE)
    return root


def env(home: Path, **extra: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items()
            if not k.startswith("HERMES_") and k not in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "DISPLAY")}
    base.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="120", **extra)
    return base


def run(home: Path, *args: str, stdin: str = "", **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(HERMES), *args], env=env(home, **extra), input=stdin, capture_output=True, text=True,
                          timeout=120, check=False, cwd=home.parent)


def browser_sign_in(home: Path, code: str, *args: str) -> subprocess.CompletedProcess[str]:
    """`hermes auth add <args>` with this test as the browser: it follows the printed callback address."""
    child = subprocess.Popen([str(HERMES), "auth", "add", *args, "--no-browser"], env=env(home),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             cwd=home.parent)
    assert child.stdout is not None
    seen = []
    for line in child.stdout:
        seen.append(line)
        if found := re.search(r"Waiting for callback on (http://127\.0\.0\.1:\d+/oauth2callback)", line):
            with urllib.request.urlopen(f"{found.group(1)}?code={code}&state=state-1", timeout=30) as page:
                assert page.status == 200
            break
    out, err = child.communicate(timeout=120)
    return subprocess.CompletedProcess(child.args, child.returncode, "".join(seen) + out, err)


def pool(home: Path) -> list[dict[str, object]]:
    return json.loads((home / "auth.json").read_text())["credential_pool"]["acctprov"]


def test_a_loopback_sign_in_is_stored_and_another_spelling_selects_the_provider(tmp_path: Path) -> None:
    home = plugin_home(tmp_path / "home")
    done = browser_sign_in(home, "alice", "acct-old")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Open this URL to authorize Hermes with Account provider:" in done.stdout
    assert "https://accounts.example/authorize?state=state-1&redirect_uri=http://127.0.0.1:" in done.stdout
    rows = pool(home)
    assert [(r["access_token"], r["label"]) for r in rows] == [("tok-alice", "alice@example.com")]

    (home / "config.yaml").write_text("model:\n  provider: acct-legacy\n  default: any-model\n")
    turn = run(home, "-z", "Hi.")
    assert turn.returncode == 0, turn.stderr
    assert turn.stdout.strip() == "acctprov tok-alice"


def test_over_ssh_the_person_pastes_the_callback_address(tmp_path: Path) -> None:
    home = plugin_home(tmp_path / "home")
    pasted = "http://127.0.0.1:1/oauth2callback?code=bob&state=state-1\n"
    done = run(home, "auth", "add", "acctprov", stdin=pasted, SSH_CONNECTION="10.0.0.2 5000 10.0.0.1 22")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "copy the full URL from the address bar" in done.stdout
    assert [r["access_token"] for r in pool(home)] == ["tok-bob"]

    refused = run(home, "auth", "add", "acctprov", stdin="http://127.0.0.1:1/oauth2callback?state=state-1\n",
                  SSH_CONNECTION="10.0.0.2 5000 10.0.0.1 22")
    assert refused.returncode != 0
    assert "Callback URL must include ?code=...&state=..." in refused.stdout + refused.stderr
    assert [r["access_token"] for r in pool(home)] == ["tok-bob"]


def test_status_logout_and_disconnect_are_the_plugins_words(tmp_path: Path) -> None:
    home = plugin_home(tmp_path / "home")
    ssh = {"SSH_CONNECTION": "10.0.0.2 5000 10.0.0.1 22"}
    for who in ("alice", "bob", "carol"):
        added = run(home, "auth", "add", "acctprov", stdin=f"http://x/oauth2callback?code={who}&state=state-1\n",
                    **ssh)
        assert added.returncode == 0, added.stdout + added.stderr
    ids = {r["access_token"]: r["id"] for r in pool(home)}

    shown = run(home, "auth", "status", "acct-old")
    assert shown.returncode == 0, shown.stderr
    assert shown.stdout.splitlines() == ["acctprov: signed in", "  - alice", "  - bob", "  - carol", "  root is home"]

    out = run(home, "auth", "logout", "acctprov", "--sub", "bob")
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "Signed out on this device (1 account(s) removed)."
    assert [r["access_token"] for r in pool(home)] == ["tok-alice", "tok-carol"]

    gone = run(home, "auth", "disconnect", "acct-legacy")
    assert gone.returncode == 0, gone.stderr
    assert gone.stdout.strip() == "Disconnected (2 account(s) removed)."
    assert pool(home) == []
    lines = (home / "plugin-data" / "acctprov" / "signed-out.jsonl").read_text().splitlines()
    log = [json.loads(line) for line in lines]
    assert log == [{"revoke": False, "account": "bob", "ids": [ids["tok-bob"]]},
                   {"revoke": True, "account": "", "ids": [ids["tok-alice"], ids["tok-carol"]]}]
    assert run(home, "auth", "status", "acctprov").stdout.splitlines() == ["acctprov: logged out", "  root is home"]


def test_a_named_profiles_plugin_sees_the_root_profile(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "config.yaml").write_text("{}\n")
    work = plugin_home(root / "profiles" / "work")
    shown = run(work, "auth", "status", "acctprov")
    assert shown.returncode == 0, shown.stderr
    assert shown.stdout.splitlines()[-1] == f"  root {root}"


def test_a_name_hermes_already_reads_stays_hermes(tmp_path: Path) -> None:
    """A plugin cannot take a built-in provider's name: `model.provider: openrouter` and `hermes auth status or`
    keep meaning OpenRouter when a plugin lists `openrouter` among its names."""
    home = plugin_home(tmp_path / "home")
    manifest = home / "plugins" / "acctprov" / "plugin.toml"
    manifest.write_text(MANIFEST.replace('names = ["acct-old", "acct-legacy"]', 'names = ["acct-old", "openrouter"]'))
    (home / "config.yaml").write_text("model:\n  provider: openrouter\n  default: any-model\n")
    turn = run(home, "-z", "Hi.", OPENROUTER_API_KEY="")
    assert "acctprov" not in turn.stdout, turn.stdout
    assert run(home, "auth", "status", "or", OPENROUTER_API_KEY="").stdout.startswith("openrouter: ")
    assert run(home, "auth", "status", "acct-old").stdout.startswith("acctprov: ")
