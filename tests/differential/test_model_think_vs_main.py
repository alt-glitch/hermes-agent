"""Reasoning a model writes inline in its reply is hidden as `main` hides it: the finished reply's visible text
(`strip_think_blocks`), the reasoning taken from it (`extract_reasoning`) and a stream fed in pieces
(`StreamingThinkScrubber`), compared with `main`'s own functions on texts drawn from the shapes its fix history
names (#17924 split tags, #89647 MiniMax inline reasoning, #101899 unclosed tool calls, #102303 stray argument
tags, CJK tag names, prose that mentions a tag, orphan closers). Before, the rewrite stored and streamed
`<think>...</think>` as the reply."""

import json
import os
import random
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

from hermes.model import think

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN = """
import json, sys
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
from agent.agent_runtime_helpers import extract_reasoning, strip_think_blocks
from agent.think_scrubber import StreamingThinkScrubber
out = []
for text, pieces in json.loads(sys.stdin.read()):
    scrubber = StreamingThinkScrubber()
    shown, hidden = [], []
    for piece in pieces:
        shown.append(scrubber.feed(piece))
        hidden.append(scrubber.last_hidden)
    shown.append(scrubber.flush())
    out.append({"visible": strip_think_blocks(None, text),
                "reasoning": extract_reasoning(None, SimpleNamespace(content=text)),
                "shown": shown, "hidden": hidden})
print(json.dumps(out))
"""

ATOMS = ["<think>", "</think>", "<thinking>", "</thinking>", "<THINK>", "<reasoning>", "</reasoning>", "<思考>",
         "</思考>", "<mm:think>", "</mm:think>", "<REASONING_SCRATCHPAD>", "</reasoning_scratchpad>", "<thought>",
         "<tool_call>", "</tool_call>", '<function name="x">', "</function>", "<ns:function_calls>",
         "</ns:function_calls>", "<arg_key>", "</arg_value>", "<", ">", "</", "\n", "\n\n", "  ", "Hello", " world",
         "plan: ", "答案", "the <think> tag", ".", "x", "process_manage<arg_key>", "wait</arg_value>"]
FIXED = ["<think>reasoning</think>Hello world", "Hello</think>world", "<think>no close", "Let me explain <think> tags.",
         "\n<think>a</think>\n答案是 42", "<思考>内部推理</思考>最终答案", "Answer.<tool_call>{\"name\": \"x\"}",
         "a <think>b</think> c\n<thinking>d", "Report.\n<function name=\"f\">{}</function>Fixed.",
         "<think>one</think>mid<think>one</think>end", "plain text, nothing hidden", ""]


def _cases() -> list[tuple[str, list[str]]]:
    rng = random.Random(20261219)
    texts = FIXED + ["".join(rng.choice(ATOMS) for _ in range(rng.randint(1, 14))) for _ in range(600)]
    cases = []
    for text in texts:
        cuts = sorted(rng.sample(range(1, len(text)), min(len(text) - 1, rng.randint(0, 6)))) if len(text) > 1 else []
        cases.append((text, [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)], strict=True)]))
    return cases


def test_inline_reasoning_is_hidden_as_main_hides_it(tmp_path: Path) -> None:
    cases = _cases()
    script = tmp_path / "main_think.py"
    script.write_text(MAIN)
    done = subprocess.run(
        [str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT)],
        input=json.dumps(cases), env=dict(os.environ, BENCH_HOME=str(tmp_path / "home")),
        capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    mains = json.loads(done.stdout.strip().splitlines()[-1])
    for (text, pieces), theirs in zip(cases, mains, strict=True):
        scrubber = think.Scrubber()
        shown, hidden = [], []
        for piece in pieces:
            shown.append(scrubber.feed(piece))
            hidden.append(scrubber.hidden)
        shown.append(scrubber.flush())
        ours = {"visible": think.visible(text), "reasoning": think.inline_reasoning(text), "shown": shown,
                "hidden": hidden}
        assert ours == theirs, (text, pieces)
