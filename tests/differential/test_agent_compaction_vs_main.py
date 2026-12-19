"""Automatic compaction sends `main`'s requests. One long scripted conversation (each turn reads a
~23 KB file with `terminal`, window 64,000) runs through `main` (`hermes chat -q`, one process per
turn, `--resume` after the first) and through `Session` (opened, then resumed per turn), and every
chat request is compared: the same count, the same messages, the summarizer's request whole.

Normalized: session ids (`main`'s `local-<hash>`, ours `YYYYmmdd_HHMMSS_xxxxxx`), the archive
files' timestamps and their effect on sort order, dates, a kept picture's file name, and the home
and work paths. The system prompt and tools[] of the agent's own requests are compared within
each side only (each side repeats its first request's
bytes through every compaction): `main`'s `chat -q` surface and the session's differ in ways
that belong to the prompt-surface slice, not to compaction. For the same reason the scripted
provider counts that prefix as a fixed number of tokens on both sides.

Cases: the first compaction (10 turns, during turn 8), a second one that updates the first summary
(15 turns, during turn 14), a summarizer that replies empty (abort, a 30 s cooldown that holds
compaction through the next turn), the provider refusing turn 5's last call as over its window
(the compaction that answers it, then the same call again), and a window of 100,000 whose first
compaction summarizes more than the summarizer's 160,000-character input cap (sampled runs), and a
picture attached on the turn that compacts (priced at main's 1,500 tokens in the tail walk).

Rows `main` reaches only through long or unusual conversations go through `main`'s
`ContextCompressor.compress` in-process instead (`main_compressor.py`, `main`'s interpreter) and
through `compaction.compact`, on the same rows: the summarizer's request and the rows returned
must be equal. Archive naming alone uses the same fixed clock on both sides, so filenames,
suffixes, file contents and order can be compared exactly. A separate case advances that clock.
"""

import difflib
import hashlib
import json
import os
import random
import re
import sqlite3
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended
from tests.differential.main_compressor import archive_clock
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.agent.compaction import CompactionPolicy, Place, SummaryFailed, compact, partial, stubs, texts
from hermes.agent.compaction.row_kinds import read, rows_of
from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.ids import session_id

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

SUMMARY = "## Active Task\nKeep reading files.\n\n## Goal\nRead every file."
# `main`'s system row and tools[] measure 10,635 tokens; counted so for both sides, the provider
# reports the same usage for the same conversation and the triggers fire where `main`'s did.
PREFIX_TOKENS = 10_635
WORDS = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet"]


# The provider refusing a request as over its window: the compaction that answers it, then the same
# request again (the ladder's COMPRESS step, the agent's).
OVERFLOW = {"status": 400, "error": "This model's maximum context length is 64000 tokens. However, your messages "
                                    "resulted in 70000 tokens."}


def converse(side: str, root: Path, turns: int, summary: str, overflow_at: int = 0, *, rounds: int = 1,
             lines: int = 300, window: int = 64_000, picture_at: int = 0) -> list[dict]:
    """Each turn reads *rounds* files of *lines* lines, one `terminal` call per round. Turn
    *picture_at* also attaches a picture (a vision model: it is sent as an `image_url` part)."""
    home, work, log = root / side / "home", root / side / "work", root / side / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir(parents=True)
    rng = random.Random(7)
    names = {i: [f"f{i}.txt"] if rounds == 1 else [f"f{i}_{k}.txt" for k in range(rounds)]
             for i in range(1, turns + 1)}
    for name in (n for i in names for n in names[i]):
        (work / name).write_text("\n".join(" ".join(rng.choice(WORDS) for _ in range(12)) for _ in range(lines)) + "\n")
    steps = [step for i in range(1, turns + 1) for step in (
        *({"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat {name}"}}]} for name in names[i]),
        *([OVERFLOW] if i == overflow_at else []),
        {"text": f"Turn {i}: the file f{i}.txt holds 140 lines of NATO words."})]
    server = fake_provider.serve(steps, log, summary, measured=True, prefix_tokens=PREFIX_TOKENS)
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
                                          f"  context_length: {window}\n"
                                          + ("  supports_vision: true\n" if picture_at else "")
                                          # `main`'s `chat -q` process ends before its background review could
                                          # run; one long `Session` would review after turn 10 on its own thread,
                                          # racing the next turn for the scripted provider
                                          + "auxiliary:\n  background_review:\n    enabled: false\n")
        # As long as the name `main` gives a kept picture (`upload_` + 8 random characters + `.png`), which the
        # rewrite does not rename: the turn quoting its path then has the same length on both sides, and the
        # summarizer's focus hint cuts it at 260 characters at the same place (with a 19-character temp dir the
        # cut fell inside main's longer name and after ours).
        picture = root / "upload_redpixel.png"
        if picture_at and not picture.exists():
            from PIL import Image

            Image.new("RGB", (4, 3), (200, 10, 10)).save(picture)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = dict(os.environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(work), TZ="UTC")
        session_id = ""
        for i in range(1, turns + 1):
            prompt = f"Turn {i}: read f{i}.txt and tell me what you see."
            if side == "main":
                argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN), "chat", *(["--resume", session_id] if session_id
                                                                         else []), "-q", prompt,
                        *(["--image", str(picture)] if i == picture_at else [])]
                subprocess.run(argv, env=env, cwd=work, capture_output=True, text=True, timeout=600,
                               stdin=subprocess.DEVNULL, check=True)
                session_id = session_id or sqlite3.connect(home / "state.db").execute(
                    "SELECT id FROM sessions ORDER BY started_at LIMIT 1").fetchone()[0]
            else:
                options = SessionOptions(source="cli", platform="cli")
                session = (Session.resume(Home.at(home), session_id, environ=env, options=options) if session_id
                           else Session.open(Home.at(home), environ=env, cwd=work, options=options))
                with session:
                    session.run_turn(prompt, images=[picture] if i == picture_at else ())
                    session_id = session.id
    finally:
        server.shutdown()
        server.server_close()
    return normalized(log, home, work)


_STAMP = re.compile(r"\d{8}T\d{6}Z")
_ARCHIVE_LIST = re.compile(r"(?:\n- \$HOME/cache/pruned/\$SID_\d{8}T\d{6}Z_[\w.-]+\.json(?=\n|$))+")


def _archive_order(match: re.Match[str]) -> str:
    # Main stamps each file, so a batch can straddle a second. Both lists
    # must be ordered by their real paths before comparing without the clock.
    paths = match.group().splitlines()[1:]
    assert paths == sorted(paths)
    return "".join("\n" + path for path in sorted(_STAMP.sub("$STAMP", path) for path in paths))


def test_archive_comparison_preserves_membership_and_checks_original_order() -> None:
    first = "\n- $HOME/cache/pruned/$SID_20261212T042748Z_terminal_bbbbbbbb.json"
    second = "\n- $HOME/cache/pruned/$SID_20261212T042749Z_terminal_aaaaaaaa.json"
    same_second = second.replace("49Z", "48Z") + first
    expected = _ARCHIVE_LIST.sub(_archive_order, same_second)
    assert _ARCHIVE_LIST.sub(_archive_order, first + second) == expected
    assert _ARCHIVE_LIST.sub(_archive_order, first) != expected
    assert _ARCHIVE_LIST.sub(_archive_order, first + first + second) != expected
    with pytest.raises(AssertionError):
        _ARCHIVE_LIST.sub(_archive_order, second + first)


def _display_home(home: Path) -> str:
    resolved = home.resolve()
    return "~/" + resolved.relative_to(Path.home()).as_posix() if resolved.is_relative_to(Path.home()) else str(home)


def normalized(log: Path, home: Path, work: Path) -> list[dict]:
    shown = _display_home(home)

    def clean(text: str) -> str:
        # The anchor index quotes archive paths without their leading `~/` (or `/`, outside the user's home).
        for raw, token in ((shown, "$HOME"), (str(home.resolve()), "$HOME"), (str(home), "$HOME"),
                           (shown.removeprefix("~/"), "$HOME"), (str(home.resolve()).lstrip("/"), "$HOME"),
                           (str(work.resolve()), "$WORK"), (str(work), "$WORK")):
            text = text.replace(raw, token)
        text = re.sub(r"local-[0-9a-f]{64}|\d{8}_\d{6}_[0-9a-f]{6}", "$SID", text)
        # `main` names a kept picture `upload_<random>.<ext>`, the rewrite keeps the file's own name.
        text = re.sub(r"(native-inputs/[0-9a-f]{64}/)[^\]\s/\"]+", r"\1$NAME", text)
        text = _ARCHIVE_LIST.sub(_archive_order, text)
        return re.sub(r"\d{4}-\d{2}-\d{2}", "$DATE", _STAMP.sub("$STAMP", text))

    def tree(node: object) -> object:
        if isinstance(node, str):
            return clean(node)
        if isinstance(node, list):
            return [tree(item) for item in node]
        if isinstance(node, dict):
            return {key: tree(value) for key, value in node.items()}
        return node

    records = [json.loads(line) for line in log.read_text().split("\n") if line]
    return [cast(dict, tree(r["body"])) for r in records if r["path"].endswith("/chat/completions")]


def comparable(bodies: list[dict]) -> list[dict]:
    """The agent's requests without their system row and tools[], after checking that both stay the
    bytes of the first request; the summarizer's requests whole."""
    agent = [b for b in bodies if b.get("tools")]
    assert all(b["tools"] == agent[0]["tools"] and b["messages"][0] == agent[0]["messages"][0] for b in agent)
    return [{**b, "tools": None, "messages": b["messages"][1:]} if b.get("tools") else b for b in bodies]


def _diff(ours: dict, theirs: dict) -> str:
    """The lines that differ, ours against main's (a shuffled run once failed with only the first 200 characters)."""
    lines = [json.dumps(side, indent=1, sort_keys=True, ensure_ascii=False).splitlines() for side in (ours, theirs)]
    return "\n".join(difflib.unified_diff(lines[1], lines[0], "main", "ours", n=1, lineterm=""))[:20_000]


@pytest.mark.parametrize(("turns", "summary", "summarizer_calls", "overflow_at", "shape"), [
    pytest.param(10, SUMMARY, 1, 0, {}, id="first-compaction"),
    pytest.param(15, SUMMARY, 2, 0, {}, id="second-compaction"),
    pytest.param(9, "", 1, 0, {}, id="empty-summary"),
    pytest.param(6, SUMMARY, 1, 5, {}, id="overflow"),
    pytest.param(12, SUMMARY, 1, 0, {"rounds": 4, "lines": 70, "window": 100_000}, id="sampled-input"),
    pytest.param(10, SUMMARY, 1, 0, {"picture_at": 8}, id="picture-on-the-compacting-turn"),
])
def test_compaction_sends_mains_requests(tmp_path: Path, turns: int, summary: str, summarizer_calls: int,
                                         overflow_at: int, shape: dict) -> None:
    theirs = comparable(converse("main", tmp_path, turns, summary, overflow_at, **shape))
    ours = comparable(converse("ours", tmp_path, turns, summary, overflow_at, **shape))
    assert sum(1 for b in theirs if "tools" not in b) == summarizer_calls
    assert len(ours) == len(theirs)
    for n, (mine, main) in enumerate(zip(ours, theirs, strict=True), start=1):
        assert mine == as_intended(main), f"request {n} differs:\n{_diff(mine, as_intended(main))}"
    if shape.get("rounds"):  # the case is about the summarizer's input: it must have been sampled
        assert any("chars elided — recover via session_search" in str(b["messages"]) for b in theirs
                   if "tools" not in b)


MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
TODAY = "2026-01-02"


def compressed_by_main(root: Path, cases: list[dict], window: int, summary: str,
                       trigger: int | None = None, *, archive_step: int = 0) -> list[dict]:
    """Each case's rows through `main`'s compressor: `{"requests": [...], "rows": [...]}`."""
    home = root / "main" / "home"
    home.mkdir(parents=True)
    spec = root / "main" / "spec.json"
    spec.write_text(json.dumps({"checkout": str(CHECKOUT), "home": str(home), "context_length": window,
                                "threshold_tokens": trigger, "archive_step": archive_step,
                                "session_id": "sid-rows", "today": TODAY, "summary": summary, "cases": cases}))
    env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(root / "main"), TZ="UTC")
    done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), str(Path(__file__).with_name("main_compressor.py")),
                           str(spec)], env=env, capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return rows_normalized(json.loads(done.stdout.strip().splitlines()[-1]), home)


def compressed_by_us(root: Path, cases: list[dict], window: int, summary: str,
                     trigger: int | None = None, *, archive_step: int = 0) -> list[dict]:
    home = root / "ours" / "home"
    home.mkdir(parents=True)
    shown = _display_home(home)
    policy = CompactionPolicy.from_config(Config({"model": {"context_length": window},
                                                  "compression": {"threshold_tokens": trigger}}))
    out = []
    for case in cases:
        sent: list[list[dict]] = []
        summarize = recorder(sent, summary, case.get("fail"))
        rows = [ours_shaped(row) for row in case["rows"]]
        split = partial.boundary(rows, case["keep"]) if case.get("keep") is not None else 0
        head, tail = (rows[:split], rows[split:]) if split else (rows, [])
        with patch.object(stubs, "time", archive_clock(archive_step)):
            result = compact(read(head), policy, Place(home, shown, session_id("sid-rows"), TODAY), summarize,
                             focus=case.get("focus"))
        if tail and result.rows:
            result = replace(result, rows=partial.rejoin(result.rows, read(tail)))
        kept = ("role", "content", "tool_calls", "tool_call_id")
        out.append({"requests": sent, "rows": [{k: r[k] for k in kept if k in r} for r in
                                                       (rows_of(result.rows) if result.rows else rows)]})
    return rows_normalized(out, home)


def recorder(sent: list[list[dict]], summary: str, fail: str | None = None):
    def summarize(messages: tuple[dict, ...]) -> str:
        sent.append([dict(m) for m in messages])
        if fail:
            raise SummaryFailed(fail, terminal=False, cooldown=60.0)
        return summary

    return summarize


MAIN_ONLY = ("name", "tool_name", "call_id", "response_item_id")


def ours_shaped(row: dict) -> dict:
    """A row as the rewrite holds it: a tool row names no tool (the call it answers does), a call
    carries only its id (`main` adds the Responses ids beside it)."""
    shaped = {k: v for k, v in row.items() if k not in MAIN_ONLY}
    if row.get("api_content"):
        shaped["content"] = shaped.pop("api_content")  # recalled context is charged and sent with the user row
    if row.get("tool_calls"):
        shaped["tool_calls"] = [{k: v for k, v in call.items() if k not in MAIN_ONLY} for call in row["tool_calls"]]
    return shaped


def main_call(call_id: str, name: str, arguments: dict) -> dict:
    return {"id": call_id, "call_id": call_id, "response_item_id": "fc_" + call_id.removeprefix("call_"),
            "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


def rows_normalized(found: list[dict], home: Path) -> list[dict]:
    """Remove only the test directories. Keep timestamps and collision suffixes intact."""
    for case in found:
        case["rows"] = [ours_shaped(row) for row in case["rows"]]
    shown = _display_home(home)

    def tree(node: object) -> object:
        if isinstance(node, str):
            for raw in (shown, str(home.resolve()), shown.removeprefix("~/"), str(home.resolve()).lstrip("/")):
                node = node.replace(raw, "$HOME")
            return node
        if isinstance(node, list):
            return [tree(item) for item in node]
        if isinstance(node, dict):
            return {key: tree(value) for key, value in sorted(node.items())}
        return node

    return cast(list[dict], tree(found))


def _archives(home: Path) -> dict[str, tuple[int, str]]:
    """A second archive of a screenshot can point to the first. Replace only that home prefix."""
    folder = home / "cache" / "pruned"
    if not folder.exists():
        return {}
    shown = _display_home(home)
    prefix = f"full result: {shown}/cache/pruned/".encode()
    pointer = re.compile(re.escape(prefix) + rb"(sid-rows_[\w.-]+\.(?:json|txt))")
    entries = {}
    for path in folder.iterdir():
        raw = path.read_bytes()
        for match in pointer.finditer(raw):
            target = folder / match[1].decode()
            assert target != path and target.is_file()
        data = pointer.sub(rb"full result: $HOME/cache/pruned/\1", raw)
        entries[path.name] = len(raw), hashlib.sha256(data).hexdigest()
    return entries


def test_archive_files_detect_missing_duplicates_and_same_size_substitutions(tmp_path: Path) -> None:
    folder = tmp_path / "cache" / "pruned"
    folder.mkdir(parents=True)
    first = folder / "sid-rows_20261212T042748Z_terminal_aaaaaaaa.txt"
    second = folder / "sid-rows_20261212T042748Z_terminal_aaaaaaaa_1.txt"
    first.write_bytes(b"first")
    one = _archives(tmp_path)
    second.write_bytes(b"first")
    pair = _archives(tmp_path)
    assert pair == {first.name: one[first.name], second.name: one[first.name]}
    assert one != pair
    second.write_bytes(b"other")
    assert _archives(tmp_path) != pair


def terminal_turn(i: int, rng: random.Random, lines: int) -> list[dict]:
    """One turn as `main` holds it in memory (its tool rows name their tool)."""
    output = "\n".join(" ".join(rng.choice(WORDS) for _ in range(10)) for _ in range(lines))
    return [{"role": "user", "content": f"Turn {i}: read f{i}.txt"},
            {"role": "assistant", "content": "",
             "tool_calls": [main_call(f"call_{i}", "terminal", {"command": f"cat f{i}.txt"})]},
            {"role": "tool", "tool_call_id": f"call_{i}", "name": "terminal", "tool_name": "terminal",
             "content": json.dumps({"output": output, "exit_code": 0, "error": None})},
            {"role": "assistant", "content": f"Turn {i}: done."}]


def sampled_rows() -> list[dict]:
    """120 turns of terminal reads (most results short enough to go whole), and one turn whose call
    row lists twenty long-argument calls: its record is longer than a sampled run's share, so it is
    cut and sent as text."""
    rng = random.Random(1)
    rows = [row for i in range(120) for row in terminal_turn(i, rng, rng.randint(10, 80))]
    calls = [main_call(f"call_wide_{k}", "write_file", {"path": f"out{k}.txt", "content": "x" * 1_400})
             for k in range(20)]
    wide = [{"role": "user", "content": "Write twenty files."},
            {"role": "assistant", "content": "", "tool_calls": calls},
            *({"role": "tool", "tool_call_id": c["id"], "name": "write_file", "tool_name": "write_file",
               "content": json.dumps({"bytes_written": 1400})} for c in calls),
            {"role": "assistant", "content": "Wrote them."}]
    return rows[:40] + wide + rows[40:]


def previous_over_cap() -> list[dict]:
    """A summary row over the cap ahead of new turns: the update request bounds it to 160,000."""
    rng = random.Random(2)
    body = "## Goal\n" + "\n".join(f"- step {n}: " + " ".join(rng.choice(WORDS) for _ in range(12))
                                    for n in range(3_000))
    frame = texts()["frame"]  # `main`'s own carrier (a row stored before the envelope): both must recognise it
    carrier = {"role": "user", "content": f"{frame['historical_prefixes'][0]}\n{body}\n\n{frame['legacy']['end']}"}
    return [carrier, *(row for i in range(12) for row in terminal_turn(i, rng, 60))]




def skill_round(tag: str, name: str, steps: int) -> list[dict]:
    """A `skill_view` call and its body, as `main` holds them."""
    body = f"# {name}\n" + "".join(f"{n}. Step {n} of the {name} procedure: check, then act.\n" for n in range(steps))
    call = main_call(f"call_{tag}", "skill_view", {"name": name})
    return [{"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": f"call_{tag}", "name": "skill_view", "tool_name": "skill_view",
             "content": json.dumps({"success": True, "name": name, "content": body})}]


def invoked(name: str, instruction: str) -> dict:
    """The user row a `/name instruction` turn expands to (`main`'s `build_skill_invocation_message`)."""
    return {"role": "user", "content": (
        f'[IMPORTANT: The user has invoked the "{name}" skill, indicating they want you to follow its '
        f"instructions. The full skill content is loaded below.]\n\n# {name}\nReview every changed file.\n\n"
        f"The user has provided the following instruction alongside the skill invocation: {instruction}")}


def skills_lost() -> list[dict]:
    """A skill loaded first (the kept head: its body is stubbed with a reload marker), one loaded and
    one `/skill` turn inside the summarized window (re-stated in the summary), then plain turns."""
    rng = random.Random(3)
    return [{"role": "user", "content": "Load the deploy skill, then work."}, *skill_round("s0", "deploy", 60),
            {"role": "assistant", "content": "Loaded deploy."},
            invoked("review", "check PR #4521 on branch feat/skills-compaction"),
            {"role": "assistant", "content": "Reviewed."},
            *(row for i in range(4) for row in terminal_turn(i, rng, 200)),
            {"role": "user", "content": "Load lint."}, *skill_round("s1", "lint", 40),
            {"role": "assistant", "content": "Loaded lint."},
            *(row for i in range(4, 12) for row in terminal_turn(i, rng, 200))]


def skills_protected() -> list[dict]:
    """A skill loaded among the newest ten rows but before the prune boundary keeps its body, and so
    does one a kept user row names; others are stubbed."""
    rng = random.Random(4)
    return [{"role": "user", "content": "Load the deploy skill, then work."}, *skill_round("s0", "deploy", 60),
            {"role": "assistant", "content": "Loaded deploy."},
            *(row for i in range(10) for row in terminal_turn(i, rng, 200)),
            {"role": "user", "content": "Load lint."}, *skill_round("s1", "lint", 120),
            {"role": "assistant", "content": "Loaded lint."},
            *(row for i in range(10, 12) for row in terminal_turn(i, rng, 300)),
            {"role": "user", "content": "Now deploy it the way the deploy skill says."}]


def skills_stale_tail() -> list[dict]:
    """A kept turn of eight rounds: the oldest, a `skill_view`, is past the newest six and is demoted
    with its reload marker."""
    rng = random.Random(5)
    rounds = [row for k in range(7) for row in terminal_turn(100 + k, rng, 25)[1:3]]
    return [*(row for i in range(12) for row in terminal_turn(i, rng, 200)),
            {"role": "user", "content": "Run the checks."}, *skill_round("s2", "checks", 40), *rounds,
            {"role": "assistant", "content": "All checks ran."}]


def skills_stranded() -> list[dict]:
    """An earlier summary merged into `lint`'s `skill_view` call row: compacting again summarizes that
    row away, and `lint`'s result leaves with it (its call is gone)."""
    frame, old = texts()["frame"], texts()["frame"]["legacy"]   # `main`'s merged carrier, stored before the envelope
    carrier = (f"{old['prior_header']}\n\n\n{old['delimiter']}\n\n{frame['historical_prefixes'][0]}\n## Goal\n"
               f"Keep working.\n\n{old['end']}")
    lint = skill_round("s3", "lint", 1)
    return [*terminal_turn(0, random.Random(6), 200),
            {"role": "user", "content": "turn 1: go on"}, {**lint[0], "content": carrier}, lint[1],
            {"role": "assistant", "content": "turn 1 done"}, {"role": "user", "content": "turn 2: go on"},
            {"role": "assistant", "content": "turn 2 done"}]


def test_a_stranded_skill_keeps_its_marker(tmp_path: Path) -> None:
    """Intended difference (`contracts/intended/REASONS.md`, ghost skill): `main` names only skills
    whose calls are among the summarized rows, so `lint` leaves without a marker; the rewrite re-states
    it (and so states the skill rule). Everything else is `main`'s."""
    cases = [{"rows": skills_stranded()}]
    (main,) = compressed_by_main(tmp_path, cases, 64_000, SUMMARY, trigger=6_000)
    (mine,) = compressed_by_us(tmp_path, cases, 64_000, SUMMARY, trigger=6_000)
    lint = "[SKILL_PRUNED: content lost in compression; reload with skill_view(name='lint')]"
    assert lint not in json.dumps(main, ensure_ascii=False)
    assert mine["requests"] == as_intended(main["requests"])
    summary = mine["rows"][0]["content"]
    added = (f"\n\n## Pruned Skills\n{lint}", f"\n\n{texts()['skills']['rule']}")
    assert all(text in summary for text in added)
    for text in added:
        summary = summary.replace(text, "")
    assert [{**mine["rows"][0], "content": summary}, *mine["rows"][1:]] == as_intended(main["rows"])


def picture(seed: int, size: int) -> dict:
    """An `image_url` part whose data URL is *size* characters long (its bytes never count as text)."""
    data = "".join(random.Random(seed).choices("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
                                               k=size))
    return {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}}


def screenshot_round(tag: str, seed: int, size: int) -> list[dict]:
    """A tool call whose result carries a picture (a screenshot tool's shape)."""
    call = main_call(f"call_{tag}", "browser_vision", {"question": "what is on screen"})
    return [{"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": f"call_{tag}", "name": "browser_vision", "tool_name": "browser_vision",
             "content": [{"type": "text", "text": f"Screenshot {tag} taken."}, picture(seed, size)]}]


def pictures_through() -> list[dict]:
    """Two user turns that attached pictures (the older loses them), five screenshot results (the
    newest three keep theirs through the prune, then only the newest), plain turns between, and a
    40 KB picture on the newest request that must cost 1,500 tokens in the tail walk, not 10,000."""
    rng = random.Random(7)
    def asked(text: str, seed: int, size: int) -> dict:
        return {"role": "user", "content": [{"type": "text", "text": text}, picture(seed, size)]}

    return [asked("What is this chart?", 1, 30_000), {"role": "assistant", "content": "A bar chart."},
            *(row for i in range(5) for row in terminal_turn(i, rng, 200)),
            {"role": "user", "content": "Look at the page."},
            *(row for k in range(5) for row in screenshot_round(f"v{k}", 10 + k, 8_000)),
            {"role": "assistant", "content": "Seen all five."},
            *(row for i in range(5, 9) for row in terminal_turn(i, rng, 120)),
            asked("And this one?", 2, 40_000), {"role": "assistant", "content": "A pie chart."}]


@pytest.mark.parametrize(("writer", "side"), [(compressed_by_main, "main"), (compressed_by_us, "ours")])
def test_archive_rollover_keeps_every_original_reachable(tmp_path: Path, writer, side: str) -> None:
    """Main reads UTC for each file, the rewrite once per compaction. Repeated calls must keep
    both the original and the later archive of its stub whichever naming scheme is used."""
    (result,) = writer(tmp_path, [{"rows": pictures_through()}], 64_000, SUMMARY, archive_step=1)
    folder = tmp_path / side / "home" / "cache" / "pruned"
    listed = re.findall(r"\$HOME/cache/pruned/(sid-rows_[\w.-]+\.json)", json.dumps(result["rows"]))
    assert len(listed) == 9
    assert listed == sorted(listed)
    originals = []
    for name in listed:
        archived = folder / name
        assert archived.is_file()
        if "_browser_vision_" in name:
            pointer = json.loads(archived.read_bytes())[-1]["text"]
            original = Path(pointer.removeprefix("full result: ")).expanduser()
            assert original.parent.resolve() == folder.resolve()
            originals.append(original)
    assert sorted(listed + [p.name for p in originals]) == sorted(p.name for p in folder.iterdir())
    assert sorted(p.read_bytes() for p in originals) == sorted(
        json.dumps(screenshot_round(f"v{k}", 10 + k, 8_000)[1]["content"]).encode() for k in range(4)
    )
    stamps = set()
    for path in folder.iterdir():
        stamp = _STAMP.search(path.name)
        assert stamp is not None
        stamps.add(stamp[0])
    assert len(stamps) == (13 if side == "main" else 1)


@pytest.mark.parametrize(("rows", "window", "sign", "fail"), [
    pytest.param(sampled_rows, 400_000, "chars elided — recover via session_search", None, id="sampled-runs"),
    pytest.param(previous_over_cap, 64_000, "[summary input truncated: omitted", None,
                 id="previous-summary-over-cap"),
    pytest.param(skills_lost, 64_000, "## Skill Safety Rule", None, id="skills-lost"),
    pytest.param(skills_lost, 64_000, "## Skill Safety Rule", "the summary backend exploded", id="skills-fallback"),
    pytest.param(skills_protected, 64_000, "Step 119 of the lint procedure", None, id="skills-protected"),
    pytest.param(skills_stale_tail, 64_000, "[SKILL_PRUNED: content lost in compression; reload with "
                 "skill_view(name='checks')]", None, id="skills-stale-tail"),
    pytest.param(pictures_through, 64_000, "[Attached image — stripped after compression]", None, id="pictures"),
])
def test_compressor_matches_main_on_rows(tmp_path: Path, rows, window: int, sign: str, fail: str | None) -> None:
    """*sign*: what the case is about shows in `main`'s request or rows."""
    cases = [{"rows": rows(), "fail": fail}]
    theirs = compressed_by_main(tmp_path, cases, window, SUMMARY)
    ours = compressed_by_us(tmp_path, cases, window, SUMMARY)
    assert _archives(tmp_path / "ours" / "home") == _archives(tmp_path / "main" / "home")
    for mine, main in zip(ours, theirs, strict=True):
        assert len(mine["requests"]) == len(main["requests"]) == 1
        assert sign in json.dumps(main, ensure_ascii=False)
        assert mine["requests"] == as_intended(main["requests"])
        assert mine["rows"] == as_intended(main["rows"])


@pytest.mark.parametrize("keep", [1, 2, 7, 100])
def test_compress_here_summarizes_up_to_the_last_exchanges_as_main_does(tmp_path: Path, keep: int) -> None:
    """`/compress here [N]` (`main`'s `compress_now`: split before the last N user rows, compress the head,
    rejoin the verbatim tail): the summarizer's request and the rows equal `main`'s. 100 keeps every exchange
    of these 30 turns, so both fall back to compacting the whole conversation."""
    rng = random.Random(9)
    # the replies as `main` holds them in a session (`reasoning`, `finish_reason`), so the head's summary budget,
    # which these 30 turns keep under its cap once split, prices the same rows
    rows = [{**row, "reasoning": None, "finish_reason": "tool_calls" if row.get("tool_calls") else "stop"}
            if row["role"] == "assistant" else row for i in range(30) for row in terminal_turn(i, rng, 60)]
    cases = [{"rows": rows, "keep": keep}]
    theirs = compressed_by_main(tmp_path, cases, 64_000, SUMMARY)
    ours = compressed_by_us(tmp_path, cases, 64_000, SUMMARY)
    for mine, main in zip(ours, theirs, strict=True):
        assert len(main["requests"]) == 1
        assert mine["requests"] == as_intended(main["requests"])
        assert mine["rows"] == as_intended(main["rows"])
        if keep < 30:   # the last *keep* exchanges are the verbatim tail
            users = [i for i, row in enumerate(main["rows"]) if row["role"] == "user"]
            kept = main["rows"][users[-keep]:]
            sent = ("role", "content", "tool_calls", "tool_call_id")
            assert kept == [{k: v for k, v in ours_shaped(row).items() if k in sent} for row in rows[-len(kept):]]
