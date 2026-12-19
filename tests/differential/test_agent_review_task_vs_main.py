"""`/review` briefs an independent reviewer as `main` does (agent/review_engine.py): the last ten user and assistant
messages with text (each cut at 12,000 characters, multimodal parts joined, tool rows left out), the skills the
conversation ran under (launch-preloaded first, then whole-skill `skill_view` loads, eight at most), the person's
focus, main's reviewer goal and closing lines; the dispatch note is main's. Compared with main's own functions."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

from hermes.agent.delegation import review

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN = """
import json, sys
sys.path.insert(0, sys.argv[1])
from agent import review_engine as r
cases = json.loads(sys.stdin.read())
out = []
for case in cases:
    class Parent:
        ephemeral_system_prompt = case["preloaded"]
    snap = r.snapshot_recent_messages(case["messages"])
    skills = r.collect_parent_loaded_skills(Parent(), case["messages"])
    out.append({"snapshot": snap, "skills": skills, "task": list(r.build_review_task(snap, case["prompt"], skills)),
                "notes": [r.format_dispatch_note({"status": "dispatched"}, case["prompt"])]})
print(json.dumps(out))
"""


def _call(name: str, args: dict, ident: str) -> dict:
    return {"id": ident, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


LONG = "x" * 13_000
CASES = [
    {"preloaded": "", "prompt": "", "messages": [{"role": "user", "content": "Please fix the parser."},
                                                 {"role": "assistant", "content": "Done: see parse.py."}]},
    {"preloaded": 'The user launched this CLI session with the "pr-review" skill preloaded.',
     "prompt": "  focus on   the error handling  ",
     "messages": [{"role": "system", "content": "sys"},
                  {"role": "user", "content": [{"type": "text", "text": "Look at this"}, {"type": "image_url"}]},
                  {"role": "assistant", "content": "", "tool_calls": [
                      _call("skill_view", {"name": "python-style"}, "a"),
                      _call("skill_view", {"name": "python-style", "file_path": "ref.md"}, "b"),
                      _call("skill_view", {"name": "pr-review"}, "c"), _call("terminal", {"command": "ls"}, "d")]},
                  {"role": "tool", "content": "ok", "tool_call_id": "a"},
                  {"role": "assistant", "content": LONG}]},
    {"preloaded": 'with the "a" skill\n preloaded; with the "" skill preloaded; with the "b" skillpreloaded; '
                  'with the "c" skill  preloaded and with the "d"', "prompt": "", "messages": [
        {"role": "user", "content": "hi"}]},
    {"preloaded": "", "prompt": "a" * 120, "messages": [
        {"role": "user" if n % 2 == 0 else "assistant", "content": f"message {n}"} for n in range(14)]},
]


def test_the_review_briefing_is_mains(tmp_path: Path) -> None:
    script = tmp_path / "main_review.py"
    script.write_text(MAIN)
    done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT)],
                          input=json.dumps(CASES), env=dict(os.environ, BENCH_HOME=str(tmp_path)),
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    for case, theirs in zip(CASES, json.loads(done.stdout.strip().splitlines()[-1]), strict=True):
        snap = review.snapshot(case["messages"])
        skills = review.loaded_skills(case["preloaded"], case["messages"])
        assert [{"role": role, "text": text} for role, text in snap] == theirs["snapshot"]
        assert skills == theirs["skills"]
        assert list(review.briefing(snap, case["prompt"], skills)) == theirs["task"]
        assert theirs["notes"] == [review.DISPATCHED]
