"""The desktop's billing writes against `main`: the same steps through `main`'s tui_gateway handlers (`billing.charge`,
`billing.charge_status`, `billing.auto_reload`, `billing.keep_going_on_credits`, in its own environment through
`b.sh`) and the rewrite's, each signed in on its own home to its own local Portal stand-in (never the real Portal:
these routes charge a card), which answers each step as the step scripts it.

Compared per step: what reached the Portal (method, path, JSON body, whether an Idempotency-Key was sent and whether
the reply echoed it) and the outcome (accepted with its fields, or refused with `main`'s typed error, message,
absolute portal link, Retry-After and the Remote-Spending extras). Not compared: the envelope's shape (main: `ok` +
flat fields; the rewrite: `refusal`) and the minted key's value.

One deliberate difference: `main` joins a relative `portalUrl` to its default Portal (`_absolutize_portal_url` calls
`resolve_portal_base_url()` without the login), so an account on another Portal gets a production link; the rewrite
joins it to the account's own Portal. They agree for every account on the production Portal; here `main`'s default
host is read as the stand-in's.
"""

import json
import os
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

from main_tree import launcher, requires_main, venv
from tests.integration.nous_portal_standin import SCRIPT, PortalStandIn, signed_in
from tests.integration.test_rpc_settings import Client

pytestmark = requires_main

type Script = list[dict[str, Any]]


def _answer(method: str, path: str, status: int, body: Any = None, headers: dict[str, str] | None = None) -> Script:
    return [{"method": method, "path": path, "status": status, "body": {} if body is None else body,
             "headers": headers or {}}]


CHARGE = "/api/billing/charge"
TEN = {"amount_usd": "10"}


def _refused(status: int, body: Any = None, headers: dict[str, str] | None = None) -> tuple[str, dict[str, Any],
                                                                                          dict[str, Any], Script]:
    """A $10 charge the Portal answers with `status`."""
    return ("billing.charge", TEN, TEN, _answer("POST", CHARGE, status, body, headers))

# (method, main's params, the rewrite's params, the Portal's scripted answer)
STEPS: list[tuple[str, dict[str, Any], dict[str, Any], Script]] = [
    ("billing.charge", {"amount_usd": "25.50"}, {"amount_usd": "25.50"}, []),
    ("billing.charge", {"amount_usd": "10", "idempotency_key": "k-1"}, {"amount_usd": "10", "idempotency_key": "k-1"},
     _answer("POST", CHARGE, 403, {"error": "insufficient_scope", "portalUrl": "/billing?grant=remote"})),
    _refused(429, {}, {"Retry-After": "30"}),
    _refused(503, {"error": "temporarily_unavailable"}, {"Retry-After": "5"}),
    _refused(503, {"error": "stripe_unavailable"}),
    _refused(403, {"error": "remote_spending_revoked", "actor": "admin", "recovery": "reconnect",
                   "message": "Your admin stopped remote spending."}),
    _refused(403, {"error": "cli_billing_disabled", "code": "remote_spending_disabled",
                   "recovery": "enable_account_toggle", "portalUrl": "https://portal.example/x"}),
    _refused(401, {"error": "session_revoked"}),
    _refused(402, {"error": "payment_required"}),
    _refused(500, {}),
    _refused(200, "<html>spa</html>"),
    ("billing.charge_status", {"charge_id": "ch/../1"}, {"charge_id": "ch/../1"}, []),
    ("billing.charge_status", {"charge_id": "ch_2"}, {"charge_id": "ch_2"},
     _answer("GET", CHARGE + "/", 200, {"status": "failed", "reason": "card_declined", "amountUsd": 10})),
    ("billing.charge_status", {"charge_id": "ch_3"}, {"charge_id": "ch_3"},
     _answer("GET", CHARGE + "/", 200, {"status": "pending"})),
    ("billing.auto_reload", {"enabled": True, "threshold": "5", "top_up_amount": "20.00"},
     {"enabled": True, "threshold_usd": "5", "reload_to_usd": "20.00"}, []),
    ("billing.auto_reload", {"enabled": False, "threshold": "5", "top_up_amount": "20"},
     {"enabled": False, "threshold_usd": "5", "reload_to_usd": "20"},
     _answer("PATCH", "/api/billing/auto-top-up", 403, {"error": "role_required", "message": "Only admins can."})),
    ("billing.keep_going_on_credits", {"enabled": False}, {"enabled": False}, []),
    ("billing.keep_going_on_credits", {"enabled": True}, {"enabled": True},
     _answer("PATCH", "/api/billing/keep-going-on-credits", 403, {"error": "insufficient_scope"})),
]

MAIN = """
import json, sys, urllib.request
import tui_gateway.server as srv
portal, steps = sys.argv[1], json.loads(sys.argv[2])
for method, params, script in steps:
    urllib.request.urlopen(urllib.request.Request(portal + sys.argv[3], data=json.dumps(script).encode()))
    print("RESULT " + json.dumps(srv._methods[method](1, params)["result"]), file=sys.stderr, flush=True)
"""

FIELDS = ("charge_id", "status", "amount_usd", "settled_at", "reason")
REFUSAL = ("error", "message", "portal_url", "retry_after", "actor", "code", "recovery")


MAIN_DEFAULT_PORTAL = "https://portal.nousresearch.com"


STRINGS = ("portal_url", "actor", "code", "recovery")  # absent: main None, the rewrite ""


def _refused(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: (fields.get(k) or "") if k in STRINGS else fields.get(k) for k in REFUSAL}


def _main_outcome(result: dict[str, Any], portal: str) -> dict[str, Any]:
    if isinstance(result.get("portal_url"), str):
        result = {**result, "portal_url": result["portal_url"].replace(MAIN_DEFAULT_PORTAL, portal)}
    if isinstance(result.get("amount_usd"), int | float):  # main passes the Portal's value through; the wire's
        result = {**result, "amount_usd": str(result["amount_usd"])}  # money is a decimal string
    if result.get("ok"):
        shown = FIELDS[1:] if "status" in result else [k for k in FIELDS if k in result]
        return {"accepted": {k: result.get(k) for k in shown}, "key": result.get("idempotency_key")}
    return {"refused": _refused(result), "key": result.get("idempotency_key")}


def _new_outcome(result: dict[str, Any]) -> dict[str, Any]:
    if "charge" in result:  # billing.charge_status: one tagged outcome
        charge = result["charge"]
        if charge["kind"] == "refused":
            return {"refused": _refused(charge), "key": None}
        return {"accepted": {"status": charge["kind"], **{k: charge.get(k) for k in FIELDS[2:]}},
                "key": None}
    if result.get("refusal") is None:
        return {"accepted": {k: result[k] for k in FIELDS if k in result}, "key": result.get("idempotency_key")}
    return {"refused": _refused(result["refusal"]), "key": result.get("idempotency_key")}


def _compare(outcome: dict[str, Any], seen: list[Any], portal: str) -> dict[str, Any]:
    """The step's outcome and its Portal requests, with the minted key reduced to whether it was echoed."""
    key = outcome.pop("key")
    for part in outcome.values():
        if isinstance(part.get("portal_url"), str):
            part["portal_url"] = part["portal_url"].replace(portal, "PORTAL")
    return {**outcome, "requests": [(r.method, r.path, r.body, None if r.idempotency_key is None
                                     else r.idempotency_key == key) for r in seen]}


def _main(root: Path) -> list[dict[str, Any]]:
    home, user = root / "main-home", root / "main-user"
    home.mkdir()
    user.mkdir()
    portal = PortalStandIn()
    try:
        (home / "auth.json").write_text(json.dumps(signed_in(portal.url)))
        script = root / "steps.py"
        script.write_text(MAIN)
        steps = [[method, params, answer] for method, params, _, answer in STEPS]
        env = {**os.environ, "BENCH_HOME": str(home), "HOME": str(user), "TZ": "UTC"}
        python = str(venv() / "bin" / "python")
        command = [str(launcher()), python, str(script), portal.url, json.dumps(steps), SCRIPT]
        done = subprocess.run(command, capture_output=True, text=True, env=env, timeout=300, check=False)
        results = [json.loads(line[len("RESULT "):]) for line in (done.stdout + done.stderr).splitlines()
                   if line.startswith("RESULT ")]
        assert len(results) == len(STEPS), done.stderr[-3000:]
        return [_compare(_main_outcome(result, portal.url), [r for r in portal.seen if r.step == i + 1], portal.url)
                for i, result in enumerate(results)]
    finally:
        portal.close()


def _new(root: Path) -> list[dict[str, Any]]:
    home = root / "new-home"
    home.mkdir()
    portal = PortalStandIn()
    try:
        (home / "auth.json").write_text(json.dumps(signed_in(portal.url)))
        client = Client(home)
        try:
            out = []
            for method, _, params, answer in STEPS:
                urllib.request.urlopen(urllib.request.Request(portal.url + SCRIPT, data=json.dumps(answer).encode()))
                result = client.ok(method, params)
                seen = [r for r in portal.seen if r.step == portal.step]
                out.append(_compare(_new_outcome(result), seen, portal.url))
            return out
        finally:
            client.close()
    finally:
        portal.close()


def test_billing_writes_reach_the_portal_and_read_back_as_mains(tmp_path: Path) -> None:
    main, new = _main(tmp_path), _new(tmp_path)
    for step, (expected, got) in enumerate(zip(main, new, strict=True)):
        assert got == expected, f"step {step} {STEPS[step][0]} {STEPS[step][3]}"
