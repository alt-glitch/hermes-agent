"""The Webhooks page lists the profile's subscriptions as main's dashboard does (`GET /api/webhooks`,
hermes_cli/web_routers/ops.py `_webhook_route_summary`): the same rows, fields and URL for routes this version
created and for older routes `hermes webhook` or main wrote (no signature pin, no `enabled`, odd types)."""

import json
from typing import Any

from tests.differential.baseline import requires_baseline, run_baseline
from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio

MAIN = """
import json, sys
import hermes_cli.webhook as wh
from hermes_cli.web_routers.ops import _webhook_route_summary
base = wh._get_webhook_base_url()
print(json.dumps({"enabled": wh._is_webhook_enabled(), "base_url": base,
                  "subscriptions": [_webhook_route_summary(n, r, base) for n, r in wh._load_subscriptions().items()]}))
"""

OLDER = {
    "legacy": {"description": "From the CLI", "events": ["issues"], "secret": "s", "prompt": "p", "deliver": "log"},
    "off": {"secret": "", "enabled": False, "deliver_only": True, "deliver": "discord", "script": "x.py",
            "skills": ["a", "b"], "created_at": "2026-01-02T03:04:05Z", "signature": "github"},
    "bare": {},
}


@requires_baseline
def test_the_listing_is_mains(stdio: Any) -> None:
    peer, log = stdio([])
    home = log.parent / "home"
    with (home / "config.yaml").open("a") as config:
        config.write("platforms:\n  webhook:\n    enabled: true\n    extra:\n      host: 0.0.0.0\n      port: 8700\n")
    peer.call("webhooks.create", {"name": "made-here", "events": ["push"], "prompt": "Go.", "deliver": "slack",
                                  "deliver_only": True, "signature": "gitlab"})
    store = home / "webhook_subscriptions.json"
    store.write_text(json.dumps({**json.loads(store.read_text()), **OLDER}, indent=2))
    ours = peer.call("webhooks.list", {})
    theirs = run_baseline(MAIN, {}, home=str(home))
    assert len(ours["subscriptions"]) == 4
    assert ours == theirs
