"""A reply's tool call ids are settled as `main` settles them (agent/message_sanitization.py: uniquify against the
conversation's ids, the provider-minted batch normalised, uniquify again, a blank id from name, arguments and
position; agent/turn_tool_validation.py runs that order). Both builds settle the same generated replies: ids
reused within a reply and across replies (llama.cpp's constant `call_0`, 0b8fd04bea), blank ids, `chatcmpl-tool-`
batches, ids with stray spaces."""

import json
import os
import random
import subprocess
from pathlib import Path

from main_tree import launcher, requires_main, venv

from hermes.agent.call_ids import settle
from hermes.model import ToolCall

pytestmark = requires_main

_MAIN = r'''
import json, sys
from agent.message_sanitization import deterministic_call_id, normalize_provider_tool_call_ids, uniquify_tool_call_ids
out = []
for taken, calls in json.load(sys.stdin):
    tcs = [{"id": c["id"], "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]
    uniquify_tool_call_ids(tcs, taken=taken)
    normalize_provider_tool_call_ids(tcs)
    uniquify_tool_call_ids(tcs, taken=taken)
    out.append([(tc["id"].strip() if isinstance(tc["id"], str) and tc["id"].strip() else
                 deterministic_call_id(tc["function"]["name"], tc["function"]["arguments"], i))
                for i, tc in enumerate(tcs)])
print(json.dumps(out))
'''

_IDS = ["call_0", "call_0", "call_1", "", " ", "call_0_d2", "chatcmpl-tool-a", "chatcmpl-tool-b", "chatcmpl-tool-a",
        " call_2 ", "toolu_01", "call_9e0d1c2b3a4f"]


def _cases(n: int) -> list[tuple[list[str], list[dict[str, str]]]]:
    rng = random.Random(4242)
    cases = []
    for _ in range(n):
        taken = rng.sample([i for i in _IDS if i.strip()], rng.randint(0, 4))
        calls = [{"id": rng.choice(_IDS), "name": rng.choice(["terminal", "read_file"]),
                  "arguments": rng.choice(['{"command": "ls"}', "{}", '{"path": "a"}'])}
                 for _ in range(rng.randint(1, 5))]
        cases.append(([t.strip() for t in taken], calls))
    return cases


def test_both_builds_settle_the_same_ids(tmp_path: Path) -> None:
    cases = [([], [{"id": "call_0", "name": "terminal", "arguments": "{}"},
                   {"id": "call_0", "name": "terminal", "arguments": "{}"}]),
             (["call_0"], [{"id": "call_0", "name": "read_file", "arguments": "{}"}]),
             ([], [{"id": "", "name": "terminal", "arguments": "{}"}] * 2),
             *_cases(400)]
    env = {**os.environ, "BENCH_HOME": str(tmp_path / "home")}
    out = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", _MAIN], input=json.dumps(cases),
                         capture_output=True, text=True, env=env, timeout=300, check=True)
    theirs = json.loads(out.stdout.splitlines()[-1])
    ours = [[c.id for c in settle([ToolCall(c["id"], c["name"], c["arguments"]) for c in calls], taken)]
            for taken, calls in cases]
    assert [(case, a, b) for case, a, b in zip(cases, ours, theirs, strict=True) if a != b] == []
    assert all(len(set(ids)) == len(ids) for ids in ours)
