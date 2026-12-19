"""The Webhooks page's verbs over the real server (`python -m hermes.rpc --stdio`), as main's /api/webhooks
routes answer them (hermes_cli/web_routers/ops.py): the receiver's switch and base URL from config, a route
created into `webhook_subscriptions.json` (0600, its secret answered once and never read back), main's refusals
(receiver off, a bad name, direct delivery to `log`), a disabled route kept on disk, a delete, and a create over a
disabled route that keeps it disabled (main `_replace_subscription`)."""

import json
import stat
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio


def _refused(peer: Any, method: str, params: dict[str, Any]) -> dict[str, Any]:
    ident = peer.request(method, params)
    peer.pump(lambda: ident in peer.replies)
    return peer.replies.pop(ident)["error"]


def test_the_webhooks_page_verbs_answer_as_mains_routes(stdio: Any) -> None:
    peer, log = stdio([])
    home = log.parent / "home"
    store = home / "webhook_subscriptions.json"
    assert peer.call("webhooks.list", {}) == {"enabled": False, "base_url": "http://localhost:8644",
                                              "subscriptions": []}
    off = _refused(peer, "webhooks.create", {"name": "push"})
    assert off["message"] == "Webhook platform is not enabled. Enable it from the Webhooks page first."

    with (home / "config.yaml").open("a") as config:
        config.write("platforms:\n  webhook:\n    enabled: true\n    extra:\n      host: '::1'\n      port: 9001\n")
    assert peer.call("webhooks.list", {})["base_url"] == "http://[::1]:9001"
    bad = _refused(peer, "webhooks.create", {"name": "-push"})
    assert (bad["data"]["kind"], bad["message"]) == (
        "invalid_params", "Invalid name. Use lowercase alphanumeric with hyphens/underscores.")
    direct = _refused(peer, "webhooks.create", {"name": "x", "deliver_only": True})
    assert direct["message"] == "Direct delivery requires a real target (telegram, discord, …), not 'log'."

    made = peer.call("webhooks.create", {"name": "GitHub Push", "events": [" push ", ""], "skills": ["triage"],
                                         "prompt": "Summarise.", "deliver": "telegram", "deliver_chat_id": "42"})
    route, secret = made["route"], made["secret"]
    assert route["name"] == "github-push" and route["url"] == "http://[::1]:9001/webhooks/github-push"
    assert route["events"] == ["push"] and route["signature"] == "generic" and route["secret_set"] is True
    assert route["description"] == "Dashboard-created subscription: github-push" and route["enabled"] is True
    stored = json.loads(store.read_text())["github-push"]
    assert stored["secret"] == secret and stored["deliver_extra"] == {"chat_id": "42"}
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    listed = peer.call("webhooks.list", {})["subscriptions"]
    assert listed == [route] and secret not in json.dumps(listed)

    assert peer.call("webhooks.set_enabled", {"name": "GitHub-Push", "enabled": False}) == {"ok": True}
    assert json.loads(store.read_text())["github-push"]["enabled"] is False
    # A create over a disabled route replaces it and keeps it off; an omitted signature keeps the pin.
    again = peer.call("webhooks.create", {"name": "github-push"})["route"]
    assert again["enabled"] is False and again["signature"] == "generic"
    assert _refused(peer, "webhooks.set_enabled", {"name": "nope", "enabled": True})["message"] == (
        "No subscription named 'nope'")
    assert peer.call("webhooks.delete", {"name": "github-push"}) == {"ok": True}
    assert json.loads(store.read_text()) == {}
    assert _refused(peer, "webhooks.delete", {"name": "github-push"})["data"]["kind"] == "not_found"
