"""Build a large Hermes home for the scale benchmark, through the store's own write path.

    .venv/bin/python scripts/bench/scale/fixture.py <home> [--long 3000] [--short 6000] [--side 1955] [--seed 7]

The rows are made the way the agent makes them: each turn goes through `Transcript` (user messages,
replies with tool calls, one result per call) and `hermes.agent.setup.record`, and lands with the
store's own `insert_session` / `insert_message` (one transaction per session), `SessionStore.end`,
`replace_active` (in-place compaction), `rename` and `set_pinned`. Only the timestamps are the
fixture's: a year of history instead of "now".

The shape is a set of counts measured on scratch copies of real homes (never their content): how
many messages a session holds, how long each kind of message is, how often a reply calls tools and
how many, how much reasoning it keeps, which tools, which sources. Text is synthetic: Zipf-drawn
words from a fixed made-up vocabulary, so full-text search has frequent and rare words to find, and
each session carries one marker word (`zq<number>`) that appears in it alone.

What it builds, at the default scale:
- the default profile: `--long` long sessions (lengths from the top quartile of the measured
  distribution, plus the three measured giants: 3,595, 899 and 883 messages, the largest with a
  200,000-character message near its newest turns), `--short` short sessions (cron runs, one-shots,
  quick chats), delegated subagent sessions under some long ones, compression lineages (`main`'s
  way: a segment ended in `compression` and continued in a child row) and in-place compactions
  (this build's way: rows archived as `compacted`), pictures (kept files the user attached and
  `vision_analyze` calls), titles, pins;
- `profiles/side`: `--side` mostly short sessions (a measured profile held 1,955).

Every session ran on a `custom` endpoint: a resumed chat follows the profile's configured endpoint (`main`'s
rule), so a benchmark that points config.yaml at a stand-in model can continue any of them.

Deterministic for a given seed and arguments. Prints what it wrote and how long it took.
"""

import argparse
import bisect
import json
import math
import random
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

from hermes.agent.conversation.parts import Image, Kept, Typed, UserMessage
from hermes.agent.setup import record
from hermes.agent.transcript import RowMeta, Transcript
from hermes.model import AssistantTurn, Finish, ToolCall, Usage
from hermes.store.records import ChatColumns, MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, insert_message, insert_session, open_state
from hermes.tools import Status, ToolOutcome

# --- the measured shape (counts only) ------------------------------------------------------------
# Quantiles as (percentile, value); sampling interpolates between them.
LONG_LENGTH = ((0, 74), (10, 81), (25, 96), (50, 147), (75, 240), (90, 327), (95, 515), (99, 602), (100, 1200))
SHORT_LENGTH = ((0, 2), (10, 2), (25, 6), (50, 23), (75, 50), (100, 73))
GIANTS = (3595, 899, 883)
USER_CHARS = ((0, 5), (10, 24), (25, 59), (50, 262), (75, 929), (90, 5532), (95, 14447), (99, 135094), (100, 200000))
REPLY_CHARS = ((0, 20), (25, 60), (50, 164), (75, 600), (90, 1282), (95, 4697), (99, 10781), (100, 26726))
TOOL_CHARS = ((0, 20), (10, 151), (25, 369), (50, 1327), (75, 4198), (90, 10877), (95, 19434), (99, 49911),
              (99.9, 87131), (100, 103263))
REASONING_CHARS = ((0, 50), (10, 163), (25, 249), (50, 383), (75, 760), (90, 1816), (95, 3140), (99, 10334),
                   (100, 60934))
CALLS_PER_REPLY = ((0, 1), (75, 1), (90, 2), (95, 3), (99, 6), (99.9, 10), (100, 14))
TOOLS = (("terminal", 45), ("read_file", 15), ("write_file", 8), ("patch", 8), ("execute_code", 6),
         ("search_files", 5), ("skill_view", 3), ("web_search", 3), ("vision_analyze", 2), ("web_extract", 2),
         ("process_manage", 1), ("delegate_task", 1))
LONG_SOURCES = (("tui", 35), ("desktop", 25), ("cli", 15), ("discord", 10), ("telegram", 10), ("local", 5))
SHORT_SOURCES = (("cron", 40), ("oneshot", 15), ("tui", 15), ("desktop", 15), ("cli", 10), ("telegram", 5))
REPLY_HAS_TEXT = 0.25      # three replies in four only call tools
REPLY_HAS_REASONING = 0.30
ROUNDS_PER_TURN = (1, 16)  # tool rounds before the closing reply: about one user message in twenty rows
YEAR = 365 * 86400.0


def quantile(rng: random.Random, table: tuple[tuple[float, int], ...]) -> int:
    u = rng.random() * 100
    ps = [p for p, _ in table]
    i = max(1, bisect.bisect_left(ps, u))
    (p0, v0), (p1, v1) = table[i - 1], table[min(i, len(table) - 1)]
    if p1 == p0:
        return v1
    # Log-interpolate: lengths spread over orders of magnitude.
    t = (u - p0) / (p1 - p0)
    return max(1, int(math.exp(math.log(max(v0, 1)) + t * (math.log(max(v1, 1)) - math.log(max(v0, 1))))))


def weighted(rng: random.Random, table: tuple[tuple[str, int], ...]) -> str:
    return rng.choices([name for name, _ in table], [w for _, w in table])[0]


class Words:
    """Synthetic text: a made-up vocabulary drawn by a Zipf law, cut from one long pre-drawn stream."""

    def __init__(self, rng: random.Random, vocabulary: int = 30_000, stream: int = 6_000_000) -> None:
        syllables = [a + b for a in "bcdfghjklmnprstvwz" for b in "aeiou"]
        words = sorted({"".join(rng.choice(syllables) for _ in range(rng.randint(1, 4))) for _ in range(vocabulary)})
        rng.shuffle(words)
        weights = [1 / (rank + 1) for rank in range(len(words))]
        out: list[str] = []
        size = 0
        while size < stream:
            chunk = rng.choices(words, weights, k=5000)
            for i in range(0, len(chunk), rng.randint(9, 17)):
                line = " ".join(chunk[i:i + 12])
                out.append(line)
                size += len(line) + 1
        self.stream = "\n".join(out)
        self.rng = rng

    def text(self, chars: int) -> str:
        if chars <= 0:
            return ""
        parts: list[str] = []
        left = chars
        while left > 0:
            take = min(left, len(self.stream) - 1)
            start = self.rng.randrange(0, len(self.stream) - take)
            parts.append(self.stream[start:start + take])
            left -= take
        return "".join(parts)[:chars]


@dataclass
class Clock:
    at: float

    def tick(self, rng: random.Random, lo: float = 2.0, hi: float = 90.0) -> float:
        self.at += rng.uniform(lo, hi)
        return self.at


class Builder:
    def __init__(self, home: Path, rng: random.Random, words: Words, profile: str) -> None:
        self.home, self.rng, self.words, self.profile = home, rng, words, profile
        self.db = open_state(home)
        self.store = SessionStore(self.db)
        self.sessions = 0
        self.messages = 0
        self.next_id = 0
        self.titles: set[str] = set()
        self.last = ""
        self.system = "You are Hermes, a helpful agent.\n" + words.text(6000)
        self.tools_doc = json.dumps([{"type": "function", "function": {"name": n, "parameters": {}}}
                                     for n, _ in TOOLS])

    def new_id(self, started: float) -> str:
        self.next_id += 1
        stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime(started))
        return f"{stamp}_{self.next_id:06x}"

    def session(self, *, length: int, source: str, started: float, parent: str | None = None,
                config: dict | None = None, big_message: int = 0, pictures: bool = True,
                delegate: bool = False) -> tuple[str, float]:
        """One session of about *length* rows, written in one transaction. Returns its id and its end."""
        rng, words = self.rng, self.words
        sid = self.new_id(started)
        clock = Clock(started)
        rows: list[MessageRecord] = []

        def sink(row, meta: RowMeta) -> None:
            rows.append(replace(record(row, meta), timestamp=clock.tick(rng)))

        transcript = Transcript(self.system, sink)
        marker = f"zq{self.next_id}"
        children: list[tuple[str, int]] = []
        turn = 0
        while len(rows) < length:
            turn += 1
            text = words.text(quantile(rng, USER_CHARS))
            if turn == 1:
                text = f"{marker} {text}"
            if big_message and len(rows) >= length - 40:
                text, big_message = words.text(big_message), 0
            message = UserMessage.typed(text)
            if pictures and rng.random() < 0.02:
                path = self.home / "native-inputs" / f"{rng.getrandbits(64):016x}" / "screenshot.png"
                message = UserMessage((Typed(text), Image(Kept(path, "image/png"))))
            transcript.append_user(message)
            rounds = rng.randint(*ROUNDS_PER_TURN)
            for _ in range(rounds):
                if len(rows) >= length - 2:
                    break
                n = quantile(rng, CALLS_PER_REPLY)
                calls = []
                for _ in range(n):
                    name = weighted(rng, TOOLS)
                    if name == "delegate_task" and not delegate:
                        name = "terminal"
                    args = {"command": words.text(rng.randint(10, 120))} if name == "terminal" else {
                        "path": f"/work/repo/src/{words.text(12).replace(' ', '_')}.py"}
                    calls.append(ToolCall(f"call_{rng.getrandbits(48):012x}", name, json.dumps(args)))
                reply_text = words.text(quantile(rng, REPLY_CHARS)) if rng.random() < REPLY_HAS_TEXT else ""
                reasoning = words.text(quantile(rng, REASONING_CHARS)) if rng.random() < REPLY_HAS_REASONING else None
                usage = Usage(prompt_tokens=rng.randint(2000, 120000), completion_tokens=rng.randint(20, 2000))
                transcript.append_assistant(AssistantTurn(reply_text, tuple(calls), Finish.TOOL_CALLS, usage,
                                                          reasoning))
                for call in calls:
                    transcript.start(call.id)
                    if call.name == "delegate_task":
                        children.append((call.id, quantile(rng, SHORT_LENGTH) * 3))
                    status = Status.ERROR if rng.random() < 0.04 else Status.OK
                    transcript.add_result(call.id, ToolOutcome(words.text(quantile(rng, TOOL_CHARS)), status))
            usage = Usage(prompt_tokens=rng.randint(2000, 120000), completion_tokens=rng.randint(20, 4000))
            transcript.append_assistant(AssistantTurn(words.text(quantile(rng, REPLY_CHARS)), (), Finish.STOP, usage))
            clock.tick(rng, 60, 3600)  # the person reads, thinks, comes back

        chat = None
        if source in ("discord", "telegram"):
            chat = ChatColumns(session_key=f"agent:main:{source}:dm:{self.next_id}", chat_id=str(self.next_id),
                               chat_type="dm", display_name=f"user {self.next_id % 97}")
        record_ = SessionRecord(
            id=sid, source=source, model="anthropic/claude-sonnet-4.6", started_at=started,
            cwd=f"/work/repo{self.next_id % 23}", profile_name=self.profile, user_id=None,
            system_prompt=self.system, tool_surface=self.tools_doc, billing_provider="custom",
            billing_base_url="http://127.0.0.1:9/v1", model_config=config or {},
            parent_session_id=parent, chat=chat)

        def write(conn) -> None:
            insert_session(conn, record_)
            for row in rows:
                insert_message(conn, sid, row, None)

        self.db.write(write)
        self.sessions += 1
        self.messages += len(rows)
        for _, child_length in children:
            child_started = started + rng.uniform(60, 600)
            self.session(length=child_length, source="subagent", started=child_started, parent=sid,
                         config={"_delegate_from": sid, "_subagent_id": f"sa-0-{rng.getrandbits(32):08x}"},
                         pictures=False)
            self.store.end(self.last, "agent_close", child_started + 600)
        self.last = sid
        return sid, clock.at

    def title(self, sid: str) -> None:
        while True:
            name = " ".join(self.words.text(40).split()[:4]).title() or "Untitled"
            if name not in self.titles:
                self.titles.add(name)
                self.store.rename(sid, name)
                return

    def compact_in_place(self, sid: str) -> None:
        """This build's compaction: the active rows archived, a summary and the newest rows kept."""
        rows = [r for r in self.store.messages(sid)]
        kept = rows[-4:]
        summary = MessageRecord(role="user", content="[CONTEXT SUMMARY]: " + self.words.text(3000),
                                timestamp=kept[0].timestamp, summary=True)
        # Re-inserted rows keep their uid (carried); the summary row gets a fresh one.
        self.store.replace_active(sid, [summary, *kept], self.system, self.tools_doc)


def build(home: Path, *, long: int, short: int, side: int, seed: int, end: float) -> dict[str, object]:
    """*end*: the newest activity (a year of history before it)."""
    rng = random.Random(seed)
    began = time.perf_counter()
    words = Words(rng)
    home.mkdir(parents=True, exist_ok=True)
    default = Builder(home, rng, words, "default")
    plan: list[tuple[str, int]] = [("giant", g) for g in GIANTS]
    plan += [("long", quantile(rng, LONG_LENGTH)) for _ in range(long - len(GIANTS))]
    plan += [("short", quantile(rng, SHORT_LENGTH)) for _ in range(short)]
    rng.shuffle(plan)
    # Giants last-active near the end of the year: they are the chats a person reopens.
    starts = sorted(end - 2 * 86400 - rng.uniform(0, YEAR) for _ in plan)  # room to finish before *end*
    pins = 0
    for i, ((kind, length), started) in enumerate(zip(plan, starts, strict=True)):
        if kind == "giant":
            started = end - YEAR * 0.02 * (GIANTS.index(length) + 1)
        source = weighted(rng, SHORT_SOURCES if kind == "short" else LONG_SOURCES)
        big = 200_000 if length == GIANTS[0] else 0
        lineage = kind != "short" and rng.random() < 0.08
        if lineage:
            # `main`'s compression: the conversation goes on in a child row; the title stays on the line.
            first, _ = default.session(length=max(2, length // 2), source=source, started=started,
                                       delegate=True)
            cut = started + 3600
            default.store.end(first, "compression", cut)
            sid, ended = default.session(length=max(2, length - length // 2), source=source, started=cut + 1,
                                         parent=first, big_message=big, delegate=True)
            default.title(first)
        else:
            sid, ended = default.session(length=length, source=source, started=started, big_message=big,
                                         delegate=kind != "short")
            if source != "cron":
                default.title(sid)
        if kind != "short" and rng.random() < 0.06:
            default.compact_in_place(sid)
        if source == "cron":
            default.store.end(sid, "cron_complete", ended + 1)
        elif rng.random() < 0.5:
            default.store.end(sid, "tui_close" if source == "tui" else "cli_close", ended + 1)
        if kind == "giant" or (pins < 8 and rng.random() < 0.004):
            default.store.set_pinned(sid, True)
            pins += 1
        if (i + 1) % 250 == 0:
            print(f"  default: {i + 1}/{len(plan)} sessions planned, {default.messages} rows, "
                  f"{time.perf_counter() - began:.0f}s", file=sys.stderr, flush=True)
    default.db.close()

    side_home = home / "profiles" / "side"
    other = Builder(side_home, rng, words, "side")
    for started in sorted(end - rng.uniform(0, YEAR) for _ in range(side)):
        sid, ended = other.session(length=quantile(rng, SHORT_LENGTH), source=weighted(rng, SHORT_SOURCES),
                                   started=started, pictures=False)
        other.title(sid)
    other.db.close()
    return {"home": str(home), "seed": seed, "default_sessions": default.sessions,
            "default_messages": default.messages, "side_sessions": other.sessions, "side_messages": other.messages,
            "seconds": round(time.perf_counter() - began, 1),
            "bytes": sum(p.stat().st_size for p in home.rglob("state.db*"))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("home", type=Path)
    parser.add_argument("--long", type=int, default=3000)
    parser.add_argument("--short", type=int, default=6000)
    parser.add_argument("--side", type=int, default=1955)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--end", type=float, default=time.time() // 86400 * 86400,
                        help="newest activity, epoch seconds (default: today, 00:00 UTC)")
    args = parser.parse_args()
    if (args.home / "state.db").exists():
        parser.error(f"{args.home} already has a state.db; give an empty folder")
    print(json.dumps(build(args.home, long=args.long, short=args.short, side=args.side, seed=args.seed, end=args.end)))


if __name__ == "__main__":
    main()
