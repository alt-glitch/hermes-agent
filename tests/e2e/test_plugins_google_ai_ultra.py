"""The google port (Google AI Ultra plan, plugin API 1.6) through the real `hermes` process against a stand-in
Google (tests/integration/google_standin.py: an HTTPS proxy answering Google's hosts and Nous Portal's
desktop-config route).

What main's `google` plugin did for a user, kept:
- `hermes auth add google-ai-ultra`: Desktop OAuth with PKCE, an OIDC nonce and a DPoP-bound refresh token; the
  account in `<profile>/credentials/google_accounts.json` (0600 in a 0700 folder), a pool row with main's fields;
- a turn on `model.provider: google-ai-ultra` (or `solstice`, main's old name) sends one stateless
  `interactions:createPerUserQuota` request with the access token as Bearer (no API key, no DPoP), the model's
  thinking level, and the thought signature of the previous reply put back;
- the refresh when the access token is due: DPoP proof, the nonce challenge retried once (main's
  `use_dpop_nonce`), the rotated refresh token kept;
- `hermes auth status|logout|disconnect google-ai-ultra`: main's words; disconnect revokes at Google;
- a named profile without accounts uses the root profile's sign-in.
"""

import json
import os
import re
import stat
import subprocess
import sys
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.google_standin import StandIn, call_reply, jwt_claims, text_reply

HERMES = Path(sys.executable).with_name("hermes")


@pytest.fixture
def google() -> Iterator[StandIn]:
    standin = StandIn()
    try:
        yield standin
    finally:
        standin.close()


def env(home: Path, google: StandIn, **extra: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("HERMES_", "GOOGLE_", "GEMINI_")) and k.lower() not in ("https_proxy", "http_proxy")
            and k not in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "DISPLAY")}
    user = home.parent if home.name == "home" else home.parent.parent.parent
    base.update(google.env(), HOME=str(user), HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="160",
                PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring", **extra)
    return base


def run(home: Path, google: StandIn, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(HERMES), *args], env=env(home, google), input=stdin, capture_output=True, text=True,
                          timeout=180, check=False, cwd=env(home, google)["HOME"])


def sign_in(home: Path, google: StandIn) -> subprocess.CompletedProcess[str]:
    """`hermes auth add google-ai-ultra` with this test as the browser: Google sends it back to the loopback."""
    child = subprocess.Popen([str(HERMES), "auth", "add", "google-ai-ultra", "--no-browser"], env=env(home, google),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             cwd=env(home, google)["HOME"])
    assert child.stdout is not None
    seen = []
    for line in child.stdout:
        seen.append(line)
        if found := re.search(r"https://accounts\.google\.com/o/oauth2/v2/auth\?\S+", line):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(found.group(0)).query))
            google.nonce = query["nonce"]
            back = f"{query['redirect_uri']}?code=4/auth-code&state={query['state']}&scope=email"
            with urllib.request.urlopen(back, timeout=30) as page:
                assert page.status == 200
            break
    out, err = child.communicate(timeout=180)
    return subprocess.CompletedProcess(child.args, child.returncode, "".join(seen) + out, err)


def root_with_plugin(tmp_path: Path) -> Path:
    """A home as main left it: the `google` plugin installed and enabled."""
    home = tmp_path / "home"
    (home / "plugins" / "google").mkdir(parents=True)
    (home / "plugins" / "google" / "plugin.yaml").write_text("name: google\nkind: model-provider\nversion: 1.0.2\n")
    (home / "config.yaml").write_text("plugins:\n  enabled: [google]\nmodel:\n  provider: google-ai-ultra\n"
                                      "  default: gemini-4-hydrogen\n")
    return home


def test_sign_in_stores_a_dpop_bound_account_and_a_turn_uses_it(tmp_path: Path, google: StandIn) -> None:
    home = root_with_plugin(tmp_path)
    done = sign_in(home, google)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Signed in to Google AI Ultra plan (ultra.user@example.com)." in done.stdout

    exchange = google.grants[0]
    assert exchange["form"]["grant_type"] == "authorization_code" and exchange["form"]["code_verifier"]
    proof = jwt_claims(exchange["dpop"])
    assert proof["htm"] == "POST" and proof["htu"] == "https://oauth2.googleapis.com/token"

    store = home / "credentials" / "google_accounts.json"
    assert stat.S_IMODE(store.stat().st_mode) == 0o600 and stat.S_IMODE(store.parent.stat().st_mode) == 0o700
    account = json.loads(store.read_text())["accounts"][google.sub]
    assert account["email"] == google.email and account["refresh_token"] == google.live_refresh
    assert set(account["dpop_jwk_private"]) == {"kty", "crv", "x", "y", "d"}
    row = json.loads((home / "auth.json").read_text())["credential_pool"]["google-ai-ultra"][0]
    assert row["access_token"] == "ya29.stand-in-1" and row["label"] == google.email
    assert row["source"] == "manual:loopback_pkce"

    turn = run(home, google, "-z", "Say hello.")
    assert turn.returncode == 0, turn.stderr
    assert turn.stdout.strip() == "Hello from Gemini."
    sent = google.requests[0]
    assert sent["headers"]["authorization"] == "Bearer ya29.stand-in-1"
    assert "x-goog-api-key" not in sent["headers"] and "dpop" not in sent["headers"]
    assert sent["body"]["model"] == "gemini-4-hydrogen" and sent["body"]["store"] is False
    assert sent["body"]["generation_config"]["thinking_level"] == "high"


def test_the_old_name_selects_it_and_a_tool_calls_signature_comes_back(tmp_path: Path, google: StandIn) -> None:
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    (home / "config.yaml").write_text("plugins:\n  enabled: [google]\nmodel:\n  provider: solstice\n"
                                      "  default: gemini-4-carbon\nagent:\n  reasoning_effort: xhigh\n")
    google.replies = [call_reply("todo", {"todos": [{"id": "1", "content": "check", "status": "pending"}]}),
                      text_reply("Done.")]
    turn = run(home, google, "-z", "Make a todo.", "--toolsets", "todo")
    assert turn.returncode == 0, turn.stderr
    assert turn.stdout.strip() == "Done."
    first, second = (r["body"] for r in google.requests)
    assert first["generation_config"]["thinking_level"] == "high"   # Carbon has no xhigh: the nearest weaker
    replayed = json.dumps(second["input"])
    assert "sig-call" in replayed and "skip_thought_signature_validator" not in replayed


def test_a_due_token_is_refreshed_with_dpop_and_the_nonce_challenge(tmp_path: Path, google: StandIn) -> None:
    google.expires_in = 30   # inside Hermes' refresh margin: the next turn refreshes first
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    google.expires_in = 3600
    google.challenge_nonce = "nonce-fresh"
    first_refresh = google.live_refresh
    turn = run(home, google, "-z", "Hi.")
    assert turn.returncode == 0, turn.stderr
    refreshes = [g for g in google.grants if g["form"]["grant_type"] == "refresh_token"]
    assert [g["form"]["refresh_token"] for g in refreshes] == [first_refresh, first_refresh]
    assert jwt_claims(refreshes[1]["dpop"])["nonce"] == "nonce-fresh"
    assert google.requests[-1]["headers"]["authorization"] == "Bearer ya29.stand-in-2"
    account = json.loads((home / "credentials" / "google_accounts.json").read_text())["accounts"][google.sub]
    assert account["refresh_token"] == google.live_refresh != first_refresh and account["dpop_nonce"] == "nonce-fresh"


def test_status_logout_and_disconnect_in_mains_words(tmp_path: Path, google: StandIn) -> None:
    home = root_with_plugin(tmp_path)
    assert run(home, google, "auth", "status", "google-ai-ultra").stdout.strip() == "google-ai-ultra: logged out"
    assert sign_in(home, google).returncode == 0
    shown = run(home, google, "auth", "status", "google-ai-ultra").stdout.splitlines()
    assert shown[0] == "google-ai-ultra: signed in (Google AI Ultra plan)"
    assert re.fullmatch(rf"  - {re.escape(google.email)} \(sub: {google.sub}, storage: file, re-sign in ~6d\) "
                        r"\[active\]", shown[1]), shown

    out = run(home, google, "auth", "logout", "google-ai-ultra")
    assert out.stdout.strip() == ("Signed out on this device (1 account(s) removed). Your Google Account connection "
                                  "on other devices was preserved.")
    assert google.revoked == []
    assert json.loads((home / "auth.json").read_text())["credential_pool"]["google-ai-ultra"] == []

    assert sign_in(home, google).returncode == 0
    gone = run(home, google, "auth", "disconnect", "solstice")
    assert gone.stdout.strip() == ("Disconnected Google Account (1 account(s) revoked and removed). Manage connected "
                                   "apps at https://myaccount.google.com/connections")
    assert google.revoked == [google.live_refresh]
    assert json.loads((home / "credentials" / "google_accounts.json").read_text())["accounts"] == {}


def test_a_named_profile_uses_the_root_profiles_sign_in(tmp_path: Path, google: StandIn) -> None:
    root = root_with_plugin(tmp_path)
    assert sign_in(root, google).returncode == 0
    work = root / "profiles" / "work"
    (work / "plugins" / "google").mkdir(parents=True)
    (work / "plugins" / "google" / "plugin.yaml").write_text("name: google\nkind: model-provider\n")
    (work / "config.yaml").write_text((root / "config.yaml").read_text())
    shown = run(work, google, "auth", "status", "google-ai-ultra").stdout.splitlines()
    assert shown[0] == "google-ai-ultra: signed in (Google AI Ultra plan, inherited from default profile)"
    out = run(work, google, "auth", "logout", "google-ai-ultra")
    assert "inherited from the default profile" in out.stdout
    assert json.loads((root / "credentials" / "google_accounts.json").read_text())["accounts"]


def configured(home: Path, model: str, extra: str = "") -> None:
    (home / "config.yaml").write_text(f"plugins:\n  enabled: [google]\nmodel:\n  provider: google-ai-ultra\n"
                                      f"  default: {model}\n{extra}")


def test_retired_and_prefixed_ids_and_thinking_without_an_effort(tmp_path: Path, google: StandIn) -> None:
    """main 73123e8263 (a retired saved id is sent as the default), d44fb03bb7 (thinking levels keyed on the id
    sent, prefix stripped), dbb3088d82 (thinking is sent with no effort set, so thoughts and titles reach)."""
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    configured(home, "gemini-3.1-pro")
    assert run(home, google, "-z", "Hi.").returncode == 0
    retired = google.requests[-1]["body"]
    assert retired["model"] == "gemini-4-hydrogen"
    assert retired["generation_config"]["thinking_level"] == "high"
    assert retired["generation_config"]["thinking_summaries"] == "auto"
    configured(home, "google/gemini-4-carbon", "agent:\n  reasoning_effort: xhigh\n")
    assert run(home, google, "-z", "Hi.").returncode == 0
    prefixed = google.requests[-1]["body"]
    assert prefixed["model"] == "gemini-4-carbon" and prefixed["generation_config"]["thinking_level"] == "high"


def test_an_account_without_the_plan_is_sent_to_ai_dev_ultra(tmp_path: Path, google: StandIn) -> None:
    """main e448e5f10e: a 403 for an account without the plan links https://ai.dev/ultra (not AI Studio billing),
    and Hermes does not retry it."""
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    google.replies = [(403, {"error": {"code": 403, "message": "The caller does not have permission",
                                       "status": "PERMISSION_DENIED"}})] * 3
    turn = run(home, google, "-z", "Hi.")
    assert turn.returncode != 0
    said = turn.stdout + turn.stderr
    assert "doesn't have an active Google AI Ultra plan" in said and "https://ai.dev/ultra" in said
    assert len(google.requests) == 1


def test_a_call_without_a_signature_is_replayed_with_the_skip_marker(tmp_path: Path, google: StandIn) -> None:
    """main 5c3421082d: a replayed tool call Gemini sent no thought signature for carries Google's documented skip
    marker, else the next request is a 400."""
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    unsigned = [e for e in call_reply("todo", {"todos": []}) if e.get("step", {}).get("type") != "thought"]
    google.replies = [unsigned, text_reply("Done.")]
    turn = run(home, google, "-z", "List todos.", "--toolsets", "todo")
    assert turn.returncode == 0, turn.stderr
    assert "skip_thought_signature_validator" in json.dumps(google.requests[1]["body"]["input"])


@pytest.mark.parametrize(("status", "words"), [
    (451, "Google AI Ultra plan sign-in is not available in your region."),
    (404, "Google Desktop OAuth client is not configured yet."),
])
def test_sign_in_says_why_the_desktop_client_is_unavailable(tmp_path: Path, google: StandIn, status: int,
                                                           words: str) -> None:
    """main's desktop-config words: a region refusal (451) and a client not configured yet (404); nothing stored."""
    home = root_with_plugin(tmp_path)
    google.config_status = status
    done = run(home, google, "auth", "add", "google-ai-ultra", "--no-browser")
    assert done.returncode != 0
    assert words in done.stdout + done.stderr
    assert not (home / "credentials" / "google_accounts.json").exists()


def test_a_refused_code_exchange_stores_nothing(tmp_path: Path, google: StandIn) -> None:
    home = root_with_plugin(tmp_path)
    google.exchange_error = "invalid_grant"
    done = sign_in(home, google)
    assert done.returncode != 0
    assert "Google token exchange was rejected (HTTP 400, invalid_grant)." in done.stdout + done.stderr
    assert not (home / "credentials" / "google_accounts.json").exists()


def test_a_revoked_grant_drops_the_account_and_status_says_the_session_expired(tmp_path: Path,
                                                                              google: StandIn) -> None:
    """main: a refresh answered invalid_grant removes the account (a 7-day grant ended or was revoked); the next
    status tells the person to sign in again instead of claiming a sign-in. The turn itself ends with the sign-in
    lead main gives an accounts-tab provider (google-ai-ultra is auth_type oauth_external there) and Google's own
    words; main's turn on this home stopped on an error of its own ("Something went wrong and I couldn't finish this
    reply", REASONS.md "Google AI Ultra sign-in revoked"). The refusal of the refresh goes to the profile's log, not
    the terminal (as every log line of a command)."""
    google.expires_in = 30
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    google.live_refresh = "1//revoked-elsewhere"
    turn = run(home, google, "-z", "Hi.")
    assert turn.returncode != 0 and "Hello from Gemini." not in turn.stdout
    assert turn.stdout.startswith("Google AI Ultra plan rejected your sign-in, so the model can't be reached. Sign "
                                  "in again: `hermes auth add google-ai-ultra --type oauth`.")
    assert ("Provider said: Your Google Account session expired or was rejected. Refreshing your sign-in; if this "
            "continues, run `hermes auth add google-ai-ultra` to sign in again.") in turn.stdout
    assert "Your Google AI Ultra session has expired or was revoked (invalid_grant)." in (
        home / "logs" / "agent.log").read_text()
    assert json.loads((home / "credentials" / "google_accounts.json").read_text())["accounts"] == {}
    shown = run(home, google, "auth", "status", "google-ai-ultra").stdout.strip()
    assert shown == ("google-ai-ultra: session expired for ultra.user@example.com (Google sign-in grants expire "
                     "after 7 days). Run `hermes auth add google-ai-ultra` to sign in again.")


def test_with_an_os_keychain_the_secrets_stay_out_of_the_files(tmp_path: Path, google: StandIn) -> None:
    """main's store: with an OS keychain the refresh token and the DPoP key live there, the account file and the
    pool row hold only references; a turn and a refresh still work, and disconnect removes them."""
    home = root_with_plugin(tmp_path)
    vault = tmp_path / "keychain.json"
    repo = str(Path(__file__).resolve().parents[2])
    keychain = {"PYTHON_KEYRING_BACKEND": "tests.integration.keyring_standin.Keychain",
                "KEYRING_STANDIN_FILE": str(vault),
                "PYTHONPATH": os.pathsep.join(filter(None, [repo, os.environ.get("PYTHONPATH")]))}

    def with_keychain(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(HERMES), *args], env={**env(home, google), **keychain}, capture_output=True,
                              text=True, timeout=180, check=False, cwd=env(home, google)["HOME"])

    child = subprocess.Popen([str(HERMES), "auth", "add", "google-ai-ultra", "--no-browser"],
                             env={**env(home, google), **keychain}, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=env(home, google)["HOME"])
    assert child.stdout is not None
    for line in child.stdout:
        if found := re.search(r"https://accounts\.google\.com/o/oauth2/v2/auth\?\S+", line):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(found.group(0)).query))
            google.nonce = query["nonce"]
            urllib.request.urlopen(f"{query['redirect_uri']}?code=4/k&state={query['state']}", timeout=30).read()
            break
    child.communicate(timeout=180)
    assert child.returncode == 0
    account = json.loads((home / "credentials" / "google_accounts.json").read_text())["accounts"][google.sub]
    assert account["storage_backend"] == "keychain" and "refresh_token" not in account
    assert "dpop_jwk_private" not in account and account["refresh_token_ref"].startswith("keychain:")
    secrets = json.loads(vault.read_text())
    assert google.live_refresh in secrets.values()
    row = json.loads((home / "auth.json").read_text())["credential_pool"]["google-ai-ultra"][0]
    assert google.live_refresh not in json.dumps(row)

    auth = json.loads((home / "auth.json").read_text())
    auth["credential_pool"]["google-ai-ultra"][0]["expires_at"] = "2000-01-01T00:00:00+00:00"
    (home / "auth.json").write_text(json.dumps(auth))
    turn = with_keychain("-z", "Hi.")
    assert turn.returncode == 0, turn.stderr
    assert google.requests[-1]["headers"]["authorization"] == "Bearer ya29.stand-in-2"
    assert google.live_refresh in json.loads(vault.read_text()).values()

    assert with_keychain("auth", "disconnect", "google-ai-ultra").returncode == 0
    assert json.loads(vault.read_text()) == {}


def test_a_burst_limit_and_an_overloaded_reply_are_retried_by_the_plugin(tmp_path: Path, google: StandIn) -> None:
    """main's per-user-quota policy: a 429 per-minute burst is retried after its Retry-After (plus jitter), a 503
    after 2 s; the turn then succeeds on the same request."""
    home = root_with_plugin(tmp_path)
    assert sign_in(home, google).returncode == 0
    burst = {"error": {"code": 429, "message": "Quota exceeded for quota metric 'requests per minute'",
                       "status": "RESOURCE_EXHAUSTED"}}
    google.replies = [(429, burst, {"Retry-After": "0"}), (503, {"error": {"code": 503, "message": "overloaded",
                                                                         "status": "UNAVAILABLE"}}),
                      text_reply("Third time.")]
    turn = run(home, google, "-z", "Hi.")
    assert turn.returncode == 0, turn.stderr
    assert turn.stdout.strip() == "Third time."
    assert len(google.requests) == 3 and google.requests[0]["body"] == google.requests[2]["body"]


def test_signing_in_again_to_the_same_account_replaces_its_row(tmp_path: Path, google: StandIn) -> None:
    """main replaced the profile's pool row with the same google_sub on a new sign-in; another account adds one."""
    home = root_with_plugin(tmp_path)
    for sub in (google.sub, google.sub, "2200334455"):
        google.sub = sub
        done = sign_in(home, google)
        assert done.returncode == 0, done.stdout + done.stderr
    rows = json.loads((home / "auth.json").read_text())["credential_pool"]["google-ai-ultra"]
    assert sorted(row["google_sub"] for row in rows) == ["1100223344", "2200334455"]
    mine = next(row for row in rows if row["google_sub"] == "1100223344")
    assert mine["access_token"] == "ya29.stand-in-2"
