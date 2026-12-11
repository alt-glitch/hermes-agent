"""The session_search tool answers what `main`'s answers, shape by shape, over the same `state.db`.

One `state.db` (and a second profile's) is written once with raw SQL on the on-disk schema and copied
into `main`'s home and ours. Every call runs through `main`'s handler (in `main`'s environment) and
through ours with the same asking session; results are compared as JSON, key order included. Nothing
is masked: ids and times come from the shared file. Where the rewrite differs on purpose the step is
listed in `INTENDED` with the reason and what the rewrite promises instead.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.store import open_state
from hermes.tools.knowledge.session_search.search import session_search
from hermes.tools.registry.types import ConversationState, ToolContext

pytestmark = [pytest.mark.platforms("linux"), requires_main]

T0 = 1780000000.0   # 2026-05-28 20:26:40 UTC
SECRET = "ghp_" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA1234"
LONG_ARGS = json.dumps({"command": "echo " + "y" * 2600})
MULTIMODAL = "\x00json:" + json.dumps([{"type": "text", "text": "a picture of a heron"},
                                       {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}])


def _call(name: str, args: str, ident: str = "c1") -> str:
    return json.dumps([{"id": ident, "type": "function", "function": {"name": name, "arguments": args}}])


# (id, source, started offset, title, parent, end_reason, model_config, archived, hidden)
SESSIONS: list[tuple[Any, ...]] = [
    ("s_alpha", "cli", 0, "Deploy pipeline", None, None, None, 0, 0),
    ("s_beta", "telegram", 1000, None, None, None, None, 0, 0),
    ("s_cron", "cron", 2000, None, None, None, None, 0, 0),
    ("s_sub", "subagent", 2500, None, None, None, None, 0, 0),
    ("s_root", "cli", 3000, None, None, "compression", None, 0, 0),
    ("s_child", "cli", 3100, None, "s_root", None, None, 0, 0),
    ("s_long", "cli", 4000, None, None, None, None, 0, 0),
    ("s_pred", "telegram", 5000, None, None, None, None, 0, 0),
    ("s_cur", "telegram", 5100, None, "s_pred", None, None, 0, 0),
    ("s_reset_pred", "cli", 6000, None, None, "session_reset", None, 0, 0),
    ("s_reset_cur", "cli", 6100, None, "s_reset_pred", None, {"_reset_from": "s_reset_pred"}, 0, 0),
    ("s_echo", "cli", 7000, None, None, None, None, 0, 0),
    ("s_quokka", "cli", 7100, None, None, None, None, 0, 0),
    ("s_week1", "cli", 7200, "Weekly sync", None, None, None, 0, 0),
    ("s_week2", "cli", 7300, "Weekly sync #2", None, None, None, 0, 0),
    ("s_ask", "cli", 8000, None, None, None, None, 0, 0),
    ("s_narwhal", "discord", 8100, None, None, None, None, 0, 0),
    ("s_archived", "cli", 9000, "Old archive", None, None, None, 1, 0),
    ("s_hidden", "cli", 9100, None, None, None, None, 0, 1),
    ("s_delegate", "cli", 9200, None, "s_alpha", None, {"_delegate_from": "s_alpha"}, 0, 0),
    ("s_branch", "cli", 9300, "Branch of deploy", "s_alpha", None, {"_branched_from": "s_alpha"}, 0, 0),
    ("s_cjk", "cli", 9400, None, None, None, None, 0, 0),
    ("s_preview", "cli", 9500, None, None, None, None, 0, 0),
]

# (session, role, content, offset, extra columns)
MESSAGES: list[tuple[Any, ...]] = [
    ("s_alpha", "user", "How do I fix the deploy pipeline for kubernetes?", 1, {}),
    ("s_alpha", "assistant", "Run kubectl rollout restart, rm -rf build and check the --force flag.", 2, {}),
    ("s_alpha", "assistant", "", 3, {"tool_calls": _call("terminal", LONG_ARGS)}),
    ("s_alpha", "tool", "removed build; pushed with force " + "z" * 1700, 4, {"tool_call_id": "c1",
                                                                               "tool_name": "terminal"}),
    ("s_alpha", "assistant", f"Done. The .env file now has the token {SECRET} for kubernetes", 5, {}),
    ("s_alpha", "assistant", "\x1b[31mred walrus alert\x1b[0m " + "w" * 9000, 6, {}),
    ("s_alpha", "user", MULTIMODAL, 7, {}),
    ("s_alpha", "assistant", "That heron image shows kubernetes nodes", 8, {}),
    ("s_beta", "user", "remind me about the kubernetes upgrade", 1001, {}),
    ("s_beta", "assistant", "Sure, kubernetes upgrade noted.", 1002, {}),
    ("s_cron", "user", "kubernetes cron digest kubernetes kubernetes", 2001, {}),
    ("s_sub", "user", "kubernetes subagent run", 2501, {}),
    ("s_root", "user", "talk about zebra migration plans", 3001, {}),
    ("s_root", "assistant", "zebra migration is phase one", 3002, {}),
    ("s_child", "user", "[CONTEXT COMPACTION] summary of zebra", 3101, {}),
    ("s_child", "user", "continue the zebra work", 3102, {}),
    ("s_child", "assistant", "zebra continued", 3103, {}),
    ("s_child", "assistant", "zebra archived marmot", 3104, {"active": 0, "compacted": 1}),
    ("s_child", "assistant", "zebra rewound ocelot", 3105, {"active": 0, "compacted": 0}),
    ("s_child", "user", "zebra hidden scaffold", 3106, {"display_kind": "hidden"}),
    *[("s_long", "user" if i % 2 == 0 else "assistant", f"long message number {i} about giraffe", 4001 + i, {})
      for i in range(40)],
    ("s_pred", "user", "the pelican report is due", 5001, {}),
    ("s_cur", "user", "where is the pelican report", 5101, {}),
    ("s_reset_pred", "user", "flamingo budget numbers", 6001, {}),
    ("s_reset_cur", "user", "fresh start flamingo", 6101, {}),
    ("s_echo", "assistant", "", 7001, {"tool_calls": _call("session_search", json.dumps({"query": "quokka"}))}),
    ("s_echo", "tool", "{\"results\": []}", 7002, {"tool_call_id": "c1", "tool_name": "session_search"}),
    ("s_quokka", "user", "quokka facts please", 7101, {}),
    ("s_week1", "user", "agenda for the weekly sync", 7201, {}),
    ("s_week2", "user", "second weekly sync agenda", 7301, {}),
    ("s_ask", "user", "tell me about narwhal tusks", 8001, {}),
    ("s_narwhal", "user", "a narwhal swims north", 8101, {}),
    ("s_archived", "user", "archived lemur notes", 9001, {}),
    ("s_hidden", "user", "hidden lemur notes", 9101, {}),
    ("s_delegate", "user", "delegated lemur task", 9201, {}),
    ("s_branch", "user", "branched deploy question", 9301, {}),
    ("s_cjk", "user", "我们讨论了数据库迁移计划", 9401, {}),
    ("s_preview", "user", "  please rotate the key AKIAIOSFODNN7EXAMPLE and also check everything else now", 9501,
     {}),
]

WORK_SESSIONS = [("w1", "cli", 20000, "Otter study", None, None, None, 0, 0)]
WORK_MESSAGES = [("w1", "user", "otter habitats along the coast", 20001, {}),
                 ("w1", "assistant", "otters like kelp forests", 20002, {})]

# (label, arguments, asking session)
STEPS: list[tuple[str, dict[str, Any], str | None]] = [
    ("discover", {"query": "kubernetes"}, None),
    ("discover-limit-5", {"query": "kubernetes", "limit": 5}, None),
    ("discover-limit-0", {"query": "kubernetes", "limit": 0}, None),
    ("discover-limit-bad", {"query": "kubernetes", "limit": "many"}, None),
    ("discover-full", {"query": "kubernetes", "detail": "full", "limit": 2}, None),
    ("discover-newest", {"query": "kubernetes", "sort": "newest"}, None),
    ("discover-oldest", {"query": "kubernetes", "sort": " Oldest "}, None),
    ("discover-bad-sort", {"query": "kubernetes", "sort": "random"}, None),
    ("discover-after", {"query": "kubernetes", "after": "2026-05-28T20:40:00"}, None),
    ("discover-before", {"query": "kubernetes", "before": "2026-05-28T20:30:00Z"}, None),
    ("discover-after-relative", {"query": "kubernetes", "after": "7d"}, None),
    ("discover-before-relative", {"query": "kubernetes", "before": "2w"}, None),
    ("discover-bad-bound", {"query": "kubernetes", "after": "last tuesday"}, None),
    ("discover-exclude", {"query": "kubernetes", "exclude_session_ids": ["s_beta", " s_beta ", 7]}, None),
    ("discover-exclude-str", {"query": "kubernetes", "exclude_session_ids": "s_alpha"}, None),
    ("discover-exclude-child", {"query": "zebra", "exclude_session_ids": ["s_child"]}, None),
    ("discover-role-tool", {"query": "force", "role_filter": "tool"}, None),
    ("discover-role-all", {"query": "force", "role_filter": "user, assistant,tool"}, None),
    ("discover-role-assistant", {"query": "kubernetes", "role_filter": "assistant"}, None),
    ("discover-secret", {"query": "token"}, None),
    ("discover-walrus-full", {"query": "walrus", "detail": "full"}, None),
    ("discover-heron", {"query": "heron"}, None),
    ("discover-or", {"query": "giraffe OR heron", "limit": 4}, None),
    ("discover-not", {"query": "kubernetes NOT upgrade"}, None),
    ("discover-phrase", {"query": "\"zebra migration\""}, None),
    ("discover-prefix", {"query": "kubern*"}, None),
    ("discover-relaxed-store", {"query": "kubernetes hamster"}, None),
    ("discover-none", {"query": "xylophone"}, None),
    ("discover-current-compacted", {"query": "zebra"}, "s_child"),
    ("discover-hidden-lineage", {"query": "pelican"}, "s_cur"),
    ("discover-reset-pred", {"query": "flamingo"}, "s_reset_cur"),
    ("discover-echo", {"query": "quokka"}, None),
    ("discover-title", {"query": "Weekly sync"}, None),
    ("discover-title-quoted", {"query": "`Deploy pipeline`"}, None),
    ("discover-title-excluded", {"query": "Deploy pipeline", "exclude_session_ids": ["s_alpha"]}, None),
    ("discover-title-window", {"query": "Deploy pipeline", "after": "2026-06-01"}, None),
    ("discover-relaxed-tool", {"query": "narwhal tusks"}, "s_ask"),
    ("discover-archived-hidden", {"query": "lemur"}, None),
    ("discover-cjk-trigram", {"query": "数据库迁移"}, None),
    ("discover-cjk-like", {"query": "数据"}, None),
    ("discover-c01-force", {"query": "--force"}, None),
    ("discover-c01-rm", {"query": "rm -rf"}, None),
    ("discover-c01-env", {"query": ".env"}, None),
    ("in-session", {"query": "zebra", "session_id": "s_child"}, None),
    ("in-session-own", {"query": "zebra", "session_id": "s_child"}, "s_child"),
    ("in-session-live-only", {"query": "continue", "session_id": "s_child"}, "s_root"),
    ("in-session-none", {"query": "xylophone", "session_id": "s_root"}, None),
    ("in-session-missing", {"query": "zebra", "session_id": "nope"}, None),
    ("in-session-full-newest", {"query": "giraffe", "session_id": "s_long", "detail": "full", "sort": "newest"},
     None),
    ("read", {"session_id": "s_alpha"}, None),
    ("read-long", {"session_id": "s_long"}, None),
    ("read-missing", {"session_id": "nope"}, None),
    ("read-blank-query", {"session_id": " s_beta ", "query": "   "}, None),
    ("read-link-default", {"session_id": "default/s_beta"}, None),
    ("read-link-missing", {"session_id": "default/nope"}, None),
    ("scroll", {"session_id": "s_alpha", "around_message_id": 3, "window": 2}, None),
    ("scroll-anchor-whole", {"session_id": "s_alpha", "around_message_id": 6, "window": 3}, None),
    ("scroll-window-0", {"session_id": "s_alpha", "around_message_id": 2, "window": 0}, None),
    ("scroll-window-50", {"session_id": "s_long", "around_message_id": 40, "window": 50}, None),
    ("scroll-window-bad", {"session_id": "s_long", "around_message_id": 40, "window": "wide"}, None),
    ("scroll-bad-anchor", {"session_id": "s_alpha", "around_message_id": "abc"}, None),
    ("scroll-snap", {"session_id": "s_alpha", "around_message_id": 10}, None),
    ("scroll-snap-past", {"session_id": "s_alpha", "around_message_id": 99999}, None),
    ("scroll-rebind", {"session_id": "s_root", "around_message_id": 16}, None),
    ("scroll-live", {"session_id": "s_child", "around_message_id": 16}, "s_child"),
    ("scroll-parent-from-child", {"session_id": "s_root", "around_message_id": 13}, "s_child"),
    ("scroll-archived-own", {"session_id": "s_child", "around_message_id": 18}, "s_child"),
    ("scroll-rewound-own", {"session_id": "s_child", "around_message_id": 19}, "s_child"),
    ("scroll-missing", {"session_id": "nope", "around_message_id": 1}, None),
    ("scroll-query-ignored", {"session_id": "s_beta", "around_message_id": 9, "query": "anything"}, None),
    ("browse", {}, None),
    ("browse-limit", {"limit": 3}, None),
    ("browse-current", {}, "s_child"),
    ("profile-search", {"query": "otter", "profile": "work"}, "s_alpha"),
    ("profile-link-read", {"session_id": "work/w1"}, None),
    ("profile-arg-read", {"session_id": "w1", "profile": " work "}, None),
    ("profile-link-missing", {"session_id": "work/nope"}, None),
    ("profile-browse", {"profile": "work"}, None),
    ("profile-scroll", {"session_id": "w1", "around_message_id": 1, "profile": "work"}, None),
    ("profile-own-miss", {"query": "otter"}, None),
    ("profile-default", {"session_id": "s_beta", "profile": "Default"}, None),
    ("profile-missing", {"query": "otter", "profile": "nosuch"}, None),
    ("profile-link-missing-profile", {"session_id": "nosuch/w1"}, None),
    ("profile-invalid", {"query": "otter", "profile": "Bad Name!"}, None),
    ("profile-reserved", {"query": "otter", "profile": "hermes"}, None),
    ("profile-no-db", {"query": "otter", "profile": "empty"}, None),
]

INTENDED: dict[str, str] = {
    "discover-c01-force": "C01: main's sanitizer passes `--force` to FTS5, which raises a syntax error that main "
                          "turns into no results; the rewrite quotes every term and finds the message.",
    "discover-c01-rm": "C01: main sends `rm -rf` as `rm -rf` (FTS5 reads `-rf` as a column filter: no such column).",
    "discover-c01-env": "C01: main sends `.env` raw (syntax error near \".\"); the rewrite finds it.",
}
C01_STEPS = ("discover-c01-force", "discover-c01-rm", "discover-c01-env")


def _fill(path: Path, sessions: list[tuple[Any, ...]], messages: list[tuple[Any, ...]],
          meta: dict[str, str] | None = None) -> None:
    open_state(path.parent).close()
    conn = sqlite3.connect(path, isolation_level=None)
    for sid, source, offset, title, parent, end, config, archived, hidden in sessions:
        conn.execute(
            "INSERT INTO sessions (id, source, model, started_at, title, parent_session_id, end_reason, ended_at,"
            " model_config, archived, hidden, message_count) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid, source, "m-" + source, T0 + offset, title, parent, end, T0 + offset + 90 if end else None,
             json.dumps(config) if config else None, archived, hidden,
             sum(1 for m in messages if m[0] == sid)))
    for sid, role, content, offset, extra in messages:
        columns = ["session_id", "role", "content", "timestamp", *extra]
        conn.execute(f"INSERT INTO messages ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                     (sid, role, content, T0 + offset, *extra.values()))
    for key, value in (meta or {}).items():
        conn.execute("INSERT OR REPLACE INTO state_meta (key, value) VALUES (?, ?)", (key, value))
    conn.close()


def _homes(root: Path) -> list[Path]:
    """One `state.db` pair (default, profile `work` with a pending index rebuild), copied per side."""
    source = root / "source"
    (source / "work").mkdir(parents=True)
    _fill(source / "state.db", SESSIONS, MESSAGES)
    _fill(source / "work" / "state.db", WORK_SESSIONS, WORK_MESSAGES,
          {"fts_rebuild_high_water": "2", "fts_rebuild_progress": "1"})
    homes = []
    for side in ("main", "ours"):
        home = root / side / "home"
        (home / "profiles" / "work").mkdir(parents=True)
        (home / "profiles" / "empty").mkdir(parents=True)
        (home / "profiles" / "empty" / "config.yaml").write_text("{}\n")
        shutil.copy(source / "state.db", home / "state.db")
        shutil.copy(source / "work" / "state.db", home / "profiles" / "work" / "state.db")
        homes.append(home)
    return homes


_MAIN = r'''
import json, sys
from tools.session_search_tool import session_search
out = []
for label, args, current in json.load(sys.stdin):
    out.append(session_search(
        query=args.get("query") or "", limit=args.get("limit"), window=args.get("window", 5),
        detail=args.get("detail", "adaptive"), current_session_id=current,
        **{k: args.get(k) for k in ("role_filter", "session_id", "around_message_id", "sort", "profile", "after",
                                    "before", "exclude_session_ids")}))
print(json.dumps(out))
'''


def _main(home: Path) -> list[str]:
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(home.parent)}
    done = subprocess.run([str(launcher()), "python", "-c", _MAIN], input=json.dumps(STEPS), capture_output=True,
                          text=True, env=env, timeout=600, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(home_dir: Path) -> list[str]:
    home = Home.at(home_dir)
    config = ConfigStore(home.path).load(lookup=os.environ.get)
    out = []
    for _label, args, current in STEPS:
        ctx = ToolContext(home=home, cwd=home_dir.parent, environ=dict(os.environ), config=config,
                          session_id=current or "", platform="cli", state=ConversationState())
        out.append(session_search(args, ctx))
    return out


def test_session_search_answers_as_main() -> None:
    with tempfile.TemporaryDirectory(prefix="session-search-diff-") as tmp:
        main_home, our_home = _homes(Path(tmp))
        theirs = [json.loads(r) for r in _main(main_home)]
        mine = [json.loads(r) for r in _ours(our_home)]
    differences = []
    for (label, args, _), a, b in zip(STEPS, mine, theirs, strict=True):
        if label in INTENDED:
            continue
        if a != b or json.dumps(a) != json.dumps(b):
            differences.append(f"{label} {json.dumps(args)}:\n  main: {json.dumps(b)[:1500]}\n"
                               f"  ours: {json.dumps(a)[:1500]}")
    assert not differences, "\n".join(differences)
    for label in C01_STEPS:
        at = [s[0] for s in STEPS].index(label)
        assert theirs[at]["count"] == 0                               # the baseline counterexample, still there
        assert mine[at]["count"] >= 1 and mine[at]["results"][0]["session_id"] == "s_alpha"
