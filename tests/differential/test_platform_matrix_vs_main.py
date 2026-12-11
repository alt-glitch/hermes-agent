"""Matrix against `main`: what a reply looks like, and which conversation a message lands in.

1. Content: every reply in the corpus (the Telegram and Slack corpora of model replies, Matrix's
   own cases) and 600 seeded Markdown soups go through `main`'s
   `MatrixAdapter._build_text_message_content` (Python-Markdown 3.11.2 and its sanitizer, in
   `main`'s interpreter) and the rewrite's `_html.content`. `body` and `m.mentions` must be equal;
   `formatted_body` must show the same thing:
   equal after both are parsed into tags and text, with whitespace a client collapses collapsed
   (outside `<pre>`) and entities decoded. Byte equality is not the judge: Python-Markdown's line
   breaks between block tags and its entity spellings render the same. The corpus must match
   fully, except `INTENDED` (GD-02: `main` shows a placeholder key as text); the soups may differ
   where `main` shows such a key, and otherwise only in `SOUP_DIFFERENCES`, cases where
   Python-Markdown's emphasis cache or a raw tag spanning a link resolves differently (counted, so a
   new difference fails the test).
2. Events: each event below goes through `main`'s own `_on_room_message` (its client replaced by
   fixed room state) and the rewrite's `Reader`. Both must drop the same events, and for each
   admitted one `main`'s `build_session_key` of the `SessionSource` it built must equal the
   rewrite's `session_key` byte for byte (every Matrix id holds `:`; the gateway keeps `main`'s raw
   label and tells collisions apart by the stored origin, GD-03), under both `group_sessions_per_user`
   values; and the text the model reads,
   the chat type, the thread and the replied-to event must match.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""
from __future__ import annotations

import html
import random
import re
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.matrix.message_html import content
from hermes.gateway.platforms.matrix.inbound import Reader
from hermes.gateway.platforms.matrix.options import Options
from hermes.gateway.platforms.matrix.rooms import Rooms, Threads

MATRIX_CASES = [
    "Ping @alice:example.org and `@bob:example.org` or [@carol:x.org](https://x.org)", "@room heads up",
    "Euler: $e^{i\\pi} + 1 = 0$ and $$\\int_0^1 x\\,dx$$; it costs $5 or $10", "![chart](https://i.example/c.png)",
    "| Name | Qty |\n|:---|---:|\n| apple | 3 |\n| pear | 12 |", "Term\n====\n\nSub\n---\n\ntext",
    "1. one\n2. two\n\n   para in item\n\n- a\n    - nested\n- b", "A claim[^1].\n\n[^1]: Source.",
    "See [the docs][docs].\n\n[docs]: https://example.com/docs", "<script>alert(1)</script>**safe**",
    "<a href=\"javascript:alert(1)\">x</a> and <a href=\"https://ok.example\">ok</a>", "line  \nbreak",
    "    indented code\n    more\n\nafter", "> quote\n>\n> > nested\n\nafter", "&copy; &amp; & < > \" '",
    "~~~js\nlet a = 1;\n~~~", "```{.python}\nx = 1\n```", "Snake_case_name and __dunder__ and *a*b*c*",
    "`x ```y``` z`", "cost $5 and $$a$$ then $", "`$x$``",
]
INTENDED = {"`x ```y``` z`", "cost $5 and $$a$$ then $", "`$x$``"}   # GD-02: `main` shows its own key text
SOUP_DIFFERENCES = 2
_LEAK = re.compile(r"MENTION_PROTECTED|TEX(?:DISPLAY|INLINE)\d+HERMESTEXEND")
TOKENS = ["word", " ", "\n", "**", "*", "_", "__", "~~", "`", "```", "```py\n", "\n```\n", "> ", "# ", "<", ">", "&",
          "&amp;", "[a](http://b)", "|", "---", "😀", "\\", "1. ", "- ", "x2", "\t", "@alice:example.org", "$x^2$",
          "$$a+b$$", "| a | b |\n|---|---|\n| 1 | 2 |\n", "    code\n", "\n\n", "* ", "+ ", "    - ", "<b>", "</b>",
          "<div>", "&copy;", "[x]", "(y)", "![i](u)", "#", "=", "\n---\n", "<https://e.com>", "\\*", "\\_"]

_CONTENT = r"""
import json, sys
from plugins.platforms.matrix.adapter import MatrixAdapter
adapter = object.__new__(MatrixAdapter)
adapter._allow_room_mentions = False
print(json.dumps([adapter._build_text_message_content(adapter.format_message(t)) for t in json.load(sys.stdin)]))
"""


def _corpus() -> list[str]:
    from test_gateway_telegram_render_vs_main import CORPUS as TELEGRAM
    from test_platform_slack_vs_main import CORPUS as SLACK

    return [*TELEGRAM.values(), *SLACK, *MATRIX_CASES]


def _soups(count: int) -> list[str]:
    rng = random.Random(7)
    return ["".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 40))) for _ in range(count)]


class _Shown(HTMLParser):
    """HTML as a client shows it: tags and text, entities decoded, collapsible whitespace collapsed."""

    BLOCK = frozenset({"p", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "table",
                       "thead", "tbody", "tr", "td", "th", "hr", "br", "div"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[tuple[str, ...]] = []
        self.pre = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.items.append(("<", tag, *sorted(f"{k}={v}" for k, v in attrs)))
        self.pre += tag == "pre"

    def handle_endtag(self, tag: str) -> None:
        self.items.append(("</", tag))
        self.pre -= tag == "pre"

    def handle_data(self, data: str) -> None:
        data = data if self.pre else re.sub(r"\s+", " ", data)
        if self.items and self.items[-1][0] == "t":
            self.items[-1] = ("t", self.items[-1][1] + data)
        else:
            self.items.append(("t", data))

    @classmethod
    def of(cls, markup: str) -> list[tuple[str, ...]]:
        shown = cls()
        shown.feed(markup)
        shown.close()
        out: list[tuple[str, ...]] = []
        for i, item in enumerate(shown.items):
            if item[0] != "t":
                out.append(item)
                continue
            text = item[1]
            before = shown.items[i - 1] if i else None
            after = shown.items[i + 1] if i + 1 < len(shown.items) else None
            if before is None or before[1] in cls.BLOCK:
                text = text.lstrip()
            if after is None or after[1] in cls.BLOCK:
                text = text.rstrip()
            if text:
                out.append(("t", text))
        return out


def _same(main: dict[str, Any], ours: dict[str, Any]) -> bool:
    if main["body"] != ours["body"] or main.get("m.mentions") != ours.get("m.mentions"):
        return False
    shown = [_Shown.of(c.get("formatted_body", html.escape(c["body"]))) for c in (main, ours)]
    return shown[0] == shown[1]


@requires_baseline
def test_replies_show_as_main_shows_them() -> None:
    corpus = _corpus()
    expected = run_baseline(_CONTENT, corpus)
    differ = [(text, want.get("formatted_body"), content(text).get("formatted_body"))
              for text, want in zip(corpus, expected, strict=True) if not _same(want, content(text))]
    assert {d[0] for d in differ} == INTENDED, differ[:3]
    soups = _soups(600)
    expected = run_baseline(_CONTENT, soups)
    differ = [(text, want.get("formatted_body"), content(text).get("formatted_body"))
              for text, want in zip(soups, expected, strict=True) if not _same(want, content(text))]
    leaked = [d for d in differ if _LEAK.search(d[1] or "")]   # GD-02 on `main`: intended
    assert len(differ) - len(leaked) <= SOUP_DIFFERENCES, differ


# --- events ------------------------------------------------------------------------------------------

BOT, ALICE, BOB, CAROL = "@hermes:example.org", "@alice:example.org", "@bob:example.org", "@carol:example.org"
DM, TEAM, OPEN = "!dm:example.org", "!team:example.org", "!open:example.org"
ROOMS: dict[str, dict[str, Any]] = {DM: {"members": {BOT: "Hermes", ALICE: "Alice"}, "name": None},
         TEAM: {"members": {BOT: "Hermes", ALICE: "Alice", BOB: "Bob"}, "name": "Team"},
         OPEN: {"members": {BOT: "Hermes", ALICE: "Alice", BOB: "Bob", CAROL: None}, "name": None}}
COMMANDS = ["new", "stop", "queue", "steer", "approve", "deny"]

_EVENTS = r"""
import asyncio, json, os, sys, time
for name in [k for k in os.environ if k.startswith("MATRIX_")]:
    del os.environ[name]
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.matrix.adapter import MatrixAdapter

payload = json.load(sys.stdin)
rooms = payload["rooms"]

class Member:
    def __init__(self, name): self.displayname = name

class Store:
    async def get_members(self, room): return list(rooms[room]["members"])
    async def get_member(self, room, user):
        name = rooms[room]["members"].get(user)
        return Member(name) if name else None

class Client:
    state_store = Store()
    async def get_state_event(self, room, kind):
        if kind == "m.room.name" and rooms[room]["name"]:
            return {"name": rooms[room]["name"]}
        raise LookupError(kind)
    async def get_account_data(self, kind): return {}

class Event:
    def __init__(self, room, d):
        self.room_id, self.sender, self.event_id = room, d["sender"], d["event_id"]
        self.timestamp, self.content = int(time.time() * 1000), d["content"]

out = []
for case in payload["cases"]:
    for name, value in case["env"].items():
        os.environ[name] = value
    adapter = MatrixAdapter(PlatformConfig(enabled=True, token="t", extra=case["extra"]))
    adapter._user_id, adapter._client, adapter._startup_ts = payload["bot"], Client(), time.time() - 60
    adapter._text_batch_delay_seconds = 0
    adapter._background_read_receipt = lambda *args: None
    got = []
    async def handle(event): got.append(event)
    adapter.handle_message = handle
    async def run():
        for event in case["events"]:
            await adapter._on_room_message(Event(case["room"], event))
    asyncio.run(run())
    for name in case["env"]:
        del os.environ[name]
    out.append([{"keys": [build_session_key(e.source, g, False, None) for g in (True, False)], "text": e.text,
                 "type": e.source.chat_type, "thread": e.source.thread_id, "reply": e.reply_to_message_id}
                for e in got])
print(json.dumps(out))
"""


def _event(sender: str, body: str, ident: str, **more: Any) -> dict[str, Any]:
    msgtype = more.pop("msgtype", "m.text")
    return {"sender": sender, "event_id": ident, "content": {"msgtype": msgtype, "body": body, **more}}


def _thread(root: str) -> dict[str, Any]:
    return {"m.relates_to": {"rel_type": "m.thread", "event_id": root}}


MENTION = {"m.mentions": {"user_ids": [BOT]}}
EVENT_CASES: list[tuple[str, str, dict[str, Any], dict[str, str], list[dict[str, Any]]]] = [
    ("dm", DM, {}, {}, [_event(ALICE, "hello there", "$a:example.org")]),
    ("dm mention thread", DM, {"dm_mention_threads": True}, {}, [_event(ALICE, f"{BOT} hi", "$b:example.org")]),
    ("dm auto thread", DM, {}, {"MATRIX_DM_AUTO_THREAD": "true"}, [_event(ALICE, "hi", "$c:example.org")]),
    ("room unmentioned", TEAM, {}, {}, [_event(ALICE, "chatter", "$d:example.org")]),
    ("room m.mentions", TEAM, {}, {}, [_event(ALICE, "Hermes: plan it", "$e:example.org", **MENTION)]),
    ("room id in body", TEAM, {}, {}, [_event(ALICE, f"{BOT} plan it, please", "$f:example.org")]),
    ("room localpart word", TEAM, {}, {}, [_event(BOB, "hey hermes what now?", "$g:example.org")]),
    ("room @localpart", TEAM, {}, {}, [_event(BOB, "@hermes what now?", "$h:example.org")]),
    ("room pill", TEAM, {}, {}, [_event(ALICE, "Hermes: go", "$i:example.org", format="org.matrix.custom.html",
                                        formatted_body=f'<a href="https://matrix.to/#/{BOT}">Hermes</a>: go')]),
    ("thread unparticipated", TEAM, {}, {}, [_event(ALICE, "in thread", "$j:example.org", **_thread("$root:x"))]),
    ("thread participated", TEAM, {}, {}, [_event(ALICE, f"{BOT} start", "$k:example.org"),
                                           _event(BOB, "follow-up", "$l:example.org", **_thread("$k:example.org"))]),
    ("thread require mention", TEAM, {"thread_require_mention": True}, {},
     [_event(ALICE, f"{BOT} start", "$m:example.org"), _event(BOB, "more", "$n:example.org",
                                                              **_thread("$m:example.org"))]),
    ("free room", OPEN, {"free_response_rooms": [OPEN]}, {}, [_event(CAROL, "no mention", "$o:example.org")]),
    ("require mention off", OPEN, {"require_mention": False}, {}, [_event(BOB, "anyone", "$p:example.org")]),
    ("scope room", TEAM, {"session_scope": "room"}, {}, [_event(ALICE, f"{BOT} q", "$q:example.org")]),
    ("auto thread off", TEAM, {"auto_thread": False}, {}, [_event(ALICE, f"{BOT} q", "$r:example.org")]),
    ("scope thread", TEAM, {"session_scope": "thread", "auto_thread": False}, {},
     [_event(ALICE, f"{BOT} q", "$s:example.org")]),
    ("allowed rooms", TEAM, {"allowed_rooms": [OPEN]}, {}, [_event(ALICE, f"{BOT} q", "$t:example.org")]),
    ("allowed rooms dm", DM, {"allowed_rooms": [OPEN]}, {}, [_event(ALICE, "q", "$u:example.org")]),
    ("reply fallback", TEAM, {}, {}, [_event(ALICE, f"> <{BOT}> earlier answer\n> two\n\n{BOT} why?", "$v:example.org",
                                             **{"m.relates_to": {"m.in_reply_to": {"event_id": "$old:x"}}})]),
    ("notice", DM, {}, {}, [_event(ALICE, "bot says", "$w:example.org", msgtype="m.notice")]),
    ("notice processed", DM, {}, {"MATRIX_PROCESS_NOTICES": "true"}, [_event(ALICE, "bot says", "$x:example.org",
                                                                             msgtype="m.notice")]),
    ("edit", DM, {}, {}, [_event(ALICE, "* fixed", "$y:example.org",
                                 **{"m.relates_to": {"rel_type": "m.replace", "event_id": "$a:example.org"}})]),
    ("bridge", DM, {}, {}, [_event("@_telegram_1:example.org", "relay", "$z:example.org")]),
    ("own", DM, {}, {}, [_event(BOT, "echo", "$aa:example.org")]),
    ("ignored", DM, {"ignore_user_patterns": ["^@alice"]}, {}, [_event(ALICE, "hi", "$ab:example.org")]),
    ("bang command", TEAM, {}, {}, [_event(ALICE, "!new", "$ac:example.org")]),
    ("bang chatter", DM, {}, {}, [_event(ALICE, "!important note", "$ad:example.org")]),
    ("image filename", DM, {}, {}, [_event(ALICE, "photo.jpg", "$ae:example.org", msgtype="m.image",
                                            url="mxc://example.org/p", info={"mimetype": "image/jpeg"})]),
    ("image caption", DM, {}, {}, [_event(ALICE, "look at this", "$af:example.org", msgtype="m.image",
                                           url="mxc://example.org/p", info={"mimetype": "image/jpeg"})]),
    ("media not mxc", DM, {}, {}, [_event(ALICE, "x.png", "$ag:example.org", msgtype="m.image",
                                           url="https://evil.example/x.png")]),
    ("emote", DM, {}, {}, [_event(ALICE, "waves", "$ah:example.org", msgtype="m.emote")]),
]


def _ours(room: str, extra: dict[str, Any], env: dict[str, str], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    options = Options.parse(PlatformSettings(name="matrix", extra=extra, secrets=env))
    known = Rooms()
    for room_id, info in ROOMS.items():
        state: list[dict[str, Any]] = [{"type": "m.room.member", "state_key": user, "sender": user,
                  "content": {"membership": "join", **({"displayname": name} if name else {})}}
                 for user, name in info["members"].items()]
        if info["name"]:
            state.append({"type": "m.room.name", "state_key": "", "sender": BOT, "content": {"name": info["name"]}})
        known.absorb({"rooms": {"join": {room_id: {"state": {"events": state}}}}})
    threads = Threads(Path(tempfile.mkdtemp(prefix="matrix-diff-")) / "matrix_threads.json")
    reader = Reader(options, known, threads, me=BOT, commands=frozenset(COMMANDS))
    found = []
    for event in events:
        seen = reader.admit(room, {**event, "type": "m.room.message", "origin_server_ts": 1})
        read = reader.read(seen) if seen is not None else None
        if read is None:
            continue
        inbound = read[0]
        if inbound.chat.thread_id:
            threads._ids[inbound.chat.thread_id] = None
        keys = [session_key(inbound.chat, inbound.sender, KeyPolicy(group_per_user=g), "default")
                for g in (True, False)]
        found.append({"keys": list(keys), "text": inbound.text,
                      "type": inbound.chat.chat_type.value, "thread": inbound.chat.thread_id,
                      "reply": inbound.reply_to})
    return found


@requires_baseline
def test_events_land_where_main_puts_them() -> None:
    cases = [{"room": room, "extra": extra, "env": env, "events": events}
             for _, room, extra, env, events in EVENT_CASES]
    expected = run_baseline(_EVENTS, {"bot": BOT, "rooms": ROOMS, "cases": cases})
    differ = [(name, want, _ours(room, extra, env, events))
              for (name, room, extra, env, events), want in zip(EVENT_CASES, expected, strict=True)
              if want != _ours(room, extra, env, events)]
    assert not differ, differ
    admitted = sum(1 for found in expected if found)
    assert 15 <= admitted < len(EVENT_CASES)   # both sides admit and drop: the cases exercise each
