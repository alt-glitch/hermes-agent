"""discord and discord_admin against `main`, with Discord's REST API played by a local stand-in: the same
arguments, `DISCORD_BOT_TOKEN`, `discord.server_actions` config and recorded intents on both sides. Compared:
the schema each tool is rendered with (the action enum and description filtered by the members intent and the
allowlist, the message-content note, the tool dropped when nothing is left), every request Discord receives
(method, path, query, body, token, content type, user agent) and the result JSON, `main`'s refusals and
Discord's failures included. `main`'s requests reach the stand-in through its API base, ours through
`Endpoints`. The intents record our handler writes is read by `main`'s schema builder as by ours.
"""

import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.discord import run
from hermes.tools.net import Endpoints
from hermes.tools.registry.types import ConversationState, SurfaceContext, ToolContext, ToolOutcome
from hermes.tools.specs import RenderContext, family_schemas
from hermes.tools.specs import discord as spec
from hermes.tools.specs import discord_access as access

pytestmark = [pytest.mark.platforms("linux"), requires_main]

ORIGIN = "https://discord.com"
TOKEN = "bot-token-123"
DRIVER = r"""
import json, os, sys
case = json.load(sys.stdin)
from tools import discord_tool as d
d.DISCORD_API_BASE = os.environ["STANDIN"] + "/discord.com/api/v10"
if case["tool"] == "schema":
    out = {"discord": d.get_dynamic_schema_core(), "discord_admin": d.get_dynamic_schema_admin()}
else:
    handler = d.discord_core if case["tool"] == "discord" else d.discord_admin_handler
    out = handler(**{"action": "", **case["args"]})
print(json.dumps({"result": out}))
"""

GUILDS = [{"id": "1", "name": "Hermes", "icon": "abc", "owner": True, "permissions": "8"},
          {"id": "2", "name": "Other", "features": []}]
GUILD = {"id": "1", "name": "Hermes", "description": None, "owner_id": "9", "approximate_member_count": 40,
         "approximate_presence_count": 7, "features": ["COMMUNITY"], "premium_tier": 1, "verification_level": 2}
CHANNELS = [
    {"id": "10", "type": 4, "name": "Text", "position": 2},
    {"id": "11", "type": 4, "name": "Voice", "position": 1},
    {"id": "20", "type": 0, "name": "general", "parent_id": "10", "position": 1, "topic": "hi"},
    {"id": "21", "type": 0, "name": "random", "parent_id": "10", "position": 0, "nsfw": True},
    {"id": "22", "type": 2, "name": "lounge", "parent_id": "11"},
    {"id": "23", "type": 15, "name": "forum", "parent_id": "999", "position": 5},
    {"id": "24", "type": 99, "name": "odd"},
]
CHANNEL = {"id": "20", "type": 0, "name": "general", "guild_id": "1", "topic": None, "position": 1,
           "parent_id": "10", "rate_limit_per_user": 5, "last_message_id": "77"}
ROLES = [{"id": "1", "name": "@everyone", "position": 0, "color": 0},
         {"id": "3", "name": "Mod", "position": 2, "color": 16711680, "hoist": True, "mentionable": True},
         {"id": "4", "name": "Bot", "position": 2, "managed": True}]
MEMBER = {"user": {"id": "5", "username": "ann", "global_name": "Ann", "avatar": "av"}, "nick": "annie",
          "roles": ["3"], "joined_at": "2024-01-01T00:00:00Z", "premium_since": None}
MESSAGES = [
    {"id": "100", "content": "héllo", "author": {"id": "5", "username": "ann", "global_name": "Ann"},
     "timestamp": "t1", "edited_timestamp": None, "pinned": True,
     "attachments": [{"filename": "a.png", "url": "https://cdn/a.png", "size": 3, "id": "x"}],
     "reactions": [{"emoji": {"name": "👍"}, "count": 2}, {"emoji": {"id": "1"}}]},
    {"id": "101", "author": {"id": "6", "username": "bot", "bot": True}, "timestamp": "t2"},
]
PINS = [{"id": "100", "content": "x" * 300, "author": {"username": "ann"}, "timestamp": "t1"}, {"id": "102"}]
THREAD = {"id": "500", "name": "Plans", "type": 11}
NO_CONTENT = {"has_members_intent": True, "has_message_content": False, "detected": True}
NO_MEMBERS = {"has_members_intent": False, "has_message_content": False, "detected": True}
ALL = {"has_members_intent": True, "has_message_content": True, "detected": True}
BIG = "e" * (70 * 1024)


def _admin(action: str, **args: Any) -> dict[str, Any]:
    return {"tool": "discord_admin", "args": {"action": action, **args}}


def _core(action: str, **args: Any) -> dict[str, Any]:
    return {"tool": "discord", "args": {"action": action, **args}}


CASES: dict[str, dict[str, Any]] = {
    "list-guilds": _admin("list_guilds"),
    "server-info": _admin("server_info", guild_id="1"),
    "list-channels": _admin("list_channels", guild_id="1"),
    "channel-info": _admin("channel_info", channel_id="20"),
    "list-roles": _admin("list_roles", guild_id="1"),
    "member-info": _admin("member_info", guild_id="1", user_id="5"),
    "search-members": _core("search_members", guild_id="1", query="an"),
    "search-members-limits": _core("search_members", guild_id=1, query="an", limit=500),
    "search-members-bad-limit": _core("search_members", guild_id="1", query="an", limit="many"),
    "search-members-null-limit": _core("search_members", guild_id="1", query="an", limit=None),
    "fetch-messages": _core("fetch_messages", channel_id="20"),
    "fetch-messages-paged": _core("fetch_messages", channel_id="20", limit=5, before="100", after="90"),
    "fetch-messages-bad-before": _core("fetch_messages", channel_id="20", before="12a"),
    "list-pins": _admin("list_pins", channel_id="20"),
    "pin": _admin("pin_message", channel_id="20", message_id="100"),
    "unpin": _admin("unpin_message", channel_id="20", message_id="100"),
    "delete": _admin("delete_message", channel_id="20", message_id=100),
    "thread": _core("create_thread", channel_id="20", name="Plans"),
    "thread-anchored": _core("create_thread", channel_id="20", name="Plans", message_id="100",
                             auto_archive_duration=60),
    "add-role": _admin("add_role", guild_id="1", user_id="5", role_id="3"),
    "remove-role": _admin("remove_role", guild_id="1", user_id="5", role_id="3"),
    "no-token": {**_core("fetch_messages", channel_id="20"), "env": {}},
    "admin-action-on-core": _core("list_guilds"),
    "no-action": {"tool": "discord", "args": {}},
    "disabled-string": {**_core("create_thread", channel_id="20", name="x"),
                        "config": "discord:\n  server_actions: fetch_messages, bogus\n"},
    "disabled-list": {**_admin("list_roles", guild_id="1"),
                      "config": "discord:\n  server_actions:\n  - list_guilds\n  - search_members\n"},
    "disabled-none-left": {**_admin("list_guilds"), "config": "discord:\n  server_actions: ' , '\n"},
    "allowed-list": {**_admin("list_guilds"), "config": "discord:\n  server_actions: [list_guilds]\n"},
    "missing-args": _admin("add_role", guild_id="1", role_id=""),
    "bad-snowflake": _admin("server_info", guild_id="1/../2"),
    "unicode-digits": _admin("server_info", guild_id="\uff11\uff12\uff13"),   # fullwidth digits 1, 2, 3
    "trailing-newline": _admin("channel_info", channel_id="20\n"),
    "list-id": _admin("channel_info", channel_id=["20"]),
    "forbidden-pin": {**_admin("pin_message", channel_id="20", message_id="100"),
                      "reply": Reply({"message": "Missing Permissions", "code": 50013}, 403)},
    "forbidden-no-hint": {**_admin("list_guilds"), "reply": Reply({"message": "Missing Access"}, 403)},
    "not-found": {**_admin("channel_info", channel_id="20"),
                  "reply": Reply({"message": "Unknown Channel", "code": 10003}, 404)},
    "huge-error": {**_admin("channel_info", channel_id="20"), "reply": Reply(BIG, 500)},
    "long-error": {**_admin("channel_info", channel_id="20"), "reply": Reply("z" * 3000, 500)},
    "not-json": {**_admin("channel_info", channel_id="20"), "reply": Reply("oops", 200)},
    "no-id": {**_admin("channel_info", channel_id="20"), "reply": Reply({"type": 0}, 200)},
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "unrecorded": {},
    "no-content": {"caps": NO_CONTENT},
    "no-members": {"caps": NO_MEMBERS},
    "all-intents": {"caps": ALL},
    "stale-record": {"caps": NO_MEMBERS, "age": 25 * 3600},
    "other-token": {"caps": NO_MEMBERS, "key_token": "another"},
    "allow-string": {"config": "discord:\n  server_actions: 'fetch_messages, list_pins,bogus'\n", "caps": NO_CONTENT},
    "allow-list": {"config": "discord:\n  server_actions:\n  - list_guilds\n  - search_members\n"},
    "allow-admin-only": {"config": "discord:\n  server_actions: list_guilds,pin_message\n"},
    "allow-gated-only": {"config": "discord:\n  server_actions: [member_info, search_members]\n", "caps": NO_MEMBERS},
    "allow-empty": {"config": "discord:\n  server_actions: ''\n"},
    "allow-number": {"config": "discord:\n  server_actions: 5\n"},
    "no-token": {"env": {}},
}


def _routes(stand: StandIn, reply: Reply | None) -> None:
    base = "/discord.com/api/v10"
    table = {
        f"GET {base}/users/@me/guilds": GUILDS, f"GET {base}/guilds/1": GUILD,
        f"GET {base}/guilds/1/channels": CHANNELS,
        f"GET {base}/channels/20": CHANNEL, f"GET {base}/guilds/1/roles": ROLES,
        f"GET {base}/guilds/1/members/5": MEMBER, f"GET {base}/guilds/1/members/search": [MEMBER, {"user": {}}],
        f"GET {base}/channels/20/messages": MESSAGES, f"GET {base}/channels/20/pins": PINS,
        f"POST {base}/channels/20/threads": THREAD, f"POST {base}/channels/20/messages/100/threads": THREAD,
    }
    stand.routes.update({key: reply or Reply(body) for key, body in table.items()})
    for key in (f"PUT {base}/channels/20/pins/100", f"DELETE {base}/channels/20/pins/100",
                f"DELETE {base}/channels/20/messages/100", f"PUT {base}/guilds/1/members/5/roles/3",
                f"DELETE {base}/guilds/1/members/5/roles/3"):
        stand.routes[key] = reply or Reply(b"", 204)
    stand.routes[f"GET {base}/applications/@me"] = Reply({"id": "app", "flags": 1 << 15})


def _home(root: Path, case: dict[str, Any]) -> Path:
    home = root / "home"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(case.get("config", ""))
    if "caps" in case:
        (home / "cache").mkdir()
        key = access.token_key(case.get("key_token", TOKEN))
        record = {key: {"caps": case["caps"], "ts": time.time() - case.get("age", 0)}}
        access.cache_file(home).write_text(json.dumps(record))
    if "record" in case:
        (home / "cache").mkdir()
        access.cache_file(home).write_text(case["record"])
    return home


def _main(case: dict[str, Any], stand: StandIn, root: Path) -> Any:
    home = _home(root, case)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root),
           "STANDIN": stand.url, **case.get("env", {"DISCORD_BOT_TOKEN": TOKEN})}
    proc = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER], input=json.dumps(case),
                          capture_output=True, text=True, env=env, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])["result"]


def _environ(root: Path, home: Path, case: dict[str, Any]) -> dict[str, str]:
    return {"HOME": str(root), "HERMES_HOME": str(home), "PATH": "/usr/bin:/bin",
            **case.get("env", {"DISCORD_BOT_TOKEN": TOKEN})}


def _render(home: Path, environ: dict[str, str]) -> dict[str, Any]:
    config = ConfigStore(home).load(lookup=environ.get)
    surface = SurfaceContext(platform="discord", model="m", provider="", oneshot=False, config=config, environ=environ)
    schemas = family_schemas("discord")
    return {name: spec.render(schemas[name], RenderContext(surface, frozenset())) if spec.available(surface) else None
            for name in spec.TOOLS}


def _call(home: Path, root: Path, environ: dict[str, str], case: dict[str, Any], stand: StandIn) -> str:
    config = ConfigStore(home).load(lookup=environ.get)
    ctx = ToolContext(home=Home.at(home), cwd=root, environ=environ, config=config, session_id="s",
                      platform="discord", state=ConversationState())
    result = run(case["tool"], case["args"], ctx, Endpoints(stand.rebase([ORIGIN])))
    return result.content if isinstance(result, ToolOutcome) else result


def _seen(requests: list[Recorded]) -> list[dict[str, Any]]:
    return [{"method": r.method, "path": r.path, "query": r.query, "body": r.json(),
             "auth": r.headers.get("authorization"), "type": r.headers.get("content-type"),
             "agent": r.headers.get("user-agent")} for r in requests]


@pytest.mark.parametrize("name", list(CASES))
def test_discord_call_matches_main(name: str, tmp_path: Path) -> None:
    case: dict[str, Any] = {"caps": ALL, **CASES[name]}   # intents recorded: neither side asks Discord for them
    with StandIn() as stand:
        _routes(stand, case.pop("reply", None))
        theirs = _main(case, stand, tmp_path / "m")
        their_requests = _seen(stand.requests)
        stand.requests.clear()
        home = _home(tmp_path / "o", case)
        mine = _call(home, tmp_path / "o", _environ(tmp_path / "o", home, case), case, stand)
        my_requests = _seen(stand.requests)
    assert my_requests == their_requests
    assert mine == theirs
    assert TOKEN not in mine


@pytest.mark.parametrize("name", list(SCHEMAS))
def test_discord_schema_matches_main(name: str, tmp_path: Path) -> None:
    case = {"tool": "schema", **SCHEMAS[name]}
    with StandIn() as stand:
        _routes(stand, None)
        theirs = _main(case, stand, tmp_path / "m")
    home = _home(tmp_path / "o", case)
    mine = _render(home, _environ(tmp_path / "o", home, case))
    assert json.dumps(mine) == json.dumps(theirs)   # key order and the enum's order are what the model reads


def test_the_intents_our_call_records_are_main_s_reading(tmp_path: Path) -> None:
    """A call with no record asks Discord once (here: the members intent, no message content) and writes the
    record; the next schema, ours or `main`'s from the same file, carries the message-content note."""
    case: dict[str, Any] = {"tool": "discord", "args": {"action": "fetch_messages", "channel_id": "20"}}
    with StandIn() as stand:
        _routes(stand, None)
        home = _home(tmp_path / "o", case)
        environ = _environ(tmp_path / "o", home, case)
        _call(home, tmp_path / "o", environ, case, stand)
        _call(home, tmp_path / "o", environ, case, stand)
        asked = [r.path for r in stand.requests if r.path.endswith("/applications/@me")]
        record = access.cache_file(home).read_text()
        mine = _render(home, environ)
        theirs = _main({"tool": "schema", "record": record}, stand, tmp_path / "m")
    assert len(asked) == 1
    assert json.loads(record)[access.token_key(TOKEN)]["caps"] == NO_CONTENT
    assert "MESSAGE_CONTENT" in mine["discord"]["description"]
    assert json.dumps(mine) == json.dumps(theirs)
