"""The Messaging page's platforms against main's `GET /api/messaging/platforms` on an empty home (recorded in
scripts/contracts/desktop/main/backdrop.json): the same platforms in main's order and names, each with main's
description and setup guide, and the same settings with main's words and required/advanced flags. Values never
come from the recording.

main also lists `api_server` and `relay` as platforms; the rewrite's gateway runs neither as a platform adapter
(plans/panels.md, Messaging gaps), so they are the only ids main shows that this page does not.
"""

import json
import os
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.gateway.messaging import Messaging
from hermes.gateway.platforms import SPECS

MAIN = Path(__file__).parents[2] / "scripts/contracts/desktop/main/backdrop.json"


def _main_platforms() -> list[dict]:
    return json.loads(MAIN.read_text(encoding="utf-8"))["rest"]["/api/messaging/platforms"]["body"]["platforms"]


def _channels(root: Path):
    store = ConfigStore(root)
    return Messaging(root, SPECS, {}, store.user(), inherited={}, launch=False).channels()


def test_the_platforms_main_lists_in_its_order_and_names(tmp_path: Path) -> None:
    ours = _channels(tmp_path).channels
    theirs = _main_platforms()
    shown = {channel.platform for channel in ours}
    assert [(c.platform, c.label) for c in ours] == [(p["id"], p["name"]) for p in theirs if p["id"] in shown]
    assert {p["id"] for p in theirs} - shown == {"api_server", "relay"}
    assert shown <= {p["id"] for p in theirs}


def test_each_platform_has_mains_copy_and_settings(tmp_path: Path) -> None:
    ours = {channel.platform: channel for channel in _channels(tmp_path).channels}
    for platform in _main_platforms():
        channel = ours.get(platform["id"])
        if channel is None:
            continue
        assert channel.description == platform["description"]
        assert channel.docs_url == platform["docs_url"]
        expected = [(f["key"], f["prompt"], f["description"], f["url"] or None, f["required"], f["advanced"])
                    for f in platform["env_vars"]]
        if expected:
            assert [(f.name, f.label, f.help, f.url, f.required, f.advanced) for f in channel.fields] == expected


def test_the_in_process_loopback_is_listed_only_once_set_up(tmp_path: Path) -> None:
    assert "loopback" not in {c.platform for c in _channels(tmp_path).channels}
    (tmp_path / "config.yaml").write_text("loopback:\n  enabled: true\n")
    assert "loopback" in {c.platform for c in _channels(tmp_path).channels}


def test_no_recorded_value_reaches_the_page(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith(("TELEGRAM_", "DISCORD_"))}
    store = ConfigStore(tmp_path)
    channels = Messaging(tmp_path, SPECS, {}, store.user(), inherited=env, launch=False).channels().channels
    telegram = next(c for c in channels if c.platform == "telegram")
    assert all(field.source == "missing" and field.value in (None, "") for field in telegram.fields)


def _available(root: Path) -> list[dict]:
    """`messaging.list` through the server's dispatcher, as the desktop asks a gateway for it."""
    from queue import Queue

    from hermes.core.home import Home
    from hermes.rpc.assembly import start
    from hermes.rpc.server import Connection

    app = start(Home.at(root))
    app.services.messaging = Messaging(root, SPECS, {}, {}, inherited={}, launch=False)
    replies: Queue[str] = Queue()
    socket = Connection(send=replies.put, authenticated_socket=True)
    try:
        for index, (method, params) in enumerate((("hello", {"protocol": 1, "client": "tui"}),
                                                  ("messaging.list", {}))):
            app.dispatcher.receive(socket, json.dumps({"jsonrpc": "2.0", "id": index, "method": method,
                                                       "params": params}))
            reply = json.loads(replies.get(timeout=30))
        return reply["result"]["available"]
    finally:
        app.close()


def test_available_to_install_is_mains_list_in_mains_order_names_and_summaries(tmp_path: Path) -> None:
    """main's catalog_platform_listing.available_catalog_platforms: the catalogue's own title (else its name),
    the description's first sentence, sorted by title. Every row both list is the same, in the same order."""
    theirs = json.loads(MAIN.read_text(encoding="utf-8"))["rest"]["/api/messaging/platforms"]["body"]["available"]
    ours = _available(tmp_path)
    names = {row["name"] for row in ours} & {row["name"] for row in theirs}
    assert len(names) >= 5
    assert [(r["name"], r["title"], r["summary"], r["badge"]) for r in ours if r["name"] in names] == \
        [(r["name"], r["title"], r["summary"], r["badge"]) for r in theirs if r["name"] in names]
    assert [row["title"].lower() for row in ours] == sorted(row["title"].lower() for row in ours)
