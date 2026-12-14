"""The tool-call loop guard decides as `main`'s does: the same calls, results and settings give the same refusals,
the same text on every result, the same turn halt and the same metered loop-guard marks in `main`
(`agent/tool_guardrails.ToolCallGuardrailController`, composed as run_agent's `_guardrail_block_result` /
`_append_guardrail_observation`, metered by shared_metrics_harness) and here (`hermes.agent.loop_guard.LoopGuard`).

Sequences are generated (seeded, so a failure reproduces) from a small alphabet so that repeats, cycles and replays
happen: reads and searches, terminal commands red and green, edits that land, a throttled endpoint, a poller, an MCP
browser driver, a state-changing MCP call answering fresh ids, web searches and delegations past small caps, results
long enough to be stubbed. Settings vary the platform (attended and not), the switches and every threshold. Whether
a result failed is decided once by the rewrite's `verdict.reads_failed` (main's `_detect_tool_failure`, proven equal
in tests/differential/test_tools_failure_verdict_vs_main.py) and given to both sides.
"""

import json
import random

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.agent.loop_guard import GuardConfig, LoopGuard, mark
from hermes.core.config.store import Config
from hermes.tools.registry.verdict import reads_failed

MAIN = (
    "import json, sys\n"
    "from agent.tool_guardrails import (ToolCallGuardrailConfig, ToolCallGuardrailController,\n"
    "    append_toolguard_guidance, append_tool_result_note, toolguard_synthetic_result)\n"
    "from hermes_cli.observability.shared_metrics_harness import _GUARD_DETECTORS\n"
    "SIGNAL = {'warn': 'repeated_tool_call', 'steer': 'loop_detected', 'block': 'loop_detected',\n"
    "          'halt': 'loop_detected'}\n"
    "def metered(marks, action, code):   # record_guardrail_decision's (signal, detector)\n"
    "    if code in _GUARD_DETECTORS and action in SIGNAL:\n"
    "        marks.add((SIGNAL[action], _GUARD_DETECTORS[code]))\n"
    "out = []\n"
    "for case in json.load(sys.stdin):\n"
    "    guard = ToolCallGuardrailController(ToolCallGuardrailConfig.from_mapping(case['settings'],\n"
    "        platform=case['platform']))\n"
    "    texts, halt, marks = [], None, set()   # run_agent's _set_tool_guardrail_halt keeps the first\n"
    "    for tool, args, result, failed, call_id in case['calls']:\n"
    "        before = guard.before_call(tool, args)\n"
    "        halt = halt or (before if before.should_halt else None)\n"
    "        if not before.allows_execution:\n"
    "            metered(marks, before.action, before.code)\n"
    "            texts.append(['refused', toolguard_synthetic_result(before)])\n"
    "            continue\n"
    "        decision = guard.after_call(tool, args, result, failed=failed)\n"
    "        halt = halt or (decision if decision.should_halt else None)\n"
    "        notice = stub = kind = steer = None\n"
    "        if case['stall_guards']:\n"
    "            seen = guard.observe_call(tool, args, result, tool_call_id=call_id, failed=failed)\n"
    "            notice, stub, kind, steer = seen.notice, seen.stub, seen.kind, seen.steer\n"
    "        if decision.action == 'warn':\n"
    "            metered(marks, 'warn', decision.code)\n"
    "        if notice and steer is None and kind:\n"
    "            metered(marks, 'warn', kind)\n"
    "        if decision.should_halt:\n"
    "            metered(marks, decision.action, decision.code)\n"
    "        if steer is not None:\n"
    "            metered(marks, steer.action, steer.code)\n"
    "        text = stub if stub else result\n"
    "        if decision.action in {'warn', 'halt'}:\n"
    "            text = append_toolguard_guidance(text, decision)\n"
    "        if notice:\n"
    "            text = append_tool_result_note(text, notice)\n"
    "        texts.append(['ran', text])\n"
    "    out.append({'texts': texts, 'halt': None if halt is None else [halt.code, halt.tool_name, halt.count],\n"
    "                'marks': sorted(map(list, marks))})\n"
    "print(json.dumps(out))\n")

LONG = "line of a long listing that does not change between runs\n" * 12   # 696 characters: stubbed when repeated
CALLS: list[tuple[str, dict[str, object], list[str]]] = [
    ("read_file", {"path": "a.py"}, ['{"content": "1|x = 1", "total_lines": 1}', json.dumps({"content": LONG})]),
    ("read_file", {"path": "missing.py"}, ['{"error": "File not found: missing.py"}']),
    ("read_file", {"path": "gone.py"}, ['{"error": "File not found: gone.py"}']),
    ("read_file", {"path": "lost.py"}, ['{"error": "File not found: lost.py"}']),
    ("terminal", {"command": "make"}, ['{"output": "make: *** No rule", "exit_code": 2}']),
    ("search_files", {"pattern": "TODO"}, ['{"matches": []}', '{"matches": ["a.py:3"]}']),
    ("terminal", {"command": "pytest -q"}, ['{"output": "1 failed", "exit_code": 1}',
                                           '{"output": "1 passed", "exit_code": 0}']),
    ("terminal", {"command": "ls"}, [json.dumps({"output": LONG, "exit_code": 0})]),
    ("terminal", {"command": "cat nope"}, ['{"output": "cat: nope: No such file", "exit_code": 1}']),
    ("write_file", {"path": "a.py", "content": "x"}, ['{"bytes_written": 1}', '{"error": "Permission denied"}']),
    ("patch", {"path": "a.py"}, ['{"success": true}', '{"success": false, "error": "no match"}']),
    ("web_search", {"query": "hermes"}, ['{"results": []}', '{"error": "rate limit exceeded", "retry_after": 3}']),
    ("web_search", {"query": "other"}, ['{"results": [{"title": "t"}]}']),
    ("delegate_task", {"goal": "x"}, ['{"results": [{"summary": "done"}]}']),
    ("delegate_task", {"tasks": [{"goal": "a"}, {"goal": "b"}]}, ['{"results": [{"summary": "a"}, {"summary": "b"}]}']),
    ("delegate_task", {"action": "list"}, ['{"children": []}']),
    ("process_manage", {"action": "poll", "id": "p1"}, ['{"status": "running"}']),
    ("job_poll", {"id": "j"}, ['{"state": "pending"}']),
    ("mcp_github__comment", {"body": "hi"}, ['{"ok": true, "comment_id": 1}', '{"ok": true, "comment_id": 2}']),
    ("mcp_web__browser_click", {"ref": "e1"}, ['{"ok": true}']),
    ("memory", {"action": "add", "content": "x"}, ['{"success": true}',
                                                   '{"success": false, "error": "would exceed the limit"}']),
    ("execute_code", {"code": "print(1)"}, [json.dumps({"status": "success", "output": "1", "duration_seconds": 0.1,
                                                        "kernel": {"execution_count": 3}})]),
    ("skill_view", {"name": "x"}, ['{"error": "too many requests"}', '{"content": "skill body"}']),
]
SETTINGS: list[dict[str, object]] = [
    {},
    {"warnings_enabled": False},
    {"hard_stop_enabled": True},
    {"non_interactive_hard_stop_enabled": False},
    {"warn_after": {"exact_failure": 1, "same_tool_failure": 2, "idempotent_no_progress": 1},
     "hard_stop_after": {"exact_failure": 2, "same_tool_failure": 2, "idempotent_no_progress": 2}},
    {"exact_failure_block_after": 3, "no_progress_block_after": 3, "same_tool_failure_halt_after": 3},
    {"loop_caps": {"max_web_searches": 2, "max_subagents": 3}},
    {"loop_caps": {"max_web_searches": 0, "max_subagents": "junk"}, "warn_after": {"exact_failure": 0}},
]
PLATFORMS = ("cli", "tui", "desktop", "telegram", "cron", "subagent", "api_server", "discord", "")


def make_case(rng: random.Random, index: int) -> dict[str, object]:
    pool = rng.sample(CALLS, rng.randint(2, 6))   # a few calls, so repeats and cycles are common
    calls: list[list[object]] = []
    cycle = [rng.choice(pool) for _ in range(rng.randint(2, 4))] if rng.random() < 0.3 else []
    while len(calls) < rng.randint(8, 30):
        if rng.random() < 0.1:   # one tool failing with different arguments each time
            tool = rng.choice(["read_file", "terminal"])
            picked = [c for c in CALLS if c[0] == tool]
        elif cycle and rng.random() < 0.6:
            picked = list(cycle)
        else:
            picked = [rng.choice(pool)] * (rng.randint(1, 7) if rng.random() < 0.5 else 1)
        for tool, args, results in picked:
            result = results[0] if rng.random() < 0.7 else rng.choice(results)
            if tool == "execute_code":   # its bookkeeping changes on every run (0cc43227d9: not part of the hash)
                result = json.dumps({"status": "success", "output": "1", "duration_seconds": rng.randint(1, 9) / 10,
                                     "kernel": {"execution_count": len(calls) + 1}})
            calls.append([tool, args, result, reads_failed(tool, result), f"call_{index}_{len(calls)}"])
    return {"settings": rng.choice(SETTINGS), "platform": rng.choice(PLATFORMS),
            "stall_guards": rng.random() < 0.85, "calls": calls}


def ours(case: dict[str, object]) -> dict[str, object]:
    settings = case["settings"]
    config = Config({"tool_loop_guardrails": settings, "agent": {"stall_guards": case["stall_guards"]}})
    guard = LoopGuard(GuardConfig.read(config, str(case["platform"])))
    texts: list[list[str]] = []
    marks: set[tuple[str, str]] = set()
    calls = case["calls"]
    assert isinstance(calls, list)
    for tool, args, result, failed, call_id in calls:
        before = guard.before(tool, args)
        if not before.runs:
            texts.append(["refused", before.refusal()])
            marks.update(mark("loop_detected", before.code))
            continue
        guarded = guard.answer(tool, args, result, failed=failed, call_id=call_id)
        marks.update(guarded.marks)
        texts.append(["ran", guarded.apply(result)])
    halt = guard.halt
    return {"texts": texts, "halt": None if halt is None else [halt.code.value, halt.tool, halt.count],
            "marks": sorted(map(list, marks))}


@requires_baseline
def test_the_loop_guard_decides_as_mains() -> None:
    rng = random.Random(20261214)
    cases = [make_case(rng, i) for i in range(400)]
    theirs = run_baseline(MAIN, cases)
    texts = [text for result in theirs for _, text in result["texts"]]
    # the generator reaches every kind of decision main makes
    for needle in ("Tool loop warning: repeated_exact_failure_warning", "Tool loop warning: same_tool_failure_warning",
                   "Tool loop warning: idempotent_no_progress_warning", "Tool loop steer: repeated_exact_failure_steer",
                   "Tool loop steer: idempotent_no_progress_steer", "repeated_successful_call_steer",
                   "Tool loop steer: identical_call_streak_steer", "identical_cycle", "byte-identical",
                   "loop_web_search_cap", "loop_subagent_cap", "Tool loop hard stop: same_tool_failure_halt",
                   "consecutive call to", "consecutive identical call to"):
        assert any(needle in text for text in texts), needle
    mismatches = []
    for case, expected in zip(cases, theirs, strict=True):
        got = ours(case)
        if got != expected:
            first = next((i for i, (a, b) in enumerate(zip(got["texts"], expected["texts"], strict=True)) if a != b),
                         None)
            mismatches.append({"case": {**case, "calls": case["calls"][: (first or 0) + 1]}, "at": first,
                               "ours": got["texts"][first] if first is not None else got["halt"],
                               "main": expected["texts"][first] if first is not None else expected["halt"]})
    assert not mismatches, f"{len(mismatches)} of {len(cases)} differ; first:\n" + json.dumps(mismatches[0],
                                                                                            indent=1)[:6000]
