"""The Nous free tier and `hermes auth upgrade`, through `main` and through the rewrite, against the local stand-in
for the Portal (`test_model_auth_vs_main.StandIn`, reached through its `sitecustomize.py` shim; no real service is
contacted).

- Claiming the free tier (`main`'s `anon_auth.ensure_portal_identity(explicit=True, welcome_claim=True)`, which its
  "Free, start now" runs; the rewrite's `free_tier.claim`): what each sends to `/api/anonymous/create`, the
  `auth.json` and shared-store files it leaves, and the words of each refusal (the service unreachable, a 429 with
  `Retry-After`, the gate closed, a 5xx, a success without a credential). Both run as a short program in their own
  environment; the client's version, surface and machine are scrubbed (each build names its own).
- Exchanging the `anon_` credential for an inference token (`exchange_anon_jwt` + `apply_exchange_to_state`;
  `free_tier.exchange` + `apply_exchange`): the request and the state written.
- `hermes auth upgrade --no-browser`: approved (from a free tier, and from nothing), declined, expired, the Portal
  down, and an account already signed in: stdout, stderr, exit code, `auth.json`, what the Portal received.
"""

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import test_model_auth_logins_vs_main as logins
import test_model_auth_vs_main as base
from main_tree import requires_main, venv
from test_model_auth_logins_vs_main import DEVICE, GRANTED, both, nous_stand_in, ok
from test_model_auth_vs_main import StandIn, jwt, prepare

pytestmark = requires_main
PORTAL = "portal.nousresearch.com"
MINTED = {"user_id": "user-anon-1", "org_id": "org-anon-1", "token": "anon_secret_credential_1", "idle_ttl_days": 30}
GUEST = {
    "auth_method": "anonymous", "account_tier": "anonymous", "anon_token": "anon_secret_credential_1",
    "client_id": "nas-anonymous", "portal_base_url": "https://portal.nousresearch.com", "user_id": "user-anon-1",
    "org_id": "org-anon-1", "idle_ttl_days": 30, "welcome_claim": True,
}

MAIN_CLAIM = """
import json, sys
from hermes_cli import anon_auth
try:
    state = anon_auth.ensure_portal_identity(explicit=True, welcome_claim=True, force=True)
    print(json.dumps({"state": state}))
except Exception as error:
    print(json.dumps({"error": str(error), "code": getattr(error, "code", "")}))
"""
NEW_CLAIM = """
import json, os, time
from pathlib import Path
from hermes.core.units import epoch_seconds
from hermes.model.credentials import AuthStore
from hermes.model.credentials.login import free_tier, transport
from hermes.model.credentials.oauth import Places
home = Path(os.environ["HERMES_HOME"])
places = Places(home, Path(os.environ["HOME"]), dict(os.environ))
try:
    state = free_tier.claim(AuthStore.at(home), places, transport(), free_tier.Client("0"),
                            now=epoch_seconds(time.time()))
    print(json.dumps({"state": state}))
except free_tier.Refused as error:
    print(json.dumps({"error": str(error), "code": error.code}))
"""
MAIN_EXCHANGE = """
import json, os
from hermes_cli import anon_auth
from hermes_cli.auth_nous import _nous_http_client
state = dict(json.loads(os.environ["GUEST_STATE"]))
with _nous_http_client(5.0, True) as client:
    got = anon_auth.exchange_anon_jwt(client, "https://portal.nousresearch.com", state["anon_token"],
                                      auth_state=state, purpose="inference")
anon_auth.apply_exchange_to_state(state, got)
print(json.dumps({"state": state}))
"""
NEW_EXCHANGE = """
import json, os, time
from hermes.core.units import epoch_seconds
from hermes.model.credentials.login import free_tier, transport
state = dict(json.loads(os.environ["GUEST_STATE"]))
got = free_tier.exchange(transport(), "https://portal.nousresearch.com", state["anon_token"], free_tier.Client("0"),
                         dict(os.environ))
free_tier.apply_exchange(state, got, dict(os.environ), epoch_seconds(time.time()))
print(json.dumps({"state": state}))
"""


def program(side: str, case: Path, code: str, env: dict[str, str]) -> dict[str, Any]:
    """Run *code* as a program of *side* (its own interpreter and environment, the shim first)."""
    _, environ, cwd = base.launch(side, case, ["--version"], env)
    python = str(venv() / "bin" / "python") if side == "main" else sys.executable
    done = subprocess.run([python, "-c", code], env=environ, cwd=cwd, capture_output=True, text=True, timeout=120,
                          check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def requests_sent(seen: list) -> list[tuple[str, str, str, dict[str, Any]]]:
    out = []
    for method, host, path, headers, body in seen:
        fields = json.loads(body) if body else {}
        if isinstance(fields.get("client"), dict):
            fields["client"] = {k: v for k, v in fields["client"].items() if k not in ("version", "surface")}
        agent = headers.get("user-agent", "")
        out.append((method, host, path, {**fields, "_agent": agent.split("/", 1)[0], "_type": headers.get(
            "content-type", "")}))
    return out


def files(case: Path, side: str) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for name, path in (("auth", case / side / "home" / "auth.json"), ("shared", case / side / "shared" /
                                                                       "nous_auth.json")):
        found[name] = logins.clean(json.loads(path.read_text())) if path.exists() else None
    return found


def claimed(case: Path, stand_in: StandIn, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Claim on both sides; assert they sent, stored and said the same; return `main`'s result."""
    results, sent, stored = {}, {}, {}
    with stand_in.running() as server:
        environ = {**base.network(case, server), **(env or {})}
        for side, code in (("main", MAIN_CLAIM), ("new", NEW_CLAIM)):
            server.seen.clear()
            results[side] = program(side, case, code, environ)
            sent[side], stored[side] = requests_sent(server.seen), files(case, side)
    assert results["new"].get("error") == results["main"].get("error")
    assert results["new"].get("code") == results["main"].get("code")
    assert ("state" in results["new"]) == ("state" in results["main"])  # what is stored is compared below
    assert sent["new"] == sent["main"]
    assert stored["new"] == stored["main"]
    return results["main"]


def portal(path: str, reply: Any) -> StandIn:
    stand_in = StandIn()
    stand_in.routes[(PORTAL, path)] = reply
    return stand_in


def test_claim_mints_and_stores_the_free_tier(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    result = claimed(tmp_path, portal("/api/anonymous/create", ok(MINTED, 201)))
    assert result["state"]["auth_method"] == "anonymous" and result["state"]["welcome_claim"] is True


def test_claim_adopts_the_shared_identity_instead_of_minting(tmp_path: Path) -> None:
    shared = {"_schema": 1, "access_token": None, "refresh_token": None, **GUEST}
    prepare(tmp_path, {"shared/nous_auth.json": shared})
    stand_in = portal("/api/anonymous/create", ok(MINTED, 201))
    claimed(tmp_path, stand_in)
    assert stand_in.seen == []


@pytest.mark.parametrize("reply", [
    ok({"error": "too_many"}, 429, {"Retry-After": "120"}),
    ok({"error": "nope"}, 404),
    ok({"error": "circuit_open"}, 403),
    ok({"error": "boom"}, 500),
    ok(b"<html>gateway</html>", 502),
    ok({"user_id": "u"}, 201),
    ok({"error": "pow_required"}, 428),
], ids=["rate-limited", "gate-closed", "paused", "server-error", "not-json", "no-credential", "proof-of-work"])
def test_claim_refusals_in_mains_words(reply: Any, tmp_path: Path) -> None:
    prepare(tmp_path, {})
    result = claimed(tmp_path, portal("/api/anonymous/create", reply))
    assert result.get("error")


def test_claim_with_the_service_unreachable(tmp_path: Path) -> None:
    """The stand-in refuses the connection (nothing listens on the moved host's port)."""
    prepare(tmp_path, {})
    stand_in = StandIn()
    stand_in.http.server_close()  # its port now refuses
    results = {}
    environ = base.network(tmp_path, stand_in)
    for side, code in (("main", MAIN_CLAIM), ("new", NEW_CLAIM)):
        results[side] = program(side, tmp_path, code, environ)
    assert results["new"] == results["main"]
    assert results["main"]["error"].startswith("The Nous service couldn't be reached.")


def test_exchange_writes_the_inference_token_as_main(tmp_path: Path) -> None:
    now = time.time()
    token = jwt({"exp": int(now + 900), "iat": int(now), "scope": "inference:invoke", "account_tier": "anonymous"})
    reply = ok({"access_token": token, "expires_in": 900, "inference_base_url": "https://welcome-api.nousresearch.com/v1",
                "user_id": "user-anon-1"})
    prepare(tmp_path, {})
    results, sent = {}, {}
    with portal("/api/anonymous/token", reply).running() as server:
        environ = {**base.network(tmp_path, server), "GUEST_STATE": json.dumps(GUEST)}
        for side, code in (("main", MAIN_EXCHANGE), ("new", NEW_EXCHANGE)):
            server.seen.clear()
            results[side] = program(side, tmp_path, code, environ)
            sent[side] = requests_sent(server.seen)
    assert logins.clean(results["new"]["state"]) == logins.clean(results["main"]["state"])
    assert sent["new"] == sent["main"]


# `hermes auth upgrade` ------------------------------------------------------------------------------


UPGRADE = ["auth", "upgrade", "--no-browser"]


@pytest.mark.parametrize("replies", [
    [ok({"error": "authorization_pending"}, 400), GRANTED],
    [ok({"error": "access_denied", "error_description": "User declined"}, 400)],
    [ok({"error": "expired_token", "error_description": "Code expired"}, 400)],
], ids=["approved", "declined", "expired"])
def test_upgrade_from_nothing(replies: list, tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, UPGRADE, nous_stand_in(replies))


CLAIM_PATH = "/api/anonymous/claim"


def test_upgrade_from_the_free_tier(tmp_path: Path) -> None:
    """Everything as `main` does but its handoff, which is not built here (`plans/model.md` R4.3, "Not done"):
    `main` then moves the free tier's connected apps into the account (`guest_handoff`: `POST
    /api/anonymous/claim` with the account's token, and its line). This tree has no connectors, so a free tier
    here has no apps to move; the difference stays visible: `main` must still send the claim and say the line."""
    prepare(tmp_path, {"home/auth.json": {"version": 1, "providers": {"nous": GUEST}}})
    stand_in = nous_stand_in([GRANTED])
    stand_in.routes[(PORTAL, CLAIM_PATH)] = ok({"status": "claimed", "connectors": {}})
    results, sent = {}, {}
    with stand_in.running() as server:
        environ = base.network(tmp_path, server)
        for side in ("main", "new"):
            server.seen.clear()
            for route in server.routes.values():
                getattr(route, "reset", lambda: None)()
            results[side] = logins.run_plain(side, tmp_path, UPGRADE, environ, "")
            sent[side] = logins.requests_of(server.seen)
    port = stand_in.url.rsplit(":", 1)[1]
    main_out, new_out = (logins.scrub(results[s][0], tmp_path, s, port) for s in ("main", "new"))
    handoff = [line for line in main_out.splitlines(keepends=True) if "free-tier apps" in line]
    assert handoff and new_out == "".join(line for line in main_out.splitlines(keepends=True) if line not in handoff)
    assert results["new"][1:] == results["main"][1:]
    assert [r for r in sent["main"] if r[2] == CLAIM_PATH] and [r for r in sent["new"] if r[2] == CLAIM_PATH] == []
    assert sent["new"] == [r for r in sent["main"] if r[2] != CLAIM_PATH]
    assert files(tmp_path, "new")["auth"] == files(tmp_path, "main")["auth"]


def test_upgrade_with_the_portal_down(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, UPGRADE, StandIn())


def test_upgrade_when_already_signed_in(tmp_path: Path) -> None:
    prepare(tmp_path, {})
    both(tmp_path, ["auth", "add", "nous", "--no-browser"], nous_stand_in([GRANTED]))
    stand_in = nous_stand_in([GRANTED])
    sent = both(tmp_path, UPGRADE, stand_in)
    assert sent == [[], []]


assert DEVICE["interval"] == 1  # the upgrade polls at the device's own interval: keep the stand-in quick
