"""A tool result that says its call failed ends the call `failed`, by `main`'s reading of results
(`agent/display._detect_tool_failure`: the reading behind its `is_error` on every surface, its observer hooks'
status and its loop guardrail). Both builds judge one corpus: the cases `main`'s fix history pinned
(b5b4918771 empty error values, 28734be0e5 failures by shape, 9814fb9286 guardrail refusals, da0ddbf88a landed
writes with diagnostics, the top-level-shape rule) and generated results around them."""

import json
import os
import random
import subprocess
from typing import Any

from main_tree import launcher, requires_main, venv

from hermes.tools.registry.verdict import reads_failed

pytestmark = requires_main

_MAIN = r'''
import json, sys
from agent.display import _detect_tool_failure
cases = json.load(sys.stdin)
print(json.dumps([_detect_tool_failure(tool, result)[0] for tool, result in cases]))
'''

PINNED: list[tuple[str, str]] = [
    ("terminal", json.dumps({"output": "hi", "exit_code": 0})),
    ("terminal", json.dumps({"output": "", "exit_code": 2, "error": "ls: cannot access"})),
    ("terminal", json.dumps({"output": "", "exit_code": 0, "error": "a warning"})),
    ("terminal", json.dumps({"error": "no exit code"})),
    ("terminal", json.dumps({"exit_code": 1, "status": "degraded", "reason": "docker gone"})),
    ("memory", json.dumps({"success": False, "error": "would exceed the limit"})),
    ("read_file", json.dumps({"error": "File not found: /a/b/missing.py"})),
    ("web_search", json.dumps({"success": True, "data": "hello"})),
    ("web_extract", json.dumps({"results": [{"url": "https://example.com/", "content": "hi", "error": None}]},
                               indent=2)),
    ("web_extract", json.dumps({"done": 3, "failed": 0})),
    ("web_extract", json.dumps({"items": [], "errors": [], "error": ""})),
    ("web_extract", json.dumps({"results": [{"url": "https://example.com/", "content": "x" * 428, "error": None}]})),
    ("web_extract", json.dumps({"results": [{"url": "https://x.test/", "content": "", "error": "HTTP 403"}]})),
    ("web_extract", json.dumps({"status": "failed"})),
    ("web_extract", "Error: connection refused"),
    ("process", json.dumps({"success": True, "method": "Runtime.evaluate", "result": {"result": {
        "type": "object", "value": {"error": ["Vul een geldig telefoonnummer in."]}}}})),
    ("process", json.dumps({"success": True, "rows": [{"ok": False, "error": "matched 0 elements"}]})),
    ("process", json.dumps({"results": [{"task_index": 0, "error": "interrupted"},
                                        {"task_index": 1, "summary": "done", "error": None}]})),
    ("process", json.dumps({"status": "timeout", "command": "sleep 60", "output": "", "process_running": True})),
    ("delegate_task", json.dumps({"error": "CDP call timed out after 30.0s", "method": "Runtime.evaluate"})),
    ("delegate_task", json.dumps({"results": [{"task_index": 0, "status": "interrupted", "error": "no"},
                                              {"task_index": 1, "status": "interrupted", "error": "no"}]})),
    ("delegate_task", json.dumps({"status": "error", "stdout": "", "traceback": "boom"})),
    ("delegate_task", "Error executing tool 'web_search': boom"),
    ("delegate_task", json.dumps({"error": "Too many tasks: 9 provided, but max_concurrent_children is 3."})),
    ("read_file", json.dumps({"error": "You already read this file.", "guardrail_refusal": True})),
    ("write_file", json.dumps({"bytes_written": 9, "lint": {"error": "E501"}})),
    ("write_file", json.dumps({"bytes_written": 9, "error": "but it failed"})),
    ("patch", json.dumps({"success": True, "diagnostics": "error: unused import"})),
    ("patch", json.dumps({"success": False, "error": "no match"})),
    ("todo", json.dumps({"message": "saved", "success": True})),
    ("todo", json.dumps({"message": "could not save", "success": False})),
    ("browser_exec", json.dumps({"user_summary": "Denied by you"})),
    ("web_search", json.dumps([{"title": "x", "error": "nested"}])),
    ("web_search", "[1, 2, 3]"),
    ("web_search", "plain text that mentions an error later"),
    ("web_search", ""),
    ("web_search", "null"),
    ("web_search", '"error"'),
    ("web_search", "{not json"),
]

_KEYS = ["error", "message", "success", "status", "results", "exit_code", "failed", "user_summary",
         "guardrail_refusal", "bytes_written", "output", "data"]
_VALUES: list[Any] = [None, True, False, 0, 1, 2, "", "x", "failed", "error", "timeout", "Error: no", [], {},
                      [{"error": "e"}], [{"error": None}], [{"error": "e"}, {"ok": 1}], [1], {"error": "inner"}]
_TOOLS = ["terminal", "write_file", "patch", "memory", "read_file", "web_extract", "delegate_task", "process"]


def _generated(n: int) -> list[tuple[str, str]]:
    rng = random.Random(20261214)
    cases = []
    for _ in range(n):
        body = {k: rng.choice(_VALUES) for k in rng.sample(_KEYS, rng.randint(0, 4))}
        text = json.dumps(body, indent=rng.choice([None, 2]))
        if rng.random() < 0.15:
            text = rng.choice(["Error: ", "ok ", ""]) + text[: rng.randint(0, len(text))]
        cases.append((rng.choice(_TOOLS), text))
    return cases


def test_both_builds_read_the_same_results_as_failed(tmp_path: Any) -> None:
    cases = PINNED + _generated(600)
    env = {**os.environ, "BENCH_HOME": str(tmp_path / "home")}
    out = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", _MAIN], input=json.dumps(cases),
                         capture_output=True, text=True, env=env, timeout=300, check=True)
    theirs = json.loads(out.stdout.splitlines()[-1])
    ours = [reads_failed(tool, result) for tool, result in cases]
    differ = [(case, mine, main) for case, mine, main in zip(cases, ours, theirs, strict=True) if mine != main]
    assert differ == []
    assert sum(theirs) > 50 and len(theirs) - sum(theirs) > 50  # the corpus has both verdicts in number
