"""`gateway.profile_routes`: for generated route tables and messages, the route the rewrite picks
(`hermes.gateway.profile_routes.parse` + `match`) is the one `main`'s `parse_profile_routes` +
`match_profile_route` picks: specificity order, AND of discriminators, a chat route covering its
threads (`parent_id`), `bot_profile` gating (#104933), `user_id` routes, ids YAML read as ints.

Runs `main` once over a batch (skipped unless `HERMES_BASELINE` is set). WhatsApp LID aliases are
left out: they need the bridge's mapping files.
"""
from __future__ import annotations

import random

from baseline import requires_baseline, run_baseline

from hermes.gateway import ChatRef, ChatType, Sender
from hermes.gateway.profile_routes import match, parse

_CODE = r"""
import json, sys
from gateway.profile_routing import match_profile_route, parse_profile_routes
out = []
for case in json.load(sys.stdin):
    routes = parse_profile_routes(case["routes"])
    m = case["message"]
    found = match_profile_route(routes, m["platform"], guild_id=m["guild"], chat_id=m["chat"], thread_id=m["thread"],
                                parent_chat_id=m["parent"], adapter_profile=m["bot"], user_id=m["user"])
    out.append(None if found is None else found.name)
print(json.dumps(out))
"""


def _cases(count: int) -> list[dict[str, object]]:
    rng = random.Random(11)
    chats, threads, guilds, users = ["c1", "c2", "-100"], ["t1", "t2"], ["g1", "g2"], ["u1", "u2"]

    def maybe(pool: list[object]) -> object:
        return rng.choice([None, None, *pool])

    cases = []
    for _ in range(count):
        routes = []
        for index in range(rng.randint(0, 5)):
            route: dict[str, object] = {"name": f"r{index}", "platform": rng.choice(["telegram", "discord"]),
                                        "profile": rng.choice(["work", "home", "Work"])}
            for key, pool in (("chat_id", [*chats, -100, 7]), ("thread_id", threads), ("guild_id", guilds),
                              ("user_id", users), ("bot_profile", ["work", "default", ""]),
                              ("enabled", [False, True])):
                value = maybe(pool)
                if value is not None:
                    route[key] = value
            routes.append(route)
        message = {"platform": rng.choice(["telegram", "discord"]), "chat": rng.choice(chats),
                   "thread": maybe(threads), "guild": maybe(guilds), "parent": maybe(chats), "user": maybe(users),
                   "bot": rng.choice([None, "work"])}
        cases.append({"routes": routes, "message": message})
    return cases


@requires_baseline
def test_the_route_picked_is_mains() -> None:
    cases = _cases(500)
    expected = run_baseline(_CODE, cases)
    for case, want in zip(cases, expected, strict=True):
        message = case["message"]
        assert isinstance(message, dict)
        chat = ChatRef(message["platform"], message["chat"], ChatType.GROUP, thread_id=message["thread"],
                       scope_id=message["guild"], parent_id=message["parent"])
        found = match(parse(case["routes"]), chat, Sender(message["user"]), message["bot"] or "default")
        assert (found.name if found is not None else None) == want, case
