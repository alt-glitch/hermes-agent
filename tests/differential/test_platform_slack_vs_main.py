"""Slack against `main`: what a reply looks like, and which conversation a message lands in.

1. Rendering: every reply in the corpus (and 600 seeded Markdown soups) through `main`'s
   `SlackAdapter.format_message` and the rewrite's `_format.to_mrkdwn` must give the same mrkdwn,
   byte for byte. The one intended difference: a reply holding `main`'s own placeholder text
   (`\\x00SL0\\x00`) gets another span pasted into it on `main` (GD-02).
2. Events: each Slack event below goes through `main`'s own handler (`_handle_slack_message`, its
   network lookups replaced by fixed answers) and through the rewrite's `Reader.message`. Both must
   drop the same events, and for every admitted one `main`'s `build_session_key` of the
   `SessionSource` it built must equal `session_key` of the rewrite's `ChatRef`/`Sender`, byte for
   byte, under both session policies; the text the model reads must match where `main` adds no
   block or link-preview text (the rewrite does not, see the report). Slash commands likewise through
   `main`'s `_handle_slash_command`.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import asyncio
import random
import sys
from pathlib import Path
from typing import Any

from baseline import requires_baseline, run_baseline

from hermes.core.secret import Secret
from hermes.gateway import KeyPolicy, session_key
from hermes.gateway.config import PlatformSettings
from hermes.gateway.platforms.slack.api import Api
from hermes.gateway.platforms.slack.inbound import Memory, Reader, Workspace
from hermes.gateway.platforms.slack.markup import to_mrkdwn
from hermes.gateway.platforms.slack.options import Options

CORPUS = [
    "Sure! I've set a reminder for 5 p.m. tomorrow.",
    "**Berlin, today**\n\n- 🌤️ Partly cloudy\n- 💨 Wind 12 km/h\n\nGood day for a walk!",
    "To undo:\n\n```bash\ngit reset --soft HEAD~1\n```\n\nThen check with `git status`.",
    "## Pancakes\n\n**Ingredients**\n- 200 g flour\n1. Whisk.\n2. Fry ~2 min.",
    "```python\ndef add(a, b):\n    return a + b  # *not* bold\n```",
    "```\nplain <tags> & *stars* _under_\n```", "Run this: ```bash\nls -la\n```", "Streaming:\n```python\nx = 1\n",
    "Use `*args`, `[x](y)`, `<div>` freely.", "**bold**, *italic*, ***both***, ~~struck~~.",
    "_under_ and __double__ and ___triple___", "Call my_function_name() in __init__.py",
    "**bold *nested* bold** and *italic **inside** italic*", "a * b * c and 2*3*4", "**done.** and **why?**",
    "See [the docs](https://example.com/a_(b)) and [x](<https://e.com/y z>) and ![img](https://i.png)",
    "Ping <@U123> in <#C456|general> about <https://x.com|this> and <mailto:a@b.c>",
    "Careful: <!here> <!channel> <!everyone> <!here|@here> and `<!here>`", "5 < 6 && 7 > 3; &amp; &lt;b&gt;",
    "> quoted line\n>> nested\n> **bold quote**", "# Title\n## Section **bold** here\n###### Deep\n#hashtag",
    "| Name | Qty |\n|---|---:|\n| apple | 3 |\n| 日本語 | 12 |\n\nafter", "| a | b |\n|--|--|\n| 1 |",
    "```\n| a | b |\n|---|---|\n```", "x | y\n--- | ---\n1 | 2", "~~gone~~ ~not~ ~~a~~b~~", "**a**b**c**",
    "Windows path `C:\\Users\\me` and \\*escaped\\*", "line one\r\nline two **b**\r\n", "*", "**", "***", "`", "",
    "emoji 😀 **bold 😀** _it_ ~~st😀~~", "1. one\n   - two\n     * three", "- [ ] todo\n- [x] done",
    "---\n***\n___", "**unclosed bold and *unclosed italic", "trailing ``` fence ```", "`a` \x00SL0\x00",
]
INTENDED = {"`a` \x00SL0\x00"}   # GD-02: main pastes the code span over its own placeholder text
TOKENS = ["word", " ", "\n", "**", "*", "_", "__", "~~", "`", "```", "```py\n", "\n```\n", "> ", "# ", "<", ">", "&",
          "&amp;", "<@U1>", "<!here>", "[a](http://b)", "|", "---", "😀", "\\", "1. ", "- ", "x2", "\t"]

_FORMAT = r"""
import json, sys
from gateway.config import PlatformConfig
from plugins.platforms.slack.adapter import SlackAdapter
adapter = SlackAdapter(PlatformConfig(enabled=True, token="x", extra={}))
print(json.dumps([adapter.format_message(text) for text in json.load(sys.stdin)]))
"""


def _soups(count: int) -> list[str]:
    rng = random.Random(11)
    return ["".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 40))) for _ in range(count)]


@requires_baseline
def test_replies_render_as_main_renders_them() -> None:
    texts = CORPUS + _soups(600)
    expected = run_baseline(_FORMAT, texts)
    differ = [(text, want, to_mrkdwn(text)) for text, want in zip(texts, expected, strict=True)
              if to_mrkdwn(text) != want and text not in INTENDED]
    assert not differ, differ[:5]
    assert all(to_mrkdwn(text) != want for text, want in zip(texts, expected, strict=True) if text in INTENDED)


# --- events ------------------------------------------------------------------------------------------

_EVENTS = r"""
import asyncio, json, os, sys
for name in [k for k in os.environ if k.startswith("SLACK_")]:
    del os.environ[name]
from gateway.config import PlatformConfig
from gateway.session import build_session_key
from plugins.platforms.slack.adapter import SlackAdapter

def adapter(extra):
    a = SlackAdapter(PlatformConfig(enabled=True, token="xoxb-1", extra=extra))
    a._app = object()
    a._bot_user_id, a._bot_display_name = "UBOT", "hermes"
    a._team_bot_user_ids, a._team_clients = {"T1": "UBOT"}, {"T1": object()}
    got = []
    async def handle(event): got.append(event)
    async def name(uid, chat_id="", team_id=""): return uid
    async def chat(cid, team_id=""): return cid
    async def is_bot(uid, chat_id="", team_id=""): return uid == "UPEER"
    async def nothing(*args, **kwargs): return None
    async def no_context(**kwargs): return (None, [], [])
    async def no(*args, **kwargs): return False
    a.handle_message = handle
    a._resolve_user_name, a._resolve_channel_name, a._resolve_user_is_bot = name, chat, is_bot
    a._set_assistant_thread_title, a._hydrate_thread_context = nothing, no_context
    a._should_wake_on_unmentioned_message = no
    a._early_reject_unauthorized = lambda *args, **kwargs: False
    a._event_session_key = lambda event: "lane"
    return a, got

out = []
for case in json.load(sys.stdin):
    a, got = adapter(case["extra"])
    if case["slash"]:
        asyncio.run(a._handle_slash_command(case["event"]))
    else:
        asyncio.run(a._handle_slack_message(case["event"], case["body"]))
    if not got:
        out.append(None)
        continue
    source = got[0].source
    out.append({"keys": [build_session_key(source, g, t, None) for g, t in ((True, False), (False, True))],
                "text": got[0].text})
print(json.dumps(out))
"""

BODY = {"team_id": "T1", "authorizations": [{"team_id": "T1", "user_id": "UBOT"}]}


def _event(text: str, *, channel: str = "C1", kind: str | None = "channel", user: str = "U1", ts: str = "1700.1",
           **more: Any) -> dict[str, Any]:
    event = {"type": "message", "channel": channel, "user": user, "text": text, "ts": ts, "team": "T1",
             "client_msg_id": "c1", **more}
    if kind is not None:
        event["channel_type"] = kind
    return event


CASES: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("dm top level", {}, _event("hello", channel="D1", kind="im")),
    ("dm in a thread", {}, _event("more", channel="D1", kind="im", ts="1700.5", thread_ts="1700.1")),
    ("dm one session", {"dm_top_level_threads_as_sessions": False}, _event("hello", channel="D1", kind="im")),
    ("group dm mention", {}, _event("<@UBOT> hi all", channel="G7", kind="mpim")),
    ("group dm unmentioned", {}, _event("just us", channel="G7", kind="mpim")),
    ("group dm free", {"free_response_channels": ["G7"]}, _event("just us", channel="G7", kind="mpim")),
    ("channel unmentioned", {}, _event("chatter")),
    ("channel mention", {}, _event("<@UBOT> what time is it?")),
    ("channel mention as app_mention", {}, {**_event("<@UBOT> hi", kind=None), "type": "app_mention"}),
    ("channel mention mid text", {}, _event("hey <@UBOT>, and <@U2> too")),
    ("thread reply mention", {}, _event("<@UBOT> and now?", ts="1700.9", thread_ts="1700.1")),
    ("thread reply unmentioned", {}, _event("and now?", ts="1700.9", thread_ts="1700.1")),
    ("flat channel", {"reply_in_thread": False}, _event("<@UBOT> flat")),
    ("flat thread reply", {"reply_in_thread": False}, _event("<@UBOT> x", ts="1700.9", thread_ts="1700.1")),
    ("no mention needed", {"require_mention": False}, _event("chatter")),
    ("free channel", {"free_response_channels": "C1,C2"}, _event("chatter")),
    ("free but forced", {"free_response_channels": ["C1"], "require_mention_channels": ["C1"]}, _event("chatter")),
    ("not an allowed channel", {"allowed_channels": ["C2"]}, _event("<@UBOT> hi")),
    ("allowed channel", {"allowed_channels": ["C1"]}, _event("<@UBOT> hi")),
    ("ignored channel", {"ignored_channels": ["C1"]}, _event("<@UBOT> hi")),
    ("dm in ignored", {"ignored_channels": ["D1"]}, _event("hi", channel="D1", kind="im")),
    ("dms disabled", {"disable_dms": True}, _event("hi", channel="D1", kind="im")),
    ("addressed to another", {"ignore_other_user_mentions": True, "require_mention": False}, _event("<@U2> do it")),
    ("strict thread", {"strict_mention": True, "require_mention": False}, _event("x", ts="1700.9", thread_ts="1.1")),
    ("thread require mention", {"thread_require_mention": True, "require_mention": False},
     _event("x", ts="1700.9", thread_ts="1700.1")),
    ("pattern", {"mention_patterns": ["^hey hermes"]}, _event("Hey Hermes, help")),
    ("own message", {}, _event("<@UBOT> echo", user="UBOT", bot_id="BBOT")),
    ("other bot", {}, _event("<@UBOT> beep", user="UPEER", bot_id="B2")),
    ("other bot allowed", {"allow_bots": "all"}, _event("beep", user="UPEER", bot_id="B2", channel="D3", kind="im")),
    ("other bot mentions", {"allow_bots": "mentions"}, _event("<@UBOT> beep", user="UPEER", bot_id="B2")),
    ("other bot silent", {"allow_bots": "mentions"}, _event("beep", user="UPEER", bot_id="B2")),
    ("unlabeled bot user", {}, {**_event("<@UBOT> hi", user="UPEER"), "client_msg_id": None}),
    ("app post", {}, {**_event("<@UBOT> hi"), "app_id": "A9", "client_msg_id": None}),
    ("app post by human", {"api_human_users": ["U1"]}, {**_event("<@UBOT> hi"), "app_id": "A9", "client_msg_id": None}),
    ("join", {"require_mention": False}, _event("<@U1> has joined", subtype="channel_join")),
    ("file share", {}, _event("<@UBOT> see file", subtype="file_share")),
    ("broadcast reply", {}, _event("<@UBOT> also", subtype="thread_broadcast", ts="1700.9", thread_ts="1700.1")),
    ("edit adds a mention", {}, {"type": "message", "subtype": "message_changed", "channel": "C1",
                                 "channel_type": "channel", "ts": "1700.7", "event_ts": "1700.7",
                                 "message": _event("<@UBOT> edited in", ts="1700.2")}),
    ("bang command", {}, _event("<@UBOT> !stop", channel="C1")),
    ("bang chatter", {}, _event("!nice work", channel="D1", kind="im")),
    ("slash in a thread", {}, _event("/queue later", channel="D1", kind="im", ts="1700.9", thread_ts="1700.1")),
    ("other workspace dm", {}, {**_event("hi", channel="D1", kind="im"), "user_team": "T9"}),
]
SLASHES: list[tuple[str, dict[str, Any]]] = [
    ("slash in channel", {"command": "/stop", "text": "", "channel_id": "C1", "user_id": "U1", "team_id": "T1",
                          "trigger_id": "1.2.3"}),
    ("slash in dm", {"command": "/queue", "text": "later  please", "channel_id": "D1", "user_id": "U1",
                     "team_id": "T1", "trigger_id": "1.2.4"}),
    ("slash with thread", {"command": "/model", "text": "x", "channel_id": "C1", "user_id": "U1", "team_id": "T1",
                           "trigger_id": "1.2.5", "thread_ts": "1700.1"}),
]


def _reader(extra: dict[str, Any]) -> Reader:
    options = Options.parse(PlatformSettings(name="slack", extra=extra))
    space = Workspace("T1", Secret("xoxb-1"), "UBOT", "BBOT", "hermes")
    reader = Reader(Api("http://127.0.0.1:9"), options, {"T1": space}, Memory())
    reader.commands = frozenset({"stop", "queue", "new", "model", "help"})
    return reader


async def _ours(slash: bool, extra: dict[str, Any], event: dict[str, Any]) -> dict[str, Any] | None:
    reader = _reader(extra)
    if event.get("user") == "UPEER":   # what `users.info` says of the peer agent (main's stub says the same)
        reader._users[("T1", "UPEER")] = ("UPEER", True)
    inbound = await (reader.slash(event) if slash else reader.message(event, BODY))
    if inbound is None or not inbound.addressed:   # unaddressed: the gateway drops it, the thread has no conversation
        return None
    return {"keys": [session_key(inbound.chat, inbound.sender, KeyPolicy(g, t), "default")
                     for g, t in ((True, False), (False, True))], "text": inbound.text}


@requires_baseline
def test_events_land_in_mains_conversations() -> None:
    cases: list[dict[str, Any]] = [{"slash": False, "extra": extra, "event": event, "body": BODY}
                                   for _, extra, event in CASES]
    cases += [{"slash": True, "extra": {}, "event": payload, "body": {}} for _, payload in SLASHES]
    names = [name for name, _, _ in CASES] + [name for name, _ in SLASHES]
    expected = run_baseline(_EVENTS, cases)
    for name, case, want in zip(names, cases, expected, strict=True):
        got = asyncio.run(_ours(case["slash"], case["extra"], case["event"]))
        assert (got is None) == (want is None), (name, got, want)
        if want is not None and got is not None:
            assert got["keys"] == want["keys"], name
            assert got["text"] == want["text"], name


# --- reactions ---------------------------------------------------------------------------------------

_REACTIONS = _EVENTS.split("out = []")[0] + r"""
class Client:
    def __init__(self, roots, teams):
        self.roots, self.teams = roots, teams
    async def conversations_replies(self, channel, ts, **kwargs):
        root = self.roots.get(f"{channel}/{ts}")
        return {"ok": True, "messages": [root] if root else []}
    async def users_info(self, user):
        return {"ok": True, "user": {"id": user, "team_id": self.teams.get(user, "T1")}}

out = []
for case in json.load(sys.stdin):
    a, got = adapter(case["extra"])
    client = Client(case["roots"], {"UEXT": "T9"})
    a._team_clients = {"T1": client}
    a._get_client = lambda channel_id: client
    a._channel_team = {}
    heard = []
    async def hook(context): heard.append(context)
    a._reaction_handler = hook
    asyncio.run(a._handle_slack_reaction(case["event"], removed=case["event"]["type"] == "reaction_removed"))
    turn = None
    if got:
        source = got[0].source
        turn = {"keys": [build_session_key(source, g, t, None) for g, t in ((True, False), (False, True))],
                "text": got[0].text}
    out.append({"heard": heard, "turn": turn})
print(json.dumps(out))
"""


def _reaction(name: str, *, on: str = "1700.1", channel: str = "C1", user: str = "U1", author: str | None = "UBOT",
              removed: bool = False, kind: str = "message") -> dict[str, Any]:
    event = {"type": "reaction_removed" if removed else "reaction_added", "user": user, "reaction": name,
             "item": {"type": kind, "channel": channel, "ts": on}, "event_ts": "1800.5"}
    if author is not None:
        event["item_user"] = author
    return event


BOT_ROOT = {"C1/1700.1": {"ts": "1700.1", "user": "UBOT", "thread_ts": "1690.0"},
            "D1/1700.1": {"ts": "1700.1", "user": "UBOT"}}
USER_ROOT = {"C1/1700.1": {"ts": "1700.1", "user": "U1"}}
REACTIONS: list[tuple[str, dict[str, Any], dict[str, dict[str, Any]], dict[str, Any]]] = [
    ("off by default", {}, BOT_ROOT, _reaction("thumbsup")),
    ("on: the bot's message", {"reaction_triggers": True}, BOT_ROOT, _reaction("thumbsup")),
    ("on: taken back", {"reaction_triggers": "true"}, BOT_ROOT, _reaction("tada", removed=True)),
    ("on: a person's message", {"reaction_triggers": "all"}, USER_ROOT, _reaction("thumbsup", author=None)),
    ("on: no such message", {"reaction_triggers": True}, {}, _reaction("thumbsup", author=None)),
    ("list: listed", {"reaction_triggers": ["thumbsup", ":rocket:"]}, USER_ROOT, _reaction("rocket", author="U1")),
    ("list: as text", {"reaction_triggers": "thumbsup, task"}, USER_ROOT, _reaction("task", author="U1")),
    ("list: not listed", {"reaction_triggers": ["thumbsup"]}, USER_ROOT, _reaction("eyes", author="U1")),
    ("off spelled out", {"reaction_triggers": "off"}, BOT_ROOT, _reaction("thumbsup")),
    ("the bot's own", {"reaction_triggers": True}, BOT_ROOT, _reaction("eyes", user="UBOT")),
    ("not a message", {"reaction_triggers": True}, BOT_ROOT, _reaction("eyes", kind="file")),
    ("handed to a channel", {"reaction_triggers": True, "reaction_trigger_target": "C9"}, BOT_ROOT,
     _reaction("thumbsup")),
    ("handed to a thread", {"reaction_triggers": True, "reaction_trigger_target": "C9:1650.2"}, BOT_ROOT,
     _reaction("thumbsup")),
    ("not an allowed channel", {"reaction_triggers": True, "allowed_channels": ["C2"]}, BOT_ROOT,
     _reaction("thumbsup")),
    ("strict mention", {"reaction_triggers": True, "strict_mention": True}, BOT_ROOT, _reaction("thumbsup")),
    ("dm", {"reaction_triggers": True}, BOT_ROOT, _reaction("wave", channel="D1")),
    ("dm from another organization", {"reaction_triggers": True}, BOT_ROOT,
     _reaction("wave", channel="D1", user="UEXT")),
]


async def _ours_reaction(standin: Any, extra: dict[str, Any], roots: dict[str, dict[str, Any]],
                         event: dict[str, Any]) -> dict[str, Any]:
    with standin.lock:
        standin.messages.clear()
        standin.messages.update({tuple(key.split("/")): root for key, root in roots.items()})
    options = Options.parse(PlatformSettings(name="slack", extra=extra))
    reader = Reader(Api(f"{standin.url}/api"), options, {"T1": Workspace("T1", Secret("xoxb-1"), "UBOT", "BBOT",
                                                                                     "hermes")}, Memory())
    context, synthetic = await reader.reaction(event, BODY)
    turn = None
    if synthetic is not None:
        inbound = await reader.message(synthetic, BODY, force=True)
        if inbound is not None and inbound.addressed:
            turn = {"keys": [session_key(inbound.chat, inbound.sender, KeyPolicy(g, t), "default")
                             for g, t in ((True, False), (False, True))], "text": inbound.text}
    return {"heard": [context] if context is not None else [], "turn": turn}


@requires_baseline
def test_reactions_are_heard_and_routed_as_main_does() -> None:
    """`main`'s `_handle_slack_reaction` (its client answering the reacted-to message from the same table the
    rewrite's Web API stand-in answers from): the hooks' context and the turn's conversation and text match."""
    sys.path.insert(0, str(Path(__file__).parents[1] / "integration"))
    from slack_standin import StandIn

    cases = [{"extra": extra, "roots": roots, "event": event} for _, extra, roots, event in REACTIONS]
    expected = run_baseline(_REACTIONS, cases)
    standin = StandIn("xoxb-1", "xapp-1")
    try:
        for (name, extra, roots, event), want in zip(REACTIONS, expected, strict=True):
            got = asyncio.run(_ours_reaction(standin, extra, roots, event))
            assert got == want, name
    finally:
        standin.close()
