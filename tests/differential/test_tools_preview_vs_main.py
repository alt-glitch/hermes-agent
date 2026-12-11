"""Tool-line previews and labels beside `main` (`agent/display.py` `build_tool_preview`,
`tool_labels_for_call`, `summarize_shell_command`, `agent/redact_browser_input.py`
`mask_typed_browser_text`, `agent/redact_approval_display.py` `sanitize_command_for_display`).

Inputs: every string literal of `main`'s tests for those functions (shell commands, browser snippets
that type secrets, invisible characters), generated shell commands and browser snippets, and a few
thousand generated calls of each tool with a preview of its own (arguments of every JSON type,
missing, empty, nested). Both sides read the same JSON; every output must be equal.
"""
from __future__ import annotations

import ast
import json
import os
import random
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import CHECKOUT, launcher, requires_main

from hermes.tools.approval.display import visible
from hermes.tools.preview import labels, mask_typed, preview, summarize_shell
from hermes.tools.preview._calls import english

pytestmark = [pytest.mark.platforms("linux"), requires_main]

ORACLE = r"""
import json, sys
from tools.registry import discover_builtin_tools
discover_builtin_tools()  # a running session has every stock tool's row, and with it its emoji
from agent.display import build_tool_preview, summarize_shell_command, tool_labels_for_call
from agent.redact_browser_input import mask_typed_browser_text
from agent.redact_approval_display import sanitize_command_for_display

def safe(fn, *a, **k):
    try:
        return fn(*a, **k)
    except Exception as e:
        return "<raised>"

data = json.load(sys.stdin)
out = {"strings": [], "calls": []}
for s in data["strings"]:
    out["strings"].append([safe(summarize_shell_command, s), safe(mask_typed_browser_text, s),
                           safe(sanitize_command_for_display, s), safe(sanitize_command_for_display, s, prose=True)])
for name, args in data["calls"]:
    out["calls"].append([safe(build_tool_preview, name, args, max_len=0),
                         safe(build_tool_preview, name, args, max_len=40),
                         safe(build_tool_preview, name, args, max_len=2),
                         safe(lambda: [l.as_payload() for l in tool_labels_for_call(name, args)])])
print(json.dumps(out))
"""

TEST_FILES = ["tests/agent/test_display.py", "tests/agent/test_redact.py",
              "tests/agent/test_approval_display_sanitize.py", "tests/tools/test_browser_use_cli.py",
              "tests/agent/test_summarize_tool_result_type_safety.py"]
TOOLS = ["terminal", "execute_code", "browser_exec", "browser_type", "delegate_task", "process_manage", "todo_list",
         "read_file", "memory", "send_message", "skill_view", "clarify", "session_search", "tool_call", "tool_search",
         "tool_describe", "web_search", "web_extract", "write_file", "patch", "search_files", "browser_navigate",
         "image_generate", "vision_analyze", "skills_list", "cronjob_manage", "skill_manage", "text_to_speech",
         "mcp__github__create_issue", "connectors__github__GITHUB_CREATE_ISSUE", "my_plugin_tool", ""]
KEYS = ["command", "code", "text", "goal", "tasks", "action", "subagent_id", "session_id", "data", "timeout", "todos",
        "merge", "path", "file", "filepath", "offset", "limit", "operations", "target", "content", "new_text",
        "old_text", "message", "name", "file_path", "questions", "query", "queries", "names", "calls", "arguments",
        "connector_alias", "urls", "pattern", "url", "prompt", "question", "category"]
SHELL_BITS = ["cd /tmp", "export A=1", "ls -la", "pytest -q", "echo --- done", "echo $?", "git status | head -5",
              "make 2>&1", "npm test > out.log", "FOO=1 python x.py", "true", "echo 'a;b' && ls", 'echo "x || y"',
              "cat a | sort | uniq", "source .venv/bin/activate", "echo exit_code=$?", "rm -rf build/", "\\'quoted\\'"]
BROWSER_BITS = ["fill_input('#pass', 'hunter2')", "type_text('secret')", "pw = 'x'\nfill_input('#p', pw)",
                "# Log in\nnav('https://a.b')", "el.value = 'abc'", "cdp('Input.insertText', text='t0p')",
                "def go(p):\n    type_text(p)\ngo('zz')", "fill_input(selector='#a', text=f'{x}y')",
                "fill_input('#a', 'b' 'c')", "fill_input('#a', **{'text': 'q'})", "type_text(*['s'])",
                "fill_input('#x', 'unterminated)", "for pw in ['k']:\n    type_text(pw)", "nav('x') # 'note'"]


def _test_strings() -> list[str]:
    assert CHECKOUT is not None
    found: list[str] = []
    for rel in TEST_FILES:
        path = CHECKOUT / rel
        if path.exists():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            found += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    return sorted(set(found))


def _generated_strings(rng: random.Random, n: int) -> list[str]:
    out = []
    for _ in range(n):
        bits = rng.sample(SHELL_BITS + BROWSER_BITS, rng.randint(1, 4))
        glue = rng.choice([" && ", "; ", "\n", " || ", " | ", "\n\n\n\n", " " * 30])
        text = glue.join(bits)
        if rng.random() < 0.3:
            pos = rng.randint(0, len(text))
            odd = rng.choice(["\u200b", "\u202e", "\r", "\u00a0" * 25, "\ufe0f" * 5, "\x1b[2J", "é"])
            text = text[:pos] + odd + text[pos:]
        out.append(text)
    return out


def _value(rng: random.Random, strings: list[str], depth: int = 0) -> Any:
    roll = rng.random()
    if roll < 0.45:
        return rng.choice(strings)
    if roll < 0.55:
        return rng.choice([None, 0, 1, 3, -2, True, False, 2.5, ""])
    if roll < 0.75 and depth < 2:
        return [_value(rng, strings, depth + 1) for _ in range(rng.randint(0, 3))]
    if depth < 2:
        return {k: _value(rng, strings, depth + 1) for k in rng.sample(KEYS, rng.randint(0, 3))}
    return rng.choice(strings)


def _args(rng: random.Random, strings: list[str]) -> dict[str, Any]:
    args = {k: _value(rng, strings) for k in rng.sample(KEYS, rng.randint(0, 4))}
    if rng.random() < 0.3:
        args["action"] = rng.choice(["add", "replace", "remove", "patch", "list", "steer", "stop", "wait", "poll"])
    if rng.random() < 0.2:
        args["calls"] = [{"name": rng.choice(TOOLS), "arguments": _args(rng, strings) if rng.random() < 0.8 else None}
                         for _ in range(rng.randint(0, 3))]
    if rng.random() < 0.15:
        args["offset"], args["limit"] = rng.choice([1, 5, 0, -1]), rng.choice([1, 10, None])
    return args


def _main(home: Path, payload: dict[str, Any]) -> dict[str, Any]:
    home.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, BENCH_HOME=str(home), BENCH_CWD=str(home.parent))
    done = subprocess.run([str(launcher()), "python", "-c", ORACLE], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, timeout=900, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours_call(name: str, args: dict[str, Any]) -> list[Any]:
    return [preview(name, args, 0), preview(name, args, 40), preview(name, args, 2),
            [label.as_payload() for label in labels(name, args)]]


def test_previews_equal_main(tmp_path: Path) -> None:
    rng = random.Random(7)
    strings = _test_strings() + _generated_strings(rng, 1500)
    calls = [(rng.choice(TOOLS), _args(rng, strings)) for _ in range(6000)]
    theirs = _main(tmp_path / "main", {"strings": strings, "calls": calls})
    diffs: list[str] = []
    for s, (shell, masked, shown, prose) in zip(strings, theirs["strings"], strict=True):
        mine = [summarize_shell(s, english), mask_typed(s), visible(s), visible(s, prose=True)]
        theirs_s = [shell, masked, shown, prose]
        for what, a, b in zip(("summarize", "mask", "visible", "prose"), mine, theirs_s, strict=True):
            if a != b and b != "<raised>":
                diffs.append(f"{what} {s!r}: mine {a!r} main {b!r}")
    for (name, args), want in zip(calls, theirs["calls"], strict=True):
        # main raises where an argument has the wrong type; every caller of it then shows nothing
        want = [None if w == "<raised>" else w for w in want]
        if want[3] is None:
            want[3] = []
        got = _ours_call(name, args)
        if got != want:
            diffs.append(f"{name} {json.dumps(args)[:300]}: mine {got!r} main {want!r}")
    (tmp_path / "diffs.txt").write_text("\n".join(diffs), encoding="utf-8")
    assert not diffs, f"{len(diffs)} of {len(strings) + len(calls)} differ; first: " + "\n".join(diffs[:8])
