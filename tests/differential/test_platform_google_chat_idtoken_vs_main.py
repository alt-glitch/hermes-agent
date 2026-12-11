"""Google Chat's HTTP push tokens against `main`: the same `Authorization` headers get the same verdict.

A seeded batch of ID tokens (Google's issuer or not, the app's audience or another, the push service
account or another, issued and expiring around a fixed now including the exact boundaries, RS256 or
another `alg`, the right key id, none, an unknown one or a non-string, signed by one of the two
published keys or by a stranger, then possibly cut, extended, corrupted or with a non-object segment,
in a well- or ill-formed `Bearer` header) goes through `main`'s
`GoogleChatAdapter.verify_http_event_request` (google-auth's `verify_oauth2_token` and the `email`
match, `plugins/platforms/google_chat/adapter.py`) and through the rewrite's `id_token.Verifier`; each
header must get the same (accepted, code), for an adapter with the push settings and for one without.

On both sides google-auth's clock reads the fixed now. On `main`'s side its HTTP transport answers the
certificates; the rewrite's `CertsRequest` fetches the same ones from the stand-in over HTTP.
Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import asyncio
import base64
import datetime
import random
import sys
from pathlib import Path
from typing import Any

import pytest
from baseline import requires_baseline, run_baseline

pytest.importorskip("google.auth", reason="the google-chat extra is not installed")
sys.path.insert(0, str(Path(__file__).parents[1] / "integration"))
import google.auth._helpers
from cryptography.hazmat.primitives.asymmetric import rsa
from google_chat_standin import PUSHER, StandIn, certificate, sign

from hermes.gateway.platforms.google_chat.id_token import CertsRequest, Verifier

NOW = 1796968000
AUDIENCE = "https://chat.example.com/api/platforms/google_chat/events"
EMAILS = f"{PUSHER}, Second@Example.com"
CONFIGS = {"push": {"project_id": "p", "http_events_url": AUDIENCE, "http_events_service_account_email": EMAILS},
           "pubsub_only": {"project_id": "p", "subscription_name": "projects/p/subscriptions/s"}}

_MAIN = r"""
import datetime, json, sys
import google.auth._helpers as helpers
import plugins.platforms.google_chat.adapter as chat
from gateway.config import PlatformConfig
data = json.load(sys.stdin)
helpers.utcnow = lambda: datetime.datetime.fromtimestamp(data["now"], datetime.timezone.utc).replace(tzinfo=None)
class Answer:
    status = 200
    data = json.dumps(data["certs"]).encode()
chat._google_id_token_request = lambda url, method="GET", **kwargs: Answer()
out = {}
for name, extra in data["configs"].items():
    adapter = chat.GoogleChatAdapter(PlatformConfig(enabled=True, extra=extra))
    out[name] = [list(adapter.verify_http_event_request(header)) for header in data["headers"]]
print(json.dumps(out))
"""

# Each dimension's first value is the one Chat sends; the others are what a token may carry instead.
ISSUERS = ["https://accounts.google.com", "accounts.google.com", "https://accounts.google.com/",
           "https://evil.example", ["accounts.google.com"], None]
AUDIENCES = [AUDIENCE, AUDIENCE + "/", "https://other.example", [AUDIENCE], None]
WHO = [PUSHER, PUSHER.upper(), f"  {PUSHER} ", "second@example.com", "intruder@example.com", "", None, [PUSHER]]
ISSUED = [NOW - 60, NOW, NOW + 1, NOW + 100, NOW - 0.5, NOW + 0.5, "x", None, True]
EXPIRES = [NOW + 3600, NOW, NOW - 1, NOW + 0.5, NOW - 0.5, "x", None, 1e20, float("nan")]
ALGS = ["RS256", "HS256", "none", "RS512", "ES256", None]
KIDS = ["k1", "k2", "", "unknown", 5, None, "<absent>"]
SIGNERS = ["own", "other", "stranger"]   # the key the kid names, the other published key, an unknown key
CUTS = ["none", "flip", "two", "four", "garbage", "array"]
CLAIMS = {"iss": ISSUERS, "aud": AUDIENCES, "email": WHO, "iat": ISSUED, "exp": EXPIRES}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _token(rng: random.Random, keys: dict[str, rsa.RSAPrivateKey], stranger: rsa.RSAPrivateKey) -> str:
    """Chat's token with zero to three of its dimensions (a claim, absent or another value; the
    header's alg or kid; the signing key; a cut) changed."""
    claims: dict[str, Any] = {name: values[0] for name, values in CLAIMS.items()} | {"sub": "1"}
    header: dict[str, Any] = {"alg": "RS256", "typ": "JWT", "kid": "k1"}
    signer, cut = "own", "none"
    for dimension in rng.sample([*CLAIMS, "alg", "kid", "signer", "cut"], rng.choice([0, 0, 1, 1, 1, 2, 3])):
        if dimension in CLAIMS:
            if rng.random() < 0.15:
                del claims[dimension]
            else:
                claims[dimension] = rng.choice(CLAIMS[dimension][1:])
        elif dimension in ("alg", "kid"):
            header[dimension] = rng.choice((ALGS if dimension == "alg" else KIDS)[1:])
        elif dimension == "signer":
            signer = rng.choice(SIGNERS[1:])
        else:
            cut = rng.choice(CUTS[1:])
    if header["kid"] == "<absent>":
        del header["kid"]
    named = keys.get(header.get("kid") or "", keys["k1"])
    other = keys["k2"] if named is keys["k1"] else keys["k1"]
    token = sign(header, claims, {"own": named, "other": other, "stranger": stranger}[signer])
    head, body, signature = token.split(".")
    match cut:
        case "flip":
            return f"{head}.{body}.{signature[:-2]}{'A' if signature[-2] != 'A' else 'B'}{signature[-1]}"
        case "two":
            return f"{head}.{body}"
        case "four":
            return token + ".x"
        case "garbage":
            return f"!!!.{body}.{signature}"
        case "array":
            return f"{head}.{_b64(b'[1]')}.{signature}"
    return token


def _header(rng: random.Random, token: str) -> str:
    return rng.choice([f"Bearer {token}"] * 20 + [f"bearer {token}", token, f"Bearer   {token}  ", "", "Bearer ",
                                                   f"Basic {token}"])


async def _rewrite(url: str, headers: list[str], extra: dict[str, str]) -> list[list[Any]]:
    audience = extra.get("http_events_audience") or extra.get("http_events_url", "")
    verifier = Verifier(CertsRequest(url), audience=audience, emails=extra.get("http_events_service_account_email", ""))
    out = []
    for header in headers:
        code = await verifier.refusal(header)
        out.append([code is None, code or ""])
    return out


@requires_baseline
def test_push_tokens_get_mains_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(google.auth._helpers, "utcnow",
                        lambda: datetime.datetime.fromtimestamp(NOW, datetime.UTC).replace(tzinfo=None))
    rng = random.Random(20261211)
    first, second, stranger = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(3))
    standin = StandIn()
    try:
        standin.published_certs = {"k1": certificate(first), "k2": certificate(second)}
        headers = [_header(rng, _token(rng, {"k1": first, "k2": second}, stranger)) for _ in range(600)]
        good = sign({"alg": "RS256", "kid": "k2"}, {"iss": "accounts.google.com", "aud": AUDIENCE, "email": PUSHER,
                                                     "iat": NOW, "exp": NOW}, second)
        headers.append(f"Bearer {good}")   # issued and expiring this very second: accepted by both
        main = run_baseline(_MAIN, {"now": NOW, "certs": standin.published_certs, "configs": CONFIGS,
                                    "headers": headers})
        url = f"{standin.url}/oauth2/v1/certs"
        for name, extra in CONFIGS.items():
            mine = asyncio.run(_rewrite(url, headers, extra))
            differ = [(h[:60], m, r) for h, m, r in zip(headers, main[name], mine, strict=True) if m != r]
            assert not differ, f"{name}: {len(differ)} of {len(headers)} verdicts differ, e.g. {differ[:5]}"
        verdicts = {code for _ok, code in main["push"]}
        assert {"", "missing_google_bearer", "invalid_google_bearer", "unexpected_google_bearer_identity"} <= verdicts
        assert sum(ok for ok, _code in main["push"]) >= 100   # the batch reaches acceptance, not only refusals
        assert {code for _ok, code in main["pubsub_only"]} == {"google_chat_http_events_not_configured"}
    finally:
        standin.close()
