"""The generic webhook platform against `main`, in `main`'s own interpreter.

Generated inputs go through `main`'s `WebhookAdapter` (`_render_prompt`, `_render_delivery_extra`,
`_validate_signature` with every header family, pins, stale and fresh timestamps, `whsec_` secrets),
its `WebhookRouteProcessor.route_filters_match` (every operator and group) and
`_WebhookDeliveryIdentity.session_chat_id`, and through the rewrite's `_payload.render`,
`render_extra`, `Filters.match`, `_sign.valid` and `chat_id`: the outputs must be equal.

Session keys are not compared byte for byte: `main` keyed a delivery as chat type `webhook`
(`agent:main:webhook:webhook:<chat id>:webhook:<route>`), a type the gateway contract's `ChatType`
lacks; the rewrite keys it as a group and escapes the `:`s (GD-03). Each delivery is its own
conversation, never resumed, so no user's history depends on it (reported under "needs from gateway").

Skipped unless `HERMES_BASELINE` is set (see `baseline.py`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import random
import tempfile
import time
from pathlib import Path
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway.platforms.webhook import _sign, chat_id
from hermes.gateway.platforms.webhook._payload import Filters, render, render_extra

_CODE = r"""
import json, sys, types
from multidict import CIMultiDict
from gateway.config import PlatformConfig
from gateway.platforms.webhook import WebhookAdapter, _WebhookDeliveryIdentity
from gateway.platforms.webhook_filters import WebhookRouteProcessor
data = json.load(sys.stdin)
adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={}))
processor = WebhookRouteProcessor()
out = {"render": [], "extra": [], "filters": [], "sign": [], "chat": []}
for case in data["render"]:
    out["render"].append(adapter._render_prompt(case["template"], case["payload"], case["event"], case["route"]))
    out["extra"].append(adapter._render_delivery_extra(case["extra"], case["payload"]))
for case in data["filters"]:
    out["filters"].append(processor.route_filters_match({"filters": case["filters"]}, case["payload"], case["event"],
                                                        case["headers"]))
for case in data["sign"]:
    request = types.SimpleNamespace(headers=CIMultiDict(case["headers"]), match_info={"route_name": "r"})
    out["sign"].append(adapter._validate_signature(request, case["body"].encode(), case["secret"], case["pin"]))
for case in data["chat"]:
    out["chat"].append(_WebhookDeliveryIdentity.from_parts(case[0], case[1], case[2]).session_chat_id)
print(json.dumps(out))
"""

PAYLOADS = [{"number": 42, "pull_request": {"title": "Fix", "user": {"login": "ada"}, "labels": ["bug", "hermes"]},
             "repository": {"full_name": "acme/w"}, "payload": {"priority": 4, "labels": ["hermes"]}},
            {"event_type": "item:updated", "detail": "disk", "list": [1, {"a": "b"}], "n": None, "flag": True},
            {"text": "ünïcode {braces}", "nested": {"deep": {"x": "y" * 3000}}}]
TEMPLATES = ["", "Review PR #{number}: {pull_request.title}", "{__raw__}", "{event_type}/{missing.key}",
             "{pull_request}", "{list}", "{nested.deep.x}", "{text} {flag} {n}", "{pull_request.user.login.x}",
             "{ spaced }", "{a-b}"]
FILTERS: list[Any] = [
    [{"field": "pull_request.user.login", "equals": "ada"}], {"field": "payload.labels", "contains": "hermes"},
    [{"field": "pull_request.labels.1", "equals": "hermes"}], [{"field": "number", "in": [41, 42]}],
    [{"field": "event", "regex": "^item:"}], [{"field": "headers.X-GitHub-Event", "equals": "push"}],
    [{"field": "nothing", "missing": True}], [{"field": "detail", "exists": False}],
    [{"any": [{"field": "payload.priority", "equals": 4}, {"field": "detail", "equals": "cpu"}]}],
    [{"not": {"field": "flag", "equals": True}}], [{"all": [{"field": "text", "contains": "{braces}"}]}],
    [{"field": "number", "not_equals": 42}], [{"field": "list", "contains": 1}], [{"field": "x"}], "bogus",
    [{"field": "detail", "regex": "["}], [], [{"field": "pull_request", "contains": "title"}],
]


def _mac(secret: str, data: bytes) -> str:
    return hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()


def _signed(rng: random.Random) -> dict[str, Any]:
    secret = rng.choice(["s3cret", "whsec_" + base64.b64encode(b"key-bytes").decode(), "whsec_", "other"])
    signer = rng.choice(["s3cret", secret])
    body = json.dumps({"n": rng.randint(0, 9)})
    stamp = str(int(time.time()) + rng.choice([0, 0, -1000, 1000]))
    raw = body.encode()
    key = base64.b64decode(signer[6:]) if signer.startswith("whsec_") else signer.encode()
    families = {
        "github": {"X-Hub-Signature-256": "sha256=" + _mac(signer, raw)},
        "gitlab": {"X-Gitlab-Token": signer},
        "linear": {"Linear-Signature": _mac(signer, raw)},
        "v1": {"X-Webhook-Signature": _mac(signer, raw)},
        "v2": {"X-Webhook-Signature-V2": _mac(signer, stamp.encode() + b"." + raw), "X-Webhook-Timestamp": stamp},
        "v2-bare": {"X-Webhook-Signature-V2": _mac(signer, raw)},
        "standard": {"webhook-id": "m1", "webhook-timestamp": stamp, "webhook-signature": "v1," + base64.b64encode(
            hmac.new(key, b"m1." + stamp.encode() + b"." + raw, hashlib.sha256).digest()).decode()},
        "svix": {"svix-id": "m1", "svix-timestamp": stamp, "svix-signature": "v0,x v1," + base64.b64encode(
            hmac.new(key, b"m1." + stamp.encode() + b"." + raw, hashlib.sha256).digest()).decode()},
        "none": {},
    }
    headers: dict[str, str] = {}
    for name in rng.sample(sorted(families), rng.choice([1, 1, 2])):
        headers |= families[name]
    return {"headers": headers, "body": body, "secret": secret,
            "pin": rng.choice([None, "generic", "github", "gitlab", "linear"])}


@requires_baseline
def test_templates_filters_signatures_and_chat_ids_match_main() -> None:
    rng = random.Random(11)
    render_cases: list[dict[str, Any]] = [{"template": rng.choice(TEMPLATES), "payload": rng.choice(PAYLOADS),
                     "event": rng.choice(["pull_request", "", "item:updated"]), "route": rng.choice(["r", "gh-pr"]),
                     "extra": {"repo": "{repository.full_name}", "pr_number": "{number}", "n": 3}}
                    for _ in range(300)]
    filter_cases: list[dict[str, Any]] = [{"filters": rng.choice(FILTERS), "payload": rng.choice(PAYLOADS),
                     "event": rng.choice(["item:updated", "push"]),
                     "headers": rng.choice([{"X-GitHub-Event": "push"}, {}])} for _ in range(400)]
    sign_cases = [_signed(rng) for _ in range(600)]
    chats: list[tuple[Any, Any, Any]] = [
        (rng.choice([None, "default", "coder"]), rng.choice(["r", "a:b", "ü/x"]), rng.choice(["d1", "x:y%z"]))
                                         for _ in range(50)]
    want = run_baseline(_CODE, {"render": render_cases, "filters": filter_cases, "sign": sign_cases, "chat": chats})
    for case, expected in zip(render_cases, want["render"], strict=True):
        assert render(case["template"], case["payload"], case["event"], case["route"]) == expected, case
    for case, expected in zip(render_cases, want["extra"], strict=True):
        assert render_extra(case["extra"], case["payload"]) == expected
    with tempfile.TemporaryDirectory() as home:
        filters = Filters(Path(home))
        for case, expected in zip(filter_cases, want["filters"], strict=True):
            assert filters.match(case["filters"], case["payload"], case["event"], case["headers"]) == expected, case
    accepted = 0
    for case, expected in zip(sign_cases, want["sign"], strict=True):
        headers = {k.lower(): v for k, v in case["headers"].items()}
        got = _sign.valid(headers, case["body"].encode(), case["secret"], case["pin"], "r", set())
        assert got == expected, case
        accepted += got
    assert accepted > 50
    for case, expected in zip(chats, want["chat"], strict=True):
        assert chat_id(case[0], case[1], case[2]) == expected
