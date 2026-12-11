"""`hermes -z` against `main` (`hermes_cli/oneshot.py`): the same scripted conversation through both
prints the same text, exits with the same code, and writes the same `--usage-file` report (the
session id masked: `main` names a one-shot session `local-<sha256>`); `--checkpoints` snapshots the
working directory before the first write, as `main` does. The iteration cap's short reply carries
`main`'s turn-completion explainer and exits 2 (the turn did not complete). An edit that failed for
good is named under the reply (`main`'s file-mutation verifier)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from tests.differential import oneshot
from tests.differential.intended import as_intended

from hermes.agent.checkpoints import CheckpointStore
from hermes.core.home import Home

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

READ = {"tool_calls": [{"name": "read_file", "arguments": {"path": "a.txt"}}]}
STALE = {"tool_calls": [{"name": "write_file", "arguments": {"path": "a.txt", "content": "y\n"}}]}
MISS = {"tool_calls": [{"name": "patch", "arguments": {"path": "b.txt", "old_string": "zzz", "new_string": "q"}}]}
HIT = {"tool_calls": [{"name": "patch", "arguments": {"path": "b.txt", "old_string": "bee", "new_string": "q"}}]}
BOTH = {"tool_calls": [MISS["tool_calls"][0], STALE["tool_calls"][0]]}
CASES = {
    "answer": ([{"text": "hello there"}], ""),
    "tool": ([READ, {"text": "read it"}], ""),
    "rejected": ([{"status": 400, "error": "bad request: nope"}], ""),
    "cap_fragment": ([READ, {"text": "summary"}], "agent:\n  max_turns: 1\n"),
    "cap_sentence": ([READ, {"text": "I read a.txt and it holds x."}], "agent:\n  max_turns: 1\n"),
    "cap_explainer_off": ([READ, {"text": "summary"}],
                          "agent:\n  max_turns: 1\ndisplay:\n  turn_completion_explainer: false\n"),
    "edit_refused": ([STALE, {"text": "I updated a.txt as asked."}], ""),
    "edit_missed": ([MISS, {"text": "Patched b.txt."}], ""),
    "edit_fixed_later": ([MISS, HIT, {"text": "Patched b.txt."}], ""),
    "edits_both_failed": ([BOTH, {"text": "ok"}], ""),
    "edit_verifier_off": ([MISS, {"text": "Patched b.txt."}], "display:\n  file_mutation_verifier: false\n"),
}


def prepare(work: Path) -> None:
    (work / "a.txt").write_text("x\n")
    (work / "b.txt").write_text("bee\n")


def report(root: Path, side: str) -> dict:
    path = root / side / "out" / "usage.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    if data.get("session_id"):
        data["session_id"] = "$SESSION"
    return data


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_one_shot_prints_exits_and_reports_usage_as_main(tmp_path: Path, case: str) -> None:
    steps, config = CASES[case]
    args = ("--usage-file", "$HOME_DIR/../out/usage.json")
    main = oneshot.invoke("main", tmp_path, "go", steps, config, prepare, args)
    ours = oneshot.invoke("ours", tmp_path, "go", steps, config, prepare, args)
    assert ours[0] == main[0], (ours[1], main[1])
    assert ours[1] == main[1]
    assert [r["messages"][1:] for r in ours[2]] == as_intended([r["messages"][1:] for r in main[2]])
    assert report(tmp_path, "ours") == report(tmp_path, "main")


def test_checkpoints_snapshot_before_the_first_write_as_main(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "write_file", "arguments": {"path": "n.txt", "content": "en\n"}}]},
             {"tool_calls": [{"name": "write_file", "arguments": {"path": "c/d.txt", "content": "dee\n"}}]},
             {"text": "done"}]
    taken = {}
    for side in ("main", "ours"):
        code, out, _ = oneshot.invoke(side, tmp_path, "write", steps, "", prepare, ("--checkpoints",))
        assert (code, out) == (0, "done\n")
        work = tmp_path / side / "work"
        listed = CheckpointStore.of(Home.at(tmp_path / side / "home"), os.environ).checkpoints(work)
        taken[side] = [c.reason for c in listed]
    assert taken["ours"] == taken["main"]
    assert taken["main"]  # main took one: the comparison is not of two empty lists
