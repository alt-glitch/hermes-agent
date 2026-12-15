"""A model's bad calls are tool errors the turn answers and goes on from, never a dead session (harness 8), and two
calls in one reply both run and are answered in the order the model made them (harness 4's parallel case), through
`hermes -z` and `tests/e2e/fake_provider.py`. The requests the model receives equal the goldens captured from `main`
(`contracts/turns/bad-calls`, `contracts/turns/parallel`, by scripts/contracts/capture.py) for every row but the
unknown-tool row's list of available tools, which names this build's surface."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

pytestmark = pytest.mark.platforms("linux")
REPO = Path(__file__).resolve().parents[2]
HERMES = str(Path(sys.executable).parent / "hermes")
CASES = {
    "bad-calls": ("Call things wrongly.", [
        {"tool_calls": [{"name": "no_such_tool", "arguments": {"x": 1}}]},
        {"tool_calls": [{"name": "read_file", "arguments": {"path": "missing.txt"}}]},
        {"tool_calls": [{"name": "terminal", "arguments": {}}]},
        {"text": "Recovered."}]),
    "parallel": ("Do two things at once.", [
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "printf one"}},
                        {"name": "terminal", "arguments": {"command": "printf two; exit 3"}}]},
        {"text": "Both ran."}]),
}


def _run(tmp_path: Path, name: str) -> tuple[subprocess.CompletedProcess[str], list[dict], Path]:
    prompt, steps = CASES[name]
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve(steps, log)
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(home)}
        proc = subprocess.run([HERMES, "-z", prompt], env=env, cwd=work, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=300)
    finally:
        server.shutdown()
        server.server_close()
    bodies = [b for b in (json.loads(line)["body"] for line in log.read_text().splitlines()) if b.get("tools")]
    return proc, bodies, work


def _rows(messages: list[dict], work: Path) -> list[tuple[str, str]]:
    return [(m["role"], str(m.get("content") or "").replace(str(work), "$WORK")) for m in messages]


def _golden(name: str) -> list[tuple[str, str]]:
    messages = json.loads((REPO / "contracts" / "turns" / name / "final-messages.json").read_text())
    return [(m["role"], str(m.get("content") or "")) for m in messages]


def test_bad_calls_are_answered_as_errors_and_the_turn_recovers(tmp_path: Path) -> None:
    proc, bodies, work = _run(tmp_path, "bad-calls")
    assert proc.returncode == 0 and proc.stdout.strip().endswith("Recovered."), proc.stdout + proc.stderr
    assert len(bodies) == 4
    ours, theirs = _rows(bodies[-1]["messages"][1:], work), _golden("bad-calls")
    assert len(ours) == len(theirs)
    unknown = ours[2][1]
    assert unknown.startswith("Tool 'no_such_tool' does not exist. Available tools: ")
    assert theirs[2][1].startswith("Tool 'no_such_tool' does not exist. Available tools: ")
    assert ours[:2] + ours[3:] == theirs[:2] + theirs[3:]


def test_two_calls_in_one_reply_both_run_and_answer_in_order(tmp_path: Path) -> None:
    proc, bodies, work = _run(tmp_path, "parallel")
    assert proc.returncode == 0 and proc.stdout.strip().endswith("Both ran."), proc.stdout + proc.stderr
    last = bodies[-1]["messages"]
    calls = [c["id"] for c in last[2]["tool_calls"]]
    assert [m.get("tool_call_id") for m in last[3:5]] == calls
    assert _rows(last[1:], work) == _golden("parallel")
