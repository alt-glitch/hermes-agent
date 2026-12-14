"""The google port against `main`'s google plugin (hermes-official-plugins@b108680 google 1.0.2, run by `main`
through b.sh), both against the stand-in Google (tests/integration/google_standin.py).

- An upgrade: a home `main` signed in to (its account store, its pool row, its DPoP key) is used by this build as
  it is: the same status words, a turn with the same request, the refresh of a due token with `main`'s key, and
  `main` still running on the home afterwards.
- The same sign-in: the authorize address, the token exchange and the stored account have the same shape on both.
- The same words for logout and disconnect, and the same revocation.
"""

import base64
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.integration.google_standin import StandIn, jwt_claims

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

PLUGIN = Path("/home/dev/workspaces/_refs/repos/hermes-official-plugins/google")
OURS = Path(oneshot.sys.executable).with_name("hermes")


@pytest.fixture
def google() -> Iterator[StandIn]:
    standin = StandIn()
    try:
        yield standin
    finally:
        standin.close()


def mains_home(root: Path) -> Path:
    """A home as `main` keeps it: its google plugin installed in the profile and enabled."""
    home = root / "home"
    (home / "plugins").mkdir(parents=True)
    shutil.copytree(PLUGIN, home / "plugins" / "google", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (home / "config.yaml").write_text("plugins:\n  enabled: [google]\nmodel:\n  provider: google-ai-ultra\n"
                                      "  default: gemini-4-hydrogen\n")
    return home


def argv(side: str) -> list[str]:
    return [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [str(OURS)]


def env(home: Path, google: StandIn) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "GOOGLE_", "GEMINI_"))
            and k.lower() not in ("https_proxy", "http_proxy") and k not in ("SSH_CONNECTION", "SSH_CLIENT")}
    base.update(google.env(), HOME=str(home.parent), HERMES_HOME=str(home), BENCH_HOME=str(home),
                BENCH_CWD=str(home.parent), NO_COLOR="1", TZ="UTC", COLUMNS="160", HERMES_NO_UPDATE_CHECK="1",
                PYTHON_KEYRING_BACKEND="keyring.backends.fail.Keyring")
    return base


def run(side: str, home: Path, google: StandIn, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([*argv(side), *args], env=env(home, google), cwd=home.parent, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=300, check=False)


def sign_in(side: str, home: Path, google: StandIn) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    """`hermes auth add google-ai-ultra --no-browser`, this test as the browser; also the authorize query."""
    child = subprocess.Popen([*argv(side), "auth", "add", "google-ai-ultra", "--no-browser"], env=env(home, google),
                             cwd=home.parent, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
    assert child.stdout is not None
    seen, query = [], {}
    for line in child.stdout:
        seen.append(line)
        if found := re.search(r"https://accounts\.google\.com/o/oauth2/v2/auth\?\S+", line):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(found.group(0)).query))
            google.nonce = query["nonce"]
            with urllib.request.urlopen(f"{query['redirect_uri']}?code=4/auth&state={query['state']}",
                                        timeout=30) as page:
                assert page.status == 200
            break
    out, err = child.communicate(timeout=300)
    return subprocess.CompletedProcess(child.args, child.returncode, "".join(seen) + out, err), query


def request(google: StandIn, index: int = -1) -> dict[str, Any]:
    """An inference request without what core builds (system prompt, tools): the plugin's part of it."""
    sent = google.requests[index]
    body = {k: v for k, v in sent["body"].items() if k not in ("system_instruction", "tools")}
    headers = {k: sent["headers"].get(k) for k in ("authorization", "content-type", "accept", "x-goog-api-key",
                                                   "dpop", "x-goog-user-project")}
    return {"body": body, "headers": headers}


def test_an_upgraded_home_signed_in_by_main_works_here_and_main_still_runs_on_it(tmp_path: Path,
                                                                                  google: StandIn) -> None:
    home = mains_home(tmp_path / "upgrade")
    done, _ = sign_in("main", home, google)
    assert done.returncode == 0, done.stdout + done.stderr

    status = {side: run(side, home, google, "auth", "status", "google-ai-ultra").stdout for side in ("main", "ours")}
    assert status["ours"] == status["main"] and "signed in (Google AI Ultra plan)" in status["main"]

    for side in ("main", "ours"):
        turn = run(side, home, google, "-z", "Say hello.")
        assert turn.returncode == 0, (side, turn.stderr)
        assert turn.stdout.strip() == "Hello from Gemini."
    assert request(google, -1) == request(google, -2)
    assert request(google)["headers"]["authorization"] == "Bearer ya29.stand-in-1"

    # The access token is due: this build refreshes it with main's DPoP key, and main reads what it wrote.
    auth = json.loads((home / "auth.json").read_text())
    auth["credential_pool"]["google-ai-ultra"][0]["expires_at_ms"] = int(time.time() * 1000) + 10_000
    (home / "auth.json").write_text(json.dumps(auth))
    turn = run("ours", home, google, "-z", "Again.")
    assert turn.returncode == 0, turn.stderr
    refresh = google.grants[-1]
    assert refresh["form"]["grant_type"] == "refresh_token"
    assert refresh["form"]["refresh_token"] == "1//stand-in-refresh-1"
    stored = json.loads((home / "credentials" / "google_accounts.json").read_text())["accounts"][google.sub]
    key = {k: stored["dpop_jwk_private"][k] for k in ("kty", "crv", "x", "y")}
    header = refresh["dpop"].split(".")[0]
    assert json.loads(base64.urlsafe_b64decode(header + "=" * (-len(header) % 4)))["jwk"] == key
    assert request(google)["headers"]["authorization"] == "Bearer ya29.stand-in-2"
    row = json.loads((home / "auth.json").read_text())["credential_pool"]["google-ai-ultra"][0]
    assert row["access_token"] == "ya29.stand-in-2" and "plugin_extra" not in row
    assert row["refresh_token"] == "1//stand-in-refresh-2" and row["google_sub"] == google.sub

    after = run("main", home, google, "-z", "And main?")
    assert after.returncode == 0, after.stderr
    assert after.stdout.strip() == "Hello from Gemini."
    assert request(google)["headers"]["authorization"] == "Bearer ya29.stand-in-2"
    assert [g["form"]["grant_type"] for g in google.grants].count("refresh_token") == 1


def test_the_sign_in_has_mains_shape(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}
    for side in ("main", "ours"):
        google = StandIn()
        try:
            home = mains_home(tmp_path / side)
            done, query = sign_in(side, home, google)
            assert done.returncode == 0, (side, done.stdout + done.stderr)
            exchange = google.grants[0]
            account = json.loads((home / "credentials" / "google_accounts.json").read_text())
            seen[side] = {
                "authorize": sorted(query), "authorize_fixed": {k: query[k] for k in (
                    "client_id", "response_type", "code_challenge_method", "scope")},
                "redirect": re.sub(r":\d+/", ":PORT/", query["redirect_uri"]),
                "form": sorted(exchange["form"]), "proof": sorted(jwt_claims(exchange["dpop"])),
                "account": {k: (v if k in ("email", "sub", "storage_backend", "granted_scopes", "client_id")
                                else type(v).__name__) for k, v in account["accounts"][google.sub].items()},
                "active": account["active_sub"],
                # main: "Signed in to ... (email); credential <id> added to the pool."; here the plugin says the
                # first half and Hermes' own line for every sign-in follows ("Added ... credential #1: ...").
                "said": next(re.split(r"[;.]\s*$|; ", line)[0] for line in done.stdout.splitlines()
                             if line.startswith("Signed in to")),
            }
        finally:
            google.close()
    assert seen["ours"] == seen["main"]


@pytest.mark.parametrize("command", [("logout", "google-ai-ultra"), ("disconnect", "google-ai-ultra"),
                                     ("logout", "google-ai-ultra", "--sub", "1100223344")])
def test_sign_out_words_and_effects_match_main(tmp_path: Path, command: tuple[str, ...]) -> None:
    seen: dict[str, Any] = {}
    for side in ("main", "ours"):
        google = StandIn()
        try:
            home = mains_home(tmp_path / side)
            assert sign_in("main", home, google)[0].returncode == 0
            out = run(side, home, google, "auth", *command)
            seen[side] = {"code": out.returncode, "out": out.stdout, "revoked": google.revoked,
                          "accounts": json.loads((home / "credentials" / "google_accounts.json").read_text())[
                              "accounts"],
                          "rows": json.loads((home / "auth.json").read_text())["credential_pool"]["google-ai-ultra"],
                          "status": run(side, home, google, "auth", "status", "google-ai-ultra").stdout}
        finally:
            google.close()
    assert seen["ours"] == seen["main"]


def test_main_runs_on_a_home_this_build_signed_in_to(tmp_path: Path, google: StandIn) -> None:
    """The way back: a sign-in made here (a pool row in this build's shape, the account in the shared store) is
    used by `main` as it is: its status, a turn after the token fell due (main refreshes it with the stored DPoP
    key), and its logout --sub."""
    home = mains_home(tmp_path / "back")
    done, _ = sign_in("ours", home, google)
    assert done.returncode == 0, done.stdout + done.stderr
    shown = run("main", home, google, "auth", "status", "google-ai-ultra").stdout
    assert shown == run("ours", home, google, "auth", "status", "google-ai-ultra").stdout
    assert "signed in (Google AI Ultra plan)" in shown

    store = home / "credentials" / "google_accounts.json"
    accounts = json.loads(store.read_text())
    accounts["accounts"][google.sub]["expires_at"] = int(time.time()) + 10
    store.write_text(json.dumps(accounts))
    google.live_access = {"ya29.stand-in-0"}     # the signed-in token no longer works at Google
    turn = run("main", home, google, "-z", "Main, again.")
    assert turn.returncode == 0, turn.stdout + turn.stderr
    assert turn.stdout.strip() == "Hello from Gemini."
    assert request(google)["headers"]["authorization"] == "Bearer ya29.stand-in-2"

    out = run("main", home, google, "auth", "logout", "google-ai-ultra", "--sub", google.sub)
    assert out.returncode == 0 and "Signed out on this device (1 account(s) removed)." in out.stdout
    assert json.loads(store.read_text())["accounts"] == {}
