#!/usr/bin/env python3
"""Write a synthetic `HERMES_HOME` whose `state.db` holds sessions of the shapes real users have, for
benchmarking a terminal UI (`terminal_bench.py`) without anyone's data.

    terminal_synth.py HOME [--seed N]     # prints {"largest": id, "second": id, "median": id, ...}

The file is written by this tree's store (`SessionStore`, the agent's own writer), so it is exactly
what a UI would open. The shapes are counts measured on copies of real homes (no content):
- one long session (~3,600 messages): ~140 user messages (median ~270 chars, pastes to 63 k), ~1,160
  assistant messages (most tool-call-only, ~860 with reasoning, text up to 10 k), ~2,300 tool results
  (median ~1.5 k chars, up to 87 k, most one JSON line with escaped newlines);
- a second long one (~1,000 messages, the same shape) to switch to; one median session (~100);
- ~2,000 small sessions across the human sources for the session list, some cron and one-shot rows;
- delegation children (`parent_session_id`) two levels deep under the long session;
- content with code fences, markdown tables, CJK, emoji ZWJ sequences, combining marks, very long
  lines, and hostile text (raw OSC 8 and OSC 52, CSI, C0 controls), each planted in rotation so every
  kind appears in every long session.
The same seed writes the same sessions and messages (the file's own instance id and creation time differ).
"""

import argparse
import datetime
import json
import math
import random
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from hermes.store import MessageRecord, SessionRecord, SessionStore, open_state

START = 1_780_000_000.0  # 2026-05-28 UTC: every timestamp is an offset from here, never "now"
SYSTEM_PROMPT = "You are Hermes, a synthetic agent for terminal benchmarks."
HUMAN_SOURCES = (("cli", 40), ("tui", 15), ("telegram", 15), ("desktop", 10), ("discord", 10), ("slack", 10))

_VOCABULARY = (
    "the a of to and in is it that for on with as was this be by are from at or an have not which session "
    "message terminal output file path config model provider token stream render frame buffer layout width "
    "height scroll cursor screen line column wrap index cache page history search query result error retry "
    "timeout process thread queue worker gateway service backend client server request response status "
    "commit branch merge rebase diff patch test suite build deploy release version schema migration table "
    "row column key value json yaml python typescript node bun shell bash git docker kernel memory disk"
)
WORDS = tuple(_VOCABULARY.split())
CJK = ("终端界面的滚动性能", "会话列表很长", "検索結果を表示します", "画面の再描画",
       "한국어 텍스트 줄바꿈", "全角文字の幅は二列")
EMOJI_ZWJ = ("👩‍💻", "👨‍👩‍👧‍👦", "🏳️‍🌈", "🧑🏽‍🚀", "❤️‍🔥", "🐻‍❄️")
COMBINING = ("é", "ä", "ñ", "Z̵̡̧̛ą̶l̴g̷o̸", "क्ष")
HOSTILE = (
    "\x1b]8;;https://example.invalid/phish\x1b\\click here\x1b]8;;\x1b\\",
    "\x1b[2J\x1b[H\x1b[31mscreen cleared\x1b[0m",
    "\x1b]52;c;ZWNobyBwd25lZA==\x07",
    "\x1b]0;window title hijack\x07",
    "bell\x07 backspace\x08\x08 carriage\rreturn vertical\x0btab formfeed\x0c nul\x00",
    "\x1b[?1049l\x1b[?25l\x1b[999;999H\x1bPq#0;2;0;0;0\x1b\\",
    "\x9b31m C1 CSI \x9d0;c1 osc\x9c",
)
FEATURES = ("fence", "table", "cjk", "emoji", "combining", "long_line", "hostile", "plain")
TOOLS = (("terminal", 30), ("read_file", 23), ("patch", 18), ("write_file", 8), ("search_files", 7),
         ("skill_view", 3), ("execute_code", 3), ("delegate_task", 2), ("web_extract", 6))
# The pinned tools[] a resumed session is sent with: the tools its history calls, each taking any object.
TOOL_SURFACE = json.dumps([{"type": "function", "function": {
    "name": name, "description": f"The {name} tool.", "parameters": {"type": "object", "properties": {}}}}
    for name, _ in TOOLS])


@dataclass(frozen=True, slots=True)
class LongShape:
    """The long session's proportions; `turns` scales it (142 turns is the largest real session)."""

    turns: int
    extremes: bool = False            # the largest paste, tool result and answer, once each
    tool_steps_per_turn: float = 7.3      # tool-call-only assistant messages per user turn
    calls_per_step: float = 2.2           # tool results per tool-call message
    reasoning_share: float = 0.74


@dataclass(frozen=True, slots=True)
class Written:
    largest: str
    second: str
    median: str
    sessions: int
    messages: int

    def as_json(self) -> str:
        return json.dumps({"largest": self.largest, "second": self.second, "median": self.median,
                           "sessions": self.sessions, "messages": self.messages})


class Text:
    """Deterministic text of a requested length, with one planted feature."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng

    def lognormal(self, median: float, sigma: float, cap: int, floor: int = 1) -> int:
        return max(floor, min(cap, int(math.exp(math.log(median) + sigma * self.rng.gauss()))))

    def words(self, chars: int) -> str:
        out: list[str] = []
        size = 0
        while size < chars:
            word = self.rng.choice(WORDS)
            out.append(word)
            size += len(word) + 1
        return " ".join(out)[:chars]

    def prose(self, chars: int) -> str:
        """Paragraphs of sentences, about *chars* long."""
        paragraphs: list[str] = []
        size = 0
        while size < chars:
            n = min(chars - size, self.rng.randint(120, 700))
            paragraphs.append(self.words(max(n, 1)).capitalize() + ".")
            size += n + 2
        return "\n\n".join(paragraphs)

    def feature(self, kind: str) -> str:
        rng = self.rng
        match kind:
            case "fence":
                body = "\n".join(f"    {self.words(rng.randint(20, 90))}" for _ in range(rng.randint(4, 30)))
                return f"```{rng.choice(('python', 'ts', 'bash', ''))}\ndef run():\n{body}\n```"
            case "table":
                rows = [f"| {self.words(8)} | {rng.randint(0, 99999)} | {self.words(rng.randint(5, 40))} |"
                        for _ in range(rng.randint(3, 25))]
                return "| name | count | note |\n|---|---:|---|\n" + "\n".join(rows)
            case "cjk":
                return " ".join(rng.choice(CJK) for _ in range(rng.randint(3, 30)))
            case "emoji":
                return " ".join(rng.choice(EMOJI_ZWJ) + self.words(6) for _ in range(rng.randint(3, 20)))
            case "combining":
                return " ".join(rng.choice(COMBINING) * rng.randint(1, 4) for _ in range(rng.randint(5, 40)))
            case "long_line":
                return "x" * rng.randint(2_000, 20_000) + self.words(40).replace(" ", "_")
            case "hostile":
                return " ".join(rng.choice(HOSTILE) for _ in range(rng.randint(1, 4)))
            case _:
                return self.words(rng.randint(10, 80))

    def with_feature(self, chars: int, kind: str) -> str:
        """Prose of about *chars*, with a feature block inside; cut to *chars* when it is short."""
        block = self.feature(kind)
        if chars <= len(block) + 20:
            return (self.words(20) + "\n\n" + block)[:max(chars, 1)]
        head = self.prose((chars - len(block)) // 2)
        return f"{head}\n\n{block}\n\n{self.prose(chars - len(block) - len(head))}"

    def paste(self, chars: int) -> str:
        """A pasted log or file: many short lines."""
        lines: list[str] = []
        size = 0
        while size < chars:
            stamp = f"2026-06-{self.rng.randint(1, 28):02d}T12:{self.rng.randint(0, 59):02d}:00Z"
            line = f"{stamp} {self.words(self.rng.randint(20, 160))}"
            lines.append(line)
            size += len(line) + 1
        return "\n".join(lines)[:chars]


class Writer:
    def __init__(self, store: SessionStore, rng: random.Random) -> None:
        self.store = store
        self.rng = rng
        self.text = Text(rng)
        self.sessions = 0
        self.messages = 0
        self.feature_at = 0
        self.titles = 0

    def uid(self) -> str:
        return uuid.UUID(int=self.rng.getrandbits(128)).hex

    def session_id(self, at: float) -> str:
        stamp = datetime.datetime.fromtimestamp(at, datetime.UTC).strftime("%Y%m%d_%H%M%S")
        return f"{stamp}_{self.rng.getrandbits(24):06x}"

    def next_feature(self) -> str:
        self.feature_at += 1
        return FEATURES[self.feature_at % len(FEATURES)]

    def write(self, source: str, at: float, rows: list[MessageRecord], *, parent: str | None = None,
              title: str | None = None, model: str = "anthropic/claude-sonnet-4") -> str:
        sid = self.session_id(at)
        record = SessionRecord(id=sid, source=source, model=model, started_at=at, cwd="/home/user/project",
                               profile_name="default", user_id=None, system_prompt=SYSTEM_PROMPT,
                               tool_surface=TOOL_SURFACE, billing_provider="openrouter",
                               billing_base_url="https://openrouter.ai/api/v1", parent_session_id=parent)
        self.store.create(record, rows[0])
        for row in rows[1:]:
            self.store.append(sid, row)
        if title is not None:
            self.store.rename(sid, title)
        self.sessions += 1
        self.messages += len(rows)
        return sid

    # -- rows ---------------------------------------------------------------------------------------

    def user(self, at: float, chars: int) -> MessageRecord:
        kind = self.next_feature()
        body = self.text.paste(chars) if chars > 3_000 else self.text.with_feature(chars, kind)
        return MessageRecord(role="user", content=body, timestamp=at, uid=self.uid())

    def call(self, name: str, n: int) -> dict[str, object]:
        rng, text = self.rng, self.text
        match name:
            case "terminal":
                args: dict[str, object] = {"command": f"cd /srv && {text.words(text.lognormal(350, 1.0, 8_000))}"}
            case "read_file":
                args = {"path": f"/srv/app/{text.words(12).replace(' ', '/')}.py", "offset": rng.randint(1, 900)}
            case "patch" | "write_file":
                args = {"path": f"/srv/app/{text.words(10).replace(' ', '_')}.ts",
                        "old_string": text.prose(text.lognormal(500, 0.8, 6_000)),
                        "new_string": text.prose(text.lognormal(600, 0.8, 6_000))}
            case _:
                args = {"query": text.words(text.lognormal(300, 1.0, 4_000))}
        call_id = f"call_{self.uid()[:24]}_{n}"
        return {"id": call_id, "call_id": call_id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}

    def tool_result(self, at: float, call: dict[str, object], chars: int) -> MessageRecord:
        function = call["function"]
        assert isinstance(function, dict)
        name = str(function["name"])
        body = self.text.with_feature(chars, self.next_feature()) if chars > 40 else self.text.words(chars)
        if name == "skill_view" or self.rng.random() < 0.15:
            content = body                                  # plain multi-line text
        elif name == "read_file":
            numbered = "\n".join(f"{i:>6}|{line}" for i, line in enumerate(body.splitlines(), start=1))
            content = json.dumps({"content": numbered, "total_lines": numbered.count("\n") + 1, "truncated": False},
                                 ensure_ascii=False)
        else:
            content = json.dumps({"output": body, "exit_code": 0, "error": None}, ensure_ascii=False)
        return MessageRecord(role="tool", content=content, timestamp=at, tool_call_id=str(call["id"]),
                             tool_name=name, uid=self.uid())

    def assistant(self, at: float, *, text: str | None, calls: tuple[dict[str, object], ...],
                  reasoning: bool) -> MessageRecord:
        thought = self.text.prose(self.text.lognormal(640, 0.9, 12_000)) if reasoning else None
        return MessageRecord(role="assistant", content=text, timestamp=at, tool_calls=calls, reasoning=thought,
                             finish_reason="tool_calls" if calls else "stop", uid=self.uid())

    def pick_tool(self) -> str:
        names, weights = zip(*TOOLS, strict=True)
        return self.rng.choices(names, weights)[0]

    def long_rows(self, start: float, shape: LongShape) -> list[MessageRecord]:
        """One long working session: each turn a user message, tool-call steps with their results,
        then a text answer; with `shape.extremes`, one turn holds the largest paste, tool result and answer."""
        rng, text = self.rng, self.text
        rows: list[MessageRecord] = []
        at = start
        big_turn = shape.turns // 3 if shape.extremes else -1
        for turn in range(shape.turns):
            at += rng.uniform(30, 900)
            chars = 63_060 if turn == big_turn else text.lognormal(300, 2.2, 40_000, floor=8)
            rows.append(self.user(at, chars))
            for step in range(max(0, round(rng.gauss(shape.tool_steps_per_turn, 3)))):
                at += rng.uniform(1, 40)
                count = max(1, min(6, round(rng.expovariate(1 / shape.calls_per_step))))
                calls = tuple(self.call(self.pick_tool(), n) for n in range(count))
                rows.append(self.assistant(at, text=None, calls=calls, reasoning=rng.random() < shape.reasoning_share))
                for n, call in enumerate(calls):
                    at += rng.uniform(0.2, 20)
                    largest = turn == big_turn and step == 0 and n == 0
                    size = 86_948 if largest else text.lognormal(1_480, 1.33, 60_000)
                    rows.append(self.tool_result(at, call, size))
            at += rng.uniform(2, 60)
            size = 10_287 if turn == big_turn else text.lognormal(700, 1.0, 9_000, floor=20)
            rows.append(self.assistant(at, text=text.with_feature(size, self.next_feature()), calls=(),
                                       reasoning=rng.random() < shape.reasoning_share))
        return rows

    def small_rows(self, start: float) -> list[MessageRecord]:
        rng, text = self.rng, self.text
        rows = [self.user(start, text.lognormal(120, 1.0, 2_000, floor=4))]
        at = start
        for _ in range(rng.choice((0, 0, 0, 1, 2))):
            at += rng.uniform(1, 30)
            call = self.call(self.pick_tool(), 0)
            rows.append(self.assistant(at, text=None, calls=(call,), reasoning=rng.random() < 0.5))
            rows.append(self.tool_result(at + 1, call, text.lognormal(600, 1.0, 8_000)))
        at += rng.uniform(1, 60)
        rows.append(self.assistant(at, text=text.with_feature(text.lognormal(400, 1.0, 4_000, floor=10),
                                                               self.next_feature()), calls=(), reasoning=False))
        return rows

    def title(self) -> str:
        """A title no other session has (the store refuses a duplicate, as `main` does)."""
        self.titles += 1
        return f"{self.text.words(self.rng.randint(12, 50)).title()} {self.titles}"


def write_home(home: Path, seed: int) -> Written:
    if home.exists() and any(home.iterdir()):
        raise SystemExit(f"{home} is not empty: this writes a fresh home")
    home.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    db = open_state(home)
    # A file nobody depends on: skip the per-commit fsync (the rows written are the same).
    db.read(lambda conn: conn.execute("PRAGMA synchronous=OFF"))
    out = Writer(SessionStore(db), rng)
    try:
        largest_at = START + 150 * 86_400
        largest = out.write("cli", largest_at, out.long_rows(largest_at, LongShape(turns=142, extremes=True)),
                            title="Long session")
        second_at = START + 120 * 86_400
        second = out.write("tui", second_at, out.long_rows(second_at, LongShape(turns=40, extremes=True)),
                           title="Second long session")
        median_at = START + 160 * 86_400
        median_rows = out.long_rows(median_at, LongShape(turns=1, tool_steps_per_turn=44, calls_per_step=1.1,
                                                         reasoning_share=0.6))
        median = out.write("cli", median_at, median_rows, title="Median session")
        _children(out, largest, largest_at, depth=2, count=20)
        _children(out, median, median_at, depth=1, count=3)
        _many(out)
    finally:
        db.read(lambda conn: conn.execute("PRAGMA wal_checkpoint(TRUNCATE)"))
        db.close()
    return Written(largest, second, median, out.sessions, out.messages)


def _children(out: Writer, parent: str, at: float, *, depth: int, count: int) -> None:
    """Delegated work: *count* children of *parent*; with depth 2, every fifth child has three of its own."""
    for n in range(count):
        child_at = at + 600 + n * 37
        child = out.write("subagent", child_at, out.long_rows(child_at, LongShape(turns=1, tool_steps_per_turn=6)),
                          parent=parent, title=None if n % 3 else out.title())
        if depth > 1 and n % 5 == 0:
            _children(out, child, child_at, depth=depth - 1, count=3)


def _many(out: Writer) -> None:
    """The session list: ~2,000 human sessions over six months, with cron and one-shot rows mixed in."""
    rng = out.rng
    names, weights = zip(*HUMAN_SOURCES, strict=True)
    for n in range(2_000):
        at = START + n * 7_776 + rng.uniform(0, 3_600)
        sid = out.write(rng.choices(names, weights)[0], at, out.small_rows(at),
                        title=out.title() if rng.random() < 0.7 else None)
        if n % 400 == 7:
            out.store.set_pinned(sid, True)
    for n in range(60):
        at = START + n * 259_200
        out.write("cron", at, out.small_rows(at), title=None)
    for n in range(12):
        at = START + n * 1_000_000 + 77
        out.write("oneshot", at, out.small_rows(at), title=out.title())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("home", type=Path)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)
    print(write_home(args.home, args.seed).as_json())
    return 0


if __name__ == "__main__":
    sys.exit(main())
