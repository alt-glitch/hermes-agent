"""delegate_task's join path (`hermes -z`) against `main`: the same scripted conversation through both,
every chat request compared (the parent's, and each child's matched by the marker in its brief),
and the printed answer.

Each conversation has its own script (`routed_provider`), so concurrent children get the same
replies on both sides whatever order their requests arrive in. Random ids (delegation, subagent,
spill-file stamp) and durations are normalized; everything else, the result JSON's keys and order
included, must be equal. Skipped where `main`'s tree is not on this machine.
"""

import contextlib
import difflib
import json
import os
import re
import signal
import threading
from pathlib import Path

import pytest
from tests.differential import oneshot, routed_provider
from tests.differential.intended import as_intended
from tests.e2e import fake_provider

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

_IDS = ((re.compile(r"deleg_[0-9a-f]{8}"), "deleg_ID"), (re.compile(r"sa-(\d+)-[0-9a-f]{8}"), r"sa-\1-ID"),
        (re.compile(r"subagent-summary-(\d+)-\d{8}_\d{6}_\d{6}"), r"subagent-summary-\1-STAMP"),
        (re.compile(r'("(?:total_)?duration_seconds": )[0-9.]+'), r"\g<1>0"),
        (re.compile(r'(\\"(?:total_)?duration_seconds\\": )[0-9.]+'), r"\g<1>0"))

IMAGE = Path(__file__).resolve().parent / "fixtures" / "red.png"

TWO_CHILDREN = {
    "": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
        {"goal": "ALPHA-GOAL: list the files in the work dir with terminal and report them",
         "context": "ALPHA-CONTEXT: the work dir holds hello.txt"},
        {"goal": "BETA-GOAL: say hello back without using tools", "context": "BETA-CONTEXT: be brief"}]}}]},
         {"text": "Parent final: both children done."}],
    "ALPHA-GOAL": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "ls"}}]},
                   {"text": "ALPHA answer: hello.txt is there."}],
    "BETA-GOAL": [{"text": "BETA answer: hello back.", "delay": 0.5}],
}

SCHEMA_RETRY = {
    "": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
        {"goal": "SCHEMA-GOAL: report the answer as JSON", "context": "SCHEMA-CONTEXT: x",
         "output_schema": {"type": "object", "properties": {"answer": {"type": "integer"}}, "required": ["answer"]}},
        {"goal": "IMAGE-GOAL: describe the attached image", "images": [str(IMAGE), "https://example.com/a.png"]}]}}]},
         {"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [{"goal": "THIRD-GOAL: one more child"}]}}]},
         {"text": "Parent final."}],
    "SCHEMA-GOAL": [{"text": "The answer is forty-two."}, {"text": "{\"answer\": 42}"}],
    "IMAGE-GOAL": [{"text": "It is red."}],
}

REFUSED_AND_FAILED = {
    "": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
        {"goal": "GAMMA-GOAL: run ls with terminal"}, {"goal": "DELTA-GOAL: write a long answer"},
        {"goal": "EPS-GOAL: this child hits an API error"}, {"goal": "ZETA-GOAL: one too many"}]}}]},
         {"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
             {"goal": "GAMMA-GOAL: run ls with terminal"}, {"goal": "DELTA-GOAL: write a long answer"},
             {"goal": "EPS-GOAL: this child hits an API error"}]}}]},
         {"text": "Parent final."}],
    "GAMMA-GOAL": [{"tool_calls": [{"name": "terminal", "arguments": {"command": "ls"}}]},
                   {"tool_calls": [{"name": "terminal", "arguments": {"command": "ls -la"}}]},
                   {"text": "GAMMA summary: the work dir holds hello.txt."}],
    "DELTA-GOAL": [{"text": "LINE-START\n" + "".join(f"delta line {i:03d} lorem ipsum dolor sit amet\n"
                                                     for i in range(60)) + "LINE-END"}],
    "EPS-GOAL": [{"status": 401, "error": "invalid api key"}] * 4,
}
REFUSED_CONFIG = ("delegation:\n  max_summary_chars: 600\n  max_iterations: 1\n  max_concurrent_children: 3\n"
                  "  oneshot_max_children: 0\n")

# Two refusals only: `main`'s turn loop adds a repeated-failure warning to a tool's third failed
# call in one turn (a loop guardrail this tree does not have yet; not delegation's).
REFUSALS = {
    "": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [{"goal": "TODO"}, {"goal": "x"}]}}]},
         {"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
             {"goal": "Answer as JSON please", "output_schema": {"type": 5}}]}}]},
         {"text": "Parent final."}],
}

# `delegation.child_timeout_seconds: 30`: the child's first reply takes 33 s, longer than 80% of its
# window, so both trees warn it (at 24 s of quiet: its request was seen starting at the first 5 s poll);
# the request's own 30 s heartbeat then starts a new window, the reply lands, and the warning reaches
# the model after the tool results. Real time on both sides (about 35 s each).
BUDGET_WARNING = {
    "": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
        {"goal": "WARN-GOAL: run echo with terminal and report"}]}}]}, {"text": "Parent final."}],
    "WARN-GOAL": [{"delay": 33, "tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]},
                  {"text": "WARN answer: hi."}],
}

# A route that sees pictures (`model.supports_vision: true`): a task's images go as parts (a file as a
# data URL, a URL verbatim, an inline data URL last) after one text part (the brief, then a hint per
# image). Nine images refuse the call first (at most eight per task). The toolsets are narrowed: on a
# route that sees pictures `main`'s browser_exec reads differently (the tool surface's, not delegation's).
TINY_PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMI"
            "QAAAABJRU5ErkJggg==")
IMAGES_NATIVE = {
    "": [{"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
        {"goal": "NINE-GOAL: too many pictures", "images": [str(IMAGE)] * 9}]}}]},
         {"tool_calls": [{"name": "delegate_task", "arguments": {"tasks": [
             {"goal": "NATIVE-GOAL: describe the pictures", "context": "NATIVE-CONTEXT: they are tiny",
              "images": [str(IMAGE), "https://example.com/a.png", TINY_PNG]}]}}]},
         {"text": "Parent final."}],
    "NATIVE-GOAL": [{"text": "They are red."}],
}

CASES = {
    "two_children": (TWO_CHILDREN, "", "Delegate two tasks please."),
    "schema_retry": (SCHEMA_RETRY, "", "Delegate schema tasks."),
    "refused_and_failed": (REFUSED_AND_FAILED, REFUSED_CONFIG, "Delegate failing tasks."),
    "refusals": (REFUSALS, "", "Delegate badly."),
    "images_native": (IMAGES_NATIVE, "  supports_vision: true\nplatform_toolsets:\n"
                      "  cli: [delegation, terminal, file]\n", "Delegate the pictures."),
    "budget_warning": (BUDGET_WARNING, "delegation:\n  child_timeout_seconds: 30\n", "Delegate a slow task."),
}


def _normalized(value: object) -> object:
    text = json.dumps(value, ensure_ascii=False)
    for pattern, replacement in _IDS:
        text = pattern.sub(replacement, text)
    return json.loads(text)


_CAP_REQUEST = "You've reached the maximum number of tool-calling iterations allowed."


def _by_conversation(requests: list[dict], markers: list[str]) -> dict[str, list[object]]:
    """Each request under the marker its first user message carries (the parent: ""). `main` asks for
    the final answer at the iteration cap without streaming; this tree streams every request (the
    turn loop's, not delegation's, difference: the bytes the model reads are the same)."""
    grouped: dict[str, list[object]] = {}
    for body in requests:
        if _CAP_REQUEST in str(body["messages"][-1].get("content") or ""):
            body = {k: v for k, v in body.items() if k not in ("stream", "stream_options")}
        first = next((str(m.get("content")) for m in body["messages"] if m.get("role") == "user"), "")
        key = next((m for m in markers if m and m in first), "")
        grouped.setdefault(key, []).append(_normalized(body))
    return grouped


def _diff(main: object, ours: object) -> str:
    """The differing lines, tool results unpacked (they are JSON inside a string)."""
    def lines(body: object) -> list[str]:
        out = json.dumps(body, indent=1, ensure_ascii=False).splitlines()
        for message in body.get("messages", []) if isinstance(body, dict) else []:
            if message.get("role") == "tool":
                with contextlib.suppress(ValueError):
                    out += json.dumps(json.loads(message["content"]), indent=1, ensure_ascii=False).splitlines()
        return out

    return "\n".join(list(difflib.unified_diff(lines(main), lines(ours), "main", "ours", lineterm="", n=1))[:80])


def _stop_owners(root: Path) -> None:
    """`main` runs a `-z` turn in a gateway owner that outlives the command; stop the ones in *root*
    (a later run in a reused directory would otherwise reach the stale owner)."""
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            environ = (proc / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if any(item.startswith(b"HERMES_HOME=" + str(root).encode()) for item in environ):
            with contextlib.suppress(OSError):
                os.kill(int(proc.name), signal.SIGTERM)


def _prepare(work: Path) -> None:
    (work / "hello.txt").write_text("hello from the work dir\n")


# The provider heartbeat in main's chat_completion_stream_monitor.py uses wall time,
# but child_run.py measures inactivity using monotonic time. A wall jump just over
# one second can thus move a heartbeat ahead of the 29 s warning poll. Give both
# CLIs the same steady wall clock, and test a deliberate jump separately below.
_CLOCK = """
import os
import time

epoch = time.time() - time.monotonic()
jump = os.path.join(os.path.dirname(__file__), "advance")
time.time = lambda: epoch + time.monotonic() + (4 if os.path.isfile(jump) else 0)
"""
_WARNING = "[delegation budget warning] No progress signal for 24s of your 30s inactivity window."


def _budget(side: str, root: Path, *, jump: bool = False) -> tuple[str, list[dict]]:
    clock = root / side / "clock"
    clock.mkdir(parents=True)
    (clock / "sitecustomize.py").write_text(_CLOCK)
    script, config, prompt = CASES["budget_warning"]
    code, out, requests = oneshot.invoke(side, root, prompt, script, config, _prepare, clock=clock)
    assert code == 0 and out == "Parent final.\n"
    assert (clock / "advance").exists() == jump
    raw = [r["body"] for r in fake_provider.requests(root / side / "requests.jsonl") if r["body"].get("messages")]
    assert len(raw) == len(requests) == 4
    child = raw[1:3]
    assert all(r["messages"][1]["content"].startswith("WARN-GOAL:") for r in child)
    last = child[-1]["messages"][-1]
    if jump and side == "main":
        assert last["role"] == "tool" and "delegation budget warning" not in str(child)
    else:
        assert last["role"] == "user" and _WARNING in last["content"]
        assert str(child).count("delegation budget warning") == 1

    # Keep both agents accountable for every input token at their own wire size.
    # The intended steer envelope changes the byte count measured by the stub.
    measured = sum(fake_provider.prompt_tokens(r, True) for r in child)
    tool = requests[-1]["messages"][-1]
    assert json.loads(tool["content"])["results"][0]["tokens"] == {"input": measured, "output": 10}
    if side == "main":
        translated = sum(fake_provider.prompt_tokens(as_intended(r), True) for r in child)
        original = f'"input": {measured}'
        assert tool["content"].count(original) == 1
        tool["content"] = tool["content"].replace(original, f'"input": {translated}')
    return out, requests


@pytest.mark.parametrize("case", sorted(CASES))
def test_delegation_matches_main(case: str, tmp_path: Path) -> None:
    def run(side: str) -> tuple[str, list[dict]]:
        if case == "budget_warning":
            return _budget(side, tmp_path)
        script, config, prompt = CASES[case]
        return oneshot.run(side, tmp_path, prompt, script, config, _prepare)

    try:
        main_out, main_requests = run("main")
    finally:
        _stop_owners(tmp_path)
    ours_out, ours_requests = run("ours")
    assert ours_out == main_out
    markers = list(CASES[case][0])
    main_groups = as_intended(_by_conversation(main_requests, markers))
    ours_groups = _by_conversation(ours_requests, markers)
    assert sorted(ours_groups) == sorted(main_groups)
    for key in main_groups:
        assert len(ours_groups[key]) == len(main_groups[key]), f"{key or 'parent'}: request count"
        for n, (ours, theirs) in enumerate(zip(ours_groups[key], main_groups[key], strict=True)):
            assert ours == theirs, f"{key or 'parent'} request {n} differs:\n{_diff(theirs, ours)}"


def test_wall_clock_jump_during_a_child_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A forward correction can advance main's heartbeat. Here inactivity and heartbeats share one clock."""
    original = routed_provider.Routed.next_step

    def advance(provider: routed_provider.Routed, body: dict) -> tuple[dict, int]:
        step, number = original(provider, body)
        if step.get("delay") == 33:
            marker = provider.log.parent / "clock" / "advance"
            threading.Timer(10, marker.touch).start()
        return step, number

    monkeypatch.setattr(routed_provider.Routed, "next_step", advance)
    try:
        _budget("main", tmp_path, jump=True)
    finally:
        _stop_owners(tmp_path)
    _budget("ours", tmp_path, jump=True)
