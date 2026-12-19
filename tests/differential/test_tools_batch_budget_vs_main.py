"""How much tool output one batch of calls may send, judged by `main`'s budget (`tools/results.py`).

- The room itself: `Budget.for_window` against `main`'s `budget_for_context_window` over context windows from
  none to 2M tokens (one result: 15% of the window at 4 characters a token, floor 8K, cap 100K; one batch: 30%,
  floor 16K, cap 200K).
- A parallel batch: three read_file results of about 89K characters each (267K) in one assistant turn. `main`
  saves the largest to a file until the batch fits its 200K turn budget (one saved); with a 128K-token window
  the batch room is 153.6K (two saved). The follow-up request must carry `main`'s tool messages.
- One result on a 100K-token model: a 67.5K-character terminal output is over its 60K room.
- A sequential batch (terminal is not parallel-safe): four 67.5K-character outputs with a 128K-token window.
  The batch fits on both sides; `main` saves the largest first, this build saves each result that would not fit
  as it arrives, because an earlier result was already answered and shown (contracts/intended/REASONS.md).
"""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

from hermes.tools import Budget
from hermes.tools.registry.spillover import Limit

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

MAIN_PYTHON = oneshot.MAIN_BIN.parent / "python"
WINDOWS = [None, 0, 4_000, 8_192, 16_384, 32_768, 53_333, 65_536, 100_000, 128_000, 131_072, 166_666, 200_000,
           400_000, 1_000_000, 2_000_000]
PERSISTED = "<persisted-output>"
_TOO_LARGE = re.compile(r"^(This tool result was too large \([\d,]+ characters, [\d.]+ [KM]B\)\.)$", re.MULTILINE)


def _naming(limit: Limit, result: str) -> str:
    """`main`'s saved-result notice as this build words it (contracts/intended/REASONS.md, harness 6): the size line
    also names the room it went over."""
    return _TOO_LARGE.sub(lambda m: f"{m[1]} {limit.sentence()}", result, count=1)


def test_budget_equals_mains_for_every_window(tmp_path: Path) -> None:
    code = ("import json; from tools.results import budget_for_context_window as b; "
            f"print(json.dumps([[b(n).default_result_size, b(n).turn_budget] for n in {WINDOWS!r}]))")
    env = dict(os.environ, BENCH_HOME=str(tmp_path), BENCH_CWD=str(tmp_path), TZ="UTC")
    done = subprocess.run([str(oneshot.BSH), str(MAIN_PYTHON), "-c", code], env=env, capture_output=True,
                          text=True, timeout=300, check=True)
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    ours = [[Budget.for_window(n).per_result, Budget.for_window(n).per_batch] for n in WINDOWS]
    assert ours == theirs


def _files(work: Path) -> None:
    for i in range(3):
        (work / f"big{i}.txt").write_text("".join(f"{i}:{n:05d} " + "x" * 30 + "\n" for n in range(2000)))


def _results(root: Path, side: str, steps: list[dict], config: str) -> list[str]:
    _out, bodies = oneshot.run(side, root, "read them", steps, config=config, prepare=_files)
    last = [b for b in bodies if b.get("tools")][-1]
    return [m["content"] for m in last["messages"] if m["role"] == "tool"]


READS = [{"tool_calls": [{"name": "read_file", "arguments": {"path": f"big{i}.txt", "limit": 2000}}
                         for i in range(3)]}, {"text": "done"}]


@pytest.mark.parametrize(("config", "saved"), [("", 1), ("  context_length: 128000\n", 2)],
                         ids=["default-window", "128k-window"])
def test_a_parallel_batch_is_cut_to_mains_turn_budget(tmp_path: Path, config: str, saved: int) -> None:
    theirs = _results(tmp_path, "main", READS, config)
    ours = _results(tmp_path, "ours", READS, config)
    assert sum(r.startswith(PERSISTED) for r in theirs) == saved
    # read_file results have no cap of their own: each was saved for the batch's room.
    room = Limit(Budget.for_window(128_000 if config else None).per_batch, batch=True)
    assert ours == [_naming(room, r) for r in theirs]


def test_a_sequential_batch_fits_the_same_room(tmp_path: Path) -> None:
    calls = [{"name": "terminal", "arguments": {"command": f"yes {c} | head -c 45000"}} for c in "abcd"]
    steps = [{"tool_calls": calls}, {"text": "done"}]
    config = "  context_length: 128000\n"
    room = Budget.for_window(128_000).per_batch
    theirs = _results(tmp_path, "main", steps, config)
    ours = _results(tmp_path, "ours", steps, config)
    assert sum(map(len, theirs)) > room / 2 and sum(r.startswith(PERSISTED) for r in theirs) == 2
    assert sum(map(len, ours)) <= room
    # The same number saved, the same sizes kept whole; `main` saves the first two (the largest first, ties in
    # call order), this build the last two (each as it would overflow the room).
    assert [r.startswith(PERSISTED) for r in theirs] == [True, True, False, False]
    assert [r.startswith(PERSISTED) for r in ours] == [False, False, True, True]
    assert [len(r) for r in ours[:2]] == [len(r) for r in theirs[2:]]


def test_one_result_is_capped_to_a_share_of_a_small_window(tmp_path: Path) -> None:
    """A 67.5K-character terminal result on a 100K-token model: over its 60K room (15%), saved to a file."""
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "yes y | head -c 45000"}}]},
             {"text": "done"}]
    theirs = _results(tmp_path, "main", steps, "  context_length: 100000\n")
    ours = _results(tmp_path, "ours", steps, "  context_length: 100000\n")
    assert [r.startswith(PERSISTED) for r in theirs] == [True]
    assert ours == [_naming(Limit(Budget.for_window(100_000).per_result), r) for r in theirs]
