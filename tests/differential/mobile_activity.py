"""Scripted Live Activity scenarios, the same steps for `main`'s reporter (main_mobile_activity.py) and this tree's.

Each scenario is a list of steps run against a reporter (`Tracker`) on a clock the script moves: the hooks of a
turn (`begin`, `tool_started`, `tool_finished`, `writing`, `attention`, `end`, `unload`), `tick` (seconds pass),
`flush` (the reporter's thread wakes), and `answer` (how the relay answers the next posts: an HTTP status or `down`).
`run` records every post a reporter makes, with the per-process `source` named stably, so `main`'s transcript and
this tree's compare whole. Standard library only: it runs in `main`'s environment too.
"""

import email.message
import urllib.error
from collections.abc import Callable
from typing import Any

RELAY = ["https://relay.example", "K" * 43]
OTHER = ["https://relay.example", "L" * 43]


def _turn(session: str, turn: str, **extra: Any) -> dict[str, Any]:
    return {"op": "begin", "session": session, "profile": extra.get("profile", "default"),
            "relay": extra.get("relay", RELAY), "turn": turn}


SCENARIOS: dict[str, list[dict[str, Any]]] = {
    "a turn's life": [
        _turn("s1", "t1"), {"op": "flush"}, {"op": "tool_started", "session": "s1", "turn": "t1"}, {"op": "flush"},
        {"op": "tick", "seconds": 16}, {"op": "flush"}, {"op": "tool_finished", "session": "s1", "turn": "t1"},
        {"op": "writing", "session": "s1", "turn": "t1"}, {"op": "tick", "seconds": 5}, {"op": "flush"},
        {"op": "tick", "seconds": 120}, {"op": "flush"}, {"op": "end", "session": "s1", "turn": "t1"},
        {"op": "flush"}, {"op": "flush"}],
    "a wait on the person is essential": [
        _turn("s1", "t1"), {"op": "flush"}, {"op": "attention", "session": "s1", "waiting": True}, {"op": "flush"},
        {"op": "tool_started", "session": "s1", "turn": "t1"}, {"op": "tick", "seconds": 20}, {"op": "flush"},
        {"op": "attention", "session": "s1", "waiting": False}, {"op": "flush"}, {"op": "unload"}],
    "an old relay and a refused report are left alone for an hour": [
        {"op": "answer", "status": 404}, _turn("s1", "t1"), {"op": "flush"}, {"op": "tick", "seconds": 1800},
        {"op": "flush"}, {"op": "answer", "status": 200}, {"op": "tick", "seconds": 1801}, {"op": "flush"},
        {"op": "answer", "status": 401}, _turn("s2", "t2"), {"op": "flush"}, {"op": "tick", "seconds": 60},
        {"op": "flush"}],
    "a rate limit, a server error or no answer is retried, and idle follows an unanswered report": [
        {"op": "answer", "status": 429}, _turn("s1", "t1"), {"op": "flush"}, {"op": "tick", "seconds": 5},
        {"op": "flush"}, {"op": "answer", "status": "down"}, {"op": "tick", "seconds": 11}, {"op": "flush"},
        {"op": "answer", "status": 200}, {"op": "end", "session": "s1", "turn": "t1"}, {"op": "tick", "seconds": 16},
        {"op": "flush"}, {"op": "answer", "status": 503}, _turn("s2", "t2"), {"op": "tick", "seconds": 1},
        {"op": "flush"}, {"op": "unload"}],
    "turns move, restart and drop as main's do": [
        _turn("s1", "t1"), {"op": "flush"}, _turn("s1-compressed", "t1"), {"op": "flush"},
        {"op": "end", "session": "s1", "turn": "t1"}, {"op": "flush"},
        {"op": "end", "session": "s1-compressed", "turn": "t1"}, {"op": "flush"},
        _turn("s2", "t2"), {"op": "tick", "seconds": 30}, _turn("s2", "t3"), {"op": "flush"},
        {"op": "tool_started", "session": "s2", "turn": "t2"}, {"op": "end", "session": "s2", "turn": "t2"},
        {"op": "flush"}, {"op": "tick", "seconds": 901}, {"op": "flush"}, _turn("s2", "t3"), {"op": "flush"},
        _turn("s3", "t4"), {"op": "tool_started", "session": "s3", "turn": "t4"}, {"op": "tick", "seconds": 1000},
        {"op": "flush"}, {"op": "end", "session": "s2", "turn": "t3"}, {"op": "end", "session": "s3", "turn": "t4"},
        {"op": "flush"}],
    "profiles and installs report apart, waiting first": [
        _turn("s1", "t1"), {"op": "tick", "seconds": 1}, _turn("s2", "t2", profile="work"),
        _turn("s3", "t3", relay=OTHER), {"op": "flush"}, {"op": "tick", "seconds": 1},
        {"op": "attention", "session": "s2", "waiting": True}, {"op": "flush"},
        *[_turn(f"many-{n}", f"m{n}") for n in range(40)], {"op": "flush"}, {"op": "unload"}],
    # What the desktop turn of test_plugins_mobile_activity_vs_main does: a file read, a question, the end.
    "a desktop turn's moments": [
        _turn("chat-a", "t1"), {"op": "flush"}, {"op": "tool_started", "session": "chat-a", "turn": "t1"},
        {"op": "tool_finished", "session": "chat-a", "turn": "t1"}, _turn("chat-a", "t1"),
        {"op": "tool_started", "session": "chat-a", "turn": "t1"},
        {"op": "attention", "session": "chat-a", "waiting": True}, {"op": "flush"},
        {"op": "attention", "session": "chat-a", "waiting": False}, {"op": "flush"},
        {"op": "tool_finished", "session": "chat-a", "turn": "t1"}, _turn("chat-a", "t1"),
        {"op": "end", "session": "chat-a", "turn": "t1"}, {"op": "flush"}],
    "nothing is tracked without a relay": [
        {**_turn("s1", "t1"), "relay": ["", ""]}, {"op": "flush"}, {"op": "end", "session": "s1"}, {"op": "flush"}],
}

Factory = Callable[[Callable[[], float], Callable[[], float], Callable[[tuple[str, str], dict], None]], Any]


def run(steps: list[dict[str, Any]], tracker_of: Factory) -> list[dict[str, Any]]:
    """Run *steps* on the reporter `tracker_of(clock, wall, post)` makes (one with no thread of its own)."""
    now = [5000.0]
    answer: list[Any] = [200]
    posts: list[dict[str, Any]] = []

    def post(relay: tuple[str, str], snapshot: dict) -> None:
        posts.append({"relay": list(relay), "at": now[0], "snapshot": snapshot, "answer": answer[0]})
        if answer[0] == "down":
            raise OSError("relay unreachable")
        if answer[0] != 200:
            raise urllib.error.HTTPError(relay[0] + "/activity", answer[0], "refused", email.message.Message(), None)

    tracker = tracker_of(lambda: now[0], lambda: 1_700_000_000.0 + now[0], post)
    for step in steps:
        op = step["op"]
        if op == "begin":
            tracker.begin(step["session"], profile=step["profile"], relay=tuple(step["relay"]), turn_id=step["turn"])
        elif op in ("tool_started", "tool_finished", "writing"):
            getattr(tracker, op)(step["session"], step.get("turn", ""))
        elif op == "attention":
            tracker.attention(step["session"], step["waiting"])
        elif op == "end":
            tracker.end(step["session"], step.get("turn", ""))
        elif op == "unload":
            tracker.unload()
        elif op == "tick":
            now[0] += step["seconds"]
        elif op == "flush":
            posts.append({"due": tracker.flush()})
        elif op == "answer":
            answer[0] = step["status"]
    sources: dict[str, str] = {}
    for entry in posts:
        if "snapshot" in entry:
            entry["snapshot"]["source"] = sources.setdefault(entry["snapshot"]["source"], f"<source-{len(sources)}>")
    return posts
