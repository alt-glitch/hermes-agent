"""The rewrite on a home written by `main`'s own gateway: every chat finds the conversation `main`
stored for it, a proven collision is told apart, and booting does not move a route.

The home comes from `main_home.py` (`main`'s real `hermes gateway run`, its adapters fed by the
platform stand-ins): `OUT/home` and `OUT/stored.json`, per chat the platform event that reached
`main` and the `gateway_routing` row it touched. `HERMES_MAIN_HOME=OUT` reuses one already built;
otherwise it is built into a pytest temp dir (about a minute). Every test works on its own copy.

1. Each stored event goes through the rewrite's own adapter translation (the adapter object its
   factory builds from the home's config.yaml and .env), and the resulting ChatRef/Sender through
   `Router.route` on the copied `state.db`, with the scope `main` stored (`<original home>/sessions`):
   the stored key and session come back, `created` is False, and no `gateway_routing` row changes.
2. A newcomer whose `main` key is a stored chat's key (a Telegram forum topic `111` in group -4001
   against the group's sender `111`; a Matrix DM room `!dm` with thread `example.org` against the DM
   room `!dm:example.org`) gets `<key>#2` and its own session; the stored chat keeps its own.
3. The real rewrite gateway (`python -m hermes.gateway`, no platform configured) boots twice on the
   copy: the second boot changes no `gateway_routing` or `sessions` row and no `sessions.json`, and
   no boot changes a route `main` wrote.

The routing checks open `state.db` with `Database(path, conn)` instead of `Database.open`: `main`
writes schema v35 and `Database.open` refuses anything but v36. The router reads only
`gateway_routing` and `sessions.ended_at`, the same in both; the boot test opens the store the real
way and so judges the upgrade itself.
"""

import asyncio
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from baseline import requires_baseline

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "tests" / "integration"))

import matrix_standin  # noqa: E402
import slack_standin  # noqa: E402

# main_home.py drives main's Slack and Teams adapters with SDKs read from sites built on the work machine.
_SITES = [Path(os.environ.get("HERMES_MAIN") or "/home/dev/workspaces/_refs/hermes-baseline").parent / site
          for site in ("tmp/platforms/slack/site", "tmp/platforms/teams/site")]
pytestmark = [requires_baseline, pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_MAIN_HOME") and not all(s.is_dir() for s in _SITES),
                                 reason="building main's home needs its Slack and Teams SDK sites, as main_home.py's "
                                        "SHARED_SITES (or HERMES_MAIN_HOME naming a built one)")]

TELEGRAM_BOT = {"id": 999, "is_bot": True, "first_name": "Hermes", "username": "hermes_test_bot"}  # the stand-in's
READY = "Press Ctrl+C to stop"


# --- the home -----------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """`main_home.py`'s OUT dir: `home/` and `stored.json`. Never written to."""
    given = os.environ.get("HERMES_MAIN_HOME")
    if given:
        out = Path(given).resolve()
    else:
        out = tmp_path_factory.mktemp("mainhome")
        subprocess.run([sys.executable, str(HERE / "main_home.py"), str(out)], check=True, timeout=1200, cwd=REPO)
    assert (out / "stored.json").is_file() and (out / "home" / "state.db").is_file(), f"no main home in {out}"
    return out


@dataclass
class World:
    original: Path                  # the home `main` wrote, as stored.json names it (scopes hold this path)
    home: Path                      # this test's copy
    stored: dict[str, Any]
    _dbs: dict[Path, Any] = field(default_factory=dict)

    def here(self, path: str | Path) -> Path:
        """A path `main` recorded, inside the copy."""
        return self.home / Path(path).relative_to(self.original)

    def db(self, path: Path) -> Any:
        from hermes.store.db import BUSY_TIMEOUT_MS, Database

        if path not in self._dbs:
            conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False)
            self._dbs[path] = Database(path, conn)
        return self._dbs[path]

    def close(self) -> None:
        for db in self._dbs.values():
            db.close()


@pytest.fixture
def world(built: Path, tmp_path: Path) -> Iterator[World]:
    stored = json.loads((built / "stored.json").read_text())
    copy = tmp_path / "home"
    shutil.copytree(built / "home", copy, symlinks=True)
    found = World(Path(stored["home"]), copy, stored)
    yield found
    found.close()


def databases(home: Path) -> list[Path]:
    return sorted([home / "state.db", *home.glob("profiles/*/state.db")])


def rows(db: Path, query: str) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return conn.execute(query).fetchall()
    finally:
        conn.close()


def routing(home: Path) -> dict[str, list[tuple[Any, ...]]]:
    return {str(db.relative_to(home)): rows(db, "SELECT scope, session_key, entry_json, updated_at FROM gateway_routing"
                                                " ORDER BY scope, session_key") for db in databases(home)}


def sessions(home: Path) -> dict[str, list[tuple[Any, ...]]]:
    return {str(db.relative_to(home)): rows(db, "SELECT * FROM sessions ORDER BY id") for db in databases(home)}


def mirrors(home: Path) -> dict[str, bytes]:
    return {str(p.relative_to(home)): p.read_bytes() for p in sorted(home.glob("**/sessions/sessions.json"))}


def schema(home: Path) -> dict[str, list[tuple[Any, ...]]]:
    return {str(db.relative_to(home)): rows(db, "SELECT version FROM schema_version") for db in databases(home)}


# --- the rewrite's adapters, built as its gateway builds them from the home ---------------------------


class Adapters:
    """Each platform's adapter, from its factory with the profile's settings (config.yaml + .env),
    and its translation of one stored event to (ChatRef, Sender, message id)."""

    def __init__(self, home: Path) -> None:
        from hermes.core.home import Home
        from hermes.gateway import platforms
        from hermes.gateway.config import GatewaySettings, platform_settings
        from hermes.gateway.process.serve import load_config, profile_environ

        self.home = Home.at(home)
        self.environ = profile_environ(self.home, {})
        self.tree, self.user = load_config(self.home, self.environ, quiet=True)
        self.settings = GatewaySettings.parse(self.tree, self.environ)
        self.adapters: dict[str, Any] = {}
        for spec in platforms.SPECS:
            configured = platform_settings(self.tree, self.user, self.environ, spec.name, spec.env, spec.env_prefix,
                                           home_env=spec.home_env, home_default=spec.home_default)
            if configured is not None and spec.name in ("telegram", "signal", "simplex", "matrix", "slack", "teams"):
                self.adapters[spec.name] = spec.load()(configured, self.home)
        self._matrix_ready = False
        self._slack: Any = None

    def matrix_rooms(self, extra: Mapping[str, dict[str, str]] = {}) -> None:
        """The room state `main`'s Matrix adapter synced from the stand-in (`main_home.py`'s rooms)."""
        adapter = self.adapters["matrix"]
        standin = matrix_standin.StandIn()
        try:
            standin.room("!dm:example.org", {"@alice:example.org": "Alice"})
            standin.direct = {"@alice:example.org": ["!dm:example.org"]}
            standin.room("!team:example.org", {"@alice:example.org": "Alice", "@bob:example.org": "Bob"}, name="Team")
            for room, members in extra.items():
                standin.room(room, members)
            sync = standin._full()
        finally:
            standin.close()
        adapter.rooms.absorb(sync)
        adapter.reader.me = adapter.options.user_id
        self._matrix_ready = True

    def slack_reader(self) -> Any:
        from hermes.core.secret import Secret
        from hermes.gateway.platforms.slack.api import Api
        from hermes.gateway.platforms.slack.inbound import Reader, Workspace

        if self._slack is None:
            adapter = self.adapters["slack"]
            token = Secret(self.environ["SLACK_BOT_TOKEN"])
            # What `auth.test` answered `main` (the stand-in's workspace); no API call reaches anything.
            space = Workspace(slack_standin.TEAM, token, slack_standin.BOT_USER, slack_standin.BOT_ID)
            self._slack = Reader(Api("http://127.0.0.1:9"), adapter.options, {space.team: space}, adapter.memory)
        return self._slack

    def translate(self, platform: str, event: dict[str, Any]) -> Any:
        """The `Inbound` the rewrite's adapter makes of *event*, or None when it drops it."""
        adapter = self.adapters[platform]
        if platform == "telegram":
            from telegram import Update, User

            adapter.me = User(TELEGRAM_BOT["id"], TELEGRAM_BOT["first_name"], True, username=TELEGRAM_BOT["username"])
            return asyncio.run(adapter._inbound(Update.de_json(event, adapter.bot)))
        if platform == "signal":
            from hermes.gateway.platforms.signal.inbound import translate

            return translate({"envelope": event, "account": adapter.policy.account}, adapter.policy, adapter.memory)
        if platform == "simplex":
            from hermes.gateway.platforms.simplex import translate

            return translate(event, adapter.policy)
        if platform == "matrix":
            if not self._matrix_ready:
                self.matrix_rooms()
            seen = adapter.reader.admit(event["room_id"], event)
            read = adapter.reader.read(seen) if seen is not None else None
            return read[0] if read else None
        if platform == "slack":
            body = {"team_id": slack_standin.TEAM, "api_app_id": "A1", "type": "event_callback", "event": event,
                    "authorizations": [{"team_id": slack_standin.TEAM, "user_id": slack_standin.BOT_USER,
                                        "is_bot": True}]}
            return asyncio.run(self.slack_reader().message(event, body))
        if platform == "teams":
            from hermes.gateway.platforms.teams.inbound import message

            return message(event, adapter.reading, adapter.tenant)
        raise AssertionError(platform)

    def why_dropped(self, platform: str, event: dict[str, Any], route: Any) -> str:
        """A diagnosis for the failure message, never a pass: what the adapter read for the gate
        `main` ran open, and where the event would have gone with main's reading of it."""
        if platform != "slack":
            return ""
        import dataclasses

        options = self.adapters["slack"].options
        reader = self.slack_reader()
        environ = self.environ.get("SLACK_REQUIRE_MENTION")
        note = (f" (it reads require_mention={options.require_mention} although the home sets"
                f" SLACK_REQUIRE_MENTION={environ!r}: the config default `slack.require_mention: true` in the"
                " effective tree reaches `extra`, which Options.parse prefers over the variable; main's yaml"
                " bridge lets an explicit variable win)")
        saved = reader.options
        reader.options = dataclasses.replace(options, require_mention=False)
        try:
            body = {"team_id": slack_standin.TEAM, "event": event}
            inbound = asyncio.run(reader.message(event, body))
        finally:
            reader.options = saved
        if inbound is not None:
            found = route(inbound)
            note += (f"; with require_mention=False it would route to {found.key} {found.session}"
                     f" created={found.created}")
        return note


def platform_of(chat: Mapping[str, Any]) -> str:
    return chat["routes"][0]["entry_json"]["origin"]["platform"]


def event_of(chat: Mapping[str, Any]) -> dict[str, Any]:
    """The platform event as the platform sent it. `main_home.py` keeps the whole event for
    Telegram, Signal, SimpleX and Teams; for Matrix and Slack it keeps what it scripted, and the id
    the stand-in assigned is the stored origin's `message_id` when this event made the route. A
    thread reply joined a route an earlier event made: its own id is not recorded, and only its
    thread (`m.relates_to` / `thread_ts`, recorded) reaches the key."""
    event = dict(chat["event"])
    origin = chat["routes"][0]["entry_json"]["origin"]
    platform = origin["platform"]
    if platform == "matrix":
        content = event["content"]
        own = "$reply-not-recorded:local" if "m.relates_to" in content else origin["message_id"]
        return {"type": "m.room.message", "event_id": own, "room_id": event["room_id"], "sender": event["sender"],
                "origin_server_ts": int(time.time() * 1000), "content": content}
    if platform == "slack":
        ts = f"{event['thread_ts']}9" if event.get("thread_ts") else origin["message_id"]
        built = {"type": "message", "user": event["user"], "text": event["text"], "ts": ts,
                 "channel": event["channel"], "event_ts": ts, "team": event["team"], "client_msg_id": f"c{ts}",
                 "channel_type": event["channel_type"]}
        if event.get("thread_ts"):
            built["thread_ts"] = event["thread_ts"]
        return built
    return event


def profile_of(tree: Mapping[str, Any], platform: str, chat_id: str) -> str:
    """The profile `main` served the chat with: its `gateway.profile_routes` (chat-id rules only,
    the kind `main_home.py` writes), else the default."""
    gateway = tree.get("gateway") if isinstance(tree.get("gateway"), Mapping) else {}
    for rule in gateway.get("profile_routes") or ():
        if rule.get("platform") == platform and str(rule.get("chat_id")) == chat_id:
            return str(rule["profile"])
    return "default"


def router(world: World, adapters: Adapters, route_db: Path, scope: str, profile: str) -> Any:
    from hermes.gateway.inbound.routing import Router
    from hermes.gateway.keys import KeyPolicy
    from hermes.store.routes import Routes

    own = world.home if profile == "default" else world.home / "profiles" / profile
    policy = Adapters(own).settings if profile != "default" else adapters.settings
    return Router(Routes(world.db(route_db), sessions=world.db(own / "state.db")), scope, profile,
                  KeyPolicy(policy.group_sessions_per_user, policy.thread_sessions_per_user))


# --- 1. every stored chat ----------------------------------------------------------------------------


def _router_for(world: World, adapters: Adapters, stored: Mapping[str, Any], inbound: Any) -> Any:
    profile = profile_of(adapters.user, inbound.chat.platform, inbound.chat.chat_id)
    return router(world, adapters, world.here(stored["db"]), stored["scope"], profile)


def _route(world: World, adapters: Adapters, stored: Mapping[str, Any], inbound: Any) -> Any:
    return _router_for(world, adapters, stored, inbound).route(inbound.chat, inbound.sender, inbound.message_id)


def _admitted(world: World, adapters: Adapters, stored: Mapping[str, Any], inbound: Any) -> bool:
    """The runtime's gate on an inbound (`_runtime.Runtime.inbound`): addressed, a DM, or a reply in a
    thread that already has a conversation on a platform whose spec says thread replies follow."""
    from hermes.gateway import platforms

    if inbound.addressed or inbound.chat.is_dm:
        return True
    spec = next(s for s in platforms.SPECS if s.name == inbound.chat.platform)
    return bool(getattr(spec, "thread_follows", False) and inbound.chat.thread_id
                and _router_for(world, adapters, stored, inbound).exists(inbound.chat, inbound.sender))


def test_every_stored_chat_finds_its_conversation(world: World) -> None:
    before = routing(world.home)
    adapters = Adapters(world.home)
    results, wrong = [], []
    for chat in world.stored["chats"]:
        assert len(chat["routes"]) == 1, (chat["chat"], chat["routes"])
        stored = chat["routes"][0]
        platform = platform_of(chat)
        inbound = adapters.translate(platform, event_of(chat))
        want = (stored["session_key"], stored["entry_json"]["session_id"], False)
        if inbound is None or not _admitted(world, adapters, stored, inbound):
            why = "drops" if inbound is None else "reads as not addressed to the bot"
            results.append(f"{chat['chat']}: not admitted")
            then = adapters.why_dropped(platform, event_of(chat), lambda i, s=stored: _route(world, adapters, s, i))
            wrong.append(f"{chat['chat']}: the rewrite's {platform} adapter {why} the event main answered{then}")
            continue
        found = _route(world, adapters, stored, inbound)
        got = (found.key, found.session, found.created)
        results.append(f"{chat['chat']}: key={found.key} session={found.session} created={found.created}")
        if got != want:
            wrong.append(f"{chat['chat']}: rewrite {got}, main {want}; chat={inbound.chat} sender={inbound.sender}")
    print("\n".join(results))
    if routing(world.home) != before:
        wrong.append("routing the stored chats rewrote a gateway_routing row")
    assert not wrong, "\n".join(wrong)


# --- 2. a proven collision -------------------------------------------------------------------------


def _stored(world: World, name: str) -> dict[str, Any]:
    return next(c for c in world.stored["chats"] if c["chat"] == name)


def _newcomers(adapters: Adapters) -> list[tuple[str, Any]]:
    """(stored chat, newcomer inbound): each newcomer's `main` key is the stored chat's key."""
    topic = adapters.translate("telegram", {"update_id": 900, "message": {
        "message_id": 900, "date": 1796967400, "text": "hello from topic 111",
        "from": {"id": 333, "is_bot": False, "first_name": "Carol"},
        "chat": {"id": -4001, "type": "supergroup", "title": "Team", "is_forum": True},
        "message_thread_id": 111, "is_topic_message": True}})
    adapters.matrix_rooms({"!dm": {"@carol:example.org": "Carol"}})
    room = adapters.translate("matrix", {
        "type": "m.room.message", "event_id": "$collide:local", "room_id": "!dm", "sender": "@carol:example.org",
        "origin_server_ts": int(time.time() * 1000),
        "content": {"msgtype": "m.text", "body": "hello in a thread",
                    "m.relates_to": {"rel_type": "m.thread", "event_id": "example.org"}}})
    return [("telegram group", topic), ("matrix dm", room)]


def test_a_newcomer_with_a_stored_chats_key_gets_its_own_conversation(world: World) -> None:
    from hermes.gateway.inbound.routing import Route
    from hermes.gateway.keys import session_key

    before = routing(world.home)
    adapters = Adapters(world.home)
    for name, newcomer in _newcomers(adapters):
        chat = _stored(world, name)
        stored = chat["routes"][0]
        base, session = stored["session_key"], stored["entry_json"]["session_id"]
        assert newcomer is not None and (newcomer.addressed or newcomer.chat.is_dm), f"{name}: newcomer dropped"
        routes = world.here(stored["db"])
        fresh = router(world, adapters, routes, stored["scope"], "default")
        assert session_key(newcomer.chat, newcomer.sender, fresh.policy, "default") == base, name
        first = fresh.route(newcomer.chat, newcomer.sender, newcomer.message_id)
        assert (first.key, first.created) == (f"{base}#2", True), (name, first)
        assert first.session != session
        mine = adapters.translate(platform_of(chat), event_of(chat))
        again = router(world, adapters, routes, stored["scope"], "default")
        assert again.route(mine.chat, mine.sender, mine.message_id) == Route(base, session, False), name
        back = again.route(newcomer.chat, newcomer.sender, newcomer.message_id)
        assert (back.key, back.session, back.created) == (f"{base}#2", first.session, False), (name, back)
        print(f"{name}: stored {base} -> {session}; newcomer {first.key} -> {first.session} (created)")
    after = routing(world.home)
    for db, table in before.items():
        assert set(table) <= set(after[db]), f"{db}: a stored route changed"
    added = [r for db in after for r in after[db] if r not in before[db]]
    assert sorted(r[1] for r in added) == sorted(f"{_stored(world, n)['routes'][0]['session_key']}#2"
                                                 for n in ("telegram group", "matrix dm"))


# --- 3. booting twice ------------------------------------------------------------------------------


def _strip_platforms(home: Path) -> None:
    """No platform configured: config.yaml without `platforms`, a `.env` without platform variables."""
    from hermes.core.config.store import read_tree

    tree = read_tree(home / "config.yaml")
    tree.pop("platforms", None)
    (home / "config.yaml").write_text(json.dumps(tree, indent=2) + "\n")   # JSON is YAML
    (home / ".env").write_text("GATEWAY_ALLOW_ALL_USERS=true\n")


def _boot(home: Path) -> str:
    """Start the rewrite's gateway, wait for its ready line, stop it with Ctrl+C; its output."""
    log = home / "logs" / "gateway.log"
    seen = log.read_text(errors="replace").count(READY) if log.exists() else 0
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "NOTIFY_SOCKET", "WATCHDOG"))}
    env |= {"HERMES_HOME": str(home), "HERMES_GATEWAY_LOCK_DIR": str(home / "locks"), "NO_COLOR": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "hermes.gateway"], env=env, cwd=home, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        deadline = time.monotonic() + 60
        while not (log.exists() and log.read_text(errors="replace").count(READY) > seen):
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                raise AssertionError(f"the gateway exited {proc.returncode} before it was ready:\n{out[-3000:]}")
            if time.monotonic() > deadline:
                raise AssertionError("the gateway never became ready")
            time.sleep(0.1)
        proc.send_signal(signal.SIGINT)
        out, _ = proc.communicate(timeout=60)
        assert proc.returncode == 0, out[-3000:]
        return out
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(30)


def test_booting_twice_moves_no_route(world: World) -> None:
    _strip_platforms(world.home)
    original = routing(world.home)
    print(f"schema before: {schema(world.home)}")
    _boot(world.home)
    first = (routing(world.home), sessions(world.home), mirrors(world.home))
    print(f"schema after the first boot: {schema(world.home)}")
    _boot(world.home)
    second = (routing(world.home), sessions(world.home), mirrors(world.home))
    assert second[0] == first[0], "the second boot rewrote gateway_routing"
    assert second[1] == first[1], "the second boot rewrote sessions rows"
    assert second[2] == first[2], "the second boot rewrote sessions.json"
    assert first[0] == original, "a boot rewrote a route main wrote"
