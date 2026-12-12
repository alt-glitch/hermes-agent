"""Real scripts in an isolated home exercise the profile boundary and cancellation."""

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from hermes.core.home import Home
from hermes.tools import shell_hooks as hooks


@pytest.mark.parametrize(("code", "output", "error", "closed", "expected"), [
    (0, '{"decision":"modify","tool_input":{"x":2}}', "", False, hooks.Modify({"x": 2})),
    (0, '{"action":"approve","rule_key":" sample "}', "", False, hooks.Escalate("", "sample")),
    (0, '{"decision":"approve"}', "", False, None),
    (0, '{"action":"modify","args":{},"decision":"block","reason":"no"}', "", False, hooks.Block("no")),
    (2, '{"action":"block","message":"stop"}', "ignored", False, hooks.Block("stop")),
    (2, '{"action":"modify","args":{}}', "stop here", False, hooks.Block("stop here")),
    (0, '[]', "", True, hooks.Block("hook test failed closed: unparseable stdout (expected a JSON object)")),
    (3, '', "", True, hooks.Block("hook test failed closed: hook exited 3 with no directive")),
    (0, '', "", True, None),
    (0, '{}', "", True, None),
])
def test_tool_dialects_and_fallback(code: int, output: str, error: str, closed: bool,
                                    expected: hooks.Directive | None) -> None:
    result = hooks.Result("exited", code=code, out=output, err=error)
    assert result.decision(hooks.Script("pre_tool_call", "test", fail_closed=closed)) == expected


def test_scoped_process_environment_and_payload(tmp_path: Path) -> None:
    profile = tmp_path / "profiles/study"
    profile.mkdir(parents=True)
    env = {"HERMES_HOME": str(tmp_path), "HERMES_KANBAN_TASK": "inherited", "OPENAI_API_KEY": "fake"}
    runner = hooks.Runner(Home.at(profile), tmp_path, env)
    (tmp_path / "script.py").write_text("""import json, os, sys
print(json.dumps(dict(home=os.environ['HERMES_HOME'], key=os.getenv('OPENAI_API_KEY'),
                      task=os.getenv('HERMES_KANBAN_TASK'), data=json.load(sys.stdin))))
""")
    script = hooks.Script("pre_tool_call", f"{sys.executable} script.py")
    result = runner.run(script, {"session_id": "mine", "args": {"content": "你好"}})
    assert result.code == 0, result
    assert json.loads(result.out) == {
        "home": str(profile), "key": None, "task": None, "data": {
            "hook_event_name": script.event, "cwd": str(tmp_path), "profile": "study", "tool_name": None,
            "tool_input": {"content": "你好"}, "session_id": "mine", "extra": {"kanban_task_id": ""}}}
    marker = tmp_path / "profiles_run_elsewhere/study.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    assert runner.run(script, {}).status == "error"


def test_invalid_file_survives_and_grants_do_not_drop_concurrent_approvals(tmp_path: Path) -> None:
    consent = hooks.Consent(Home.at(tmp_path))
    consent.path.write_bytes(b"{damaged")
    assert not consent.entries()
    with pytest.raises(ValueError):
        consent.revoke("hi")
    assert consent.path.read_bytes() == b"{damaged"
    consent.path.write_text('{"approvals": []}')
    scripts = [hooks.Script("pre_tool_call", f"sample {i}") for i in range(16)]
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda item: consent.grant([item], tmp_path), scripts + scripts))
    assert set(consent.entries()) == {s.key for s in scripts}
    assert len(json.loads(consent.path.read_text())["approvals"]) == len(scripts)
    if os.name != "nt":
        assert consent.path.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("outcome", ["cancelled", "timeout", "keyboard"])
def test_cancellation_or_deadline_terminates_the_child(tmp_path: Path, outcome: str) -> None:
    child = tmp_path / "sleep.py"
    child.write_text("""import os, time
from pathlib import Path
Path("pid").write_text(str(os.getpid()))
time.sleep(30)
""")
    runner = hooks.Runner(Home.at(tmp_path), tmp_path, {})
    script = hooks.Script("pre_tool_call", f"{sys.executable} sleep.py", timeout=1, fail_closed=True)
    pid = tmp_path / "pid"

    def interrupted() -> bool:
        if pid.exists() and outcome == "keyboard":
            raise KeyboardInterrupt
        return pid.exists() and outcome == "cancelled"

    started = time.monotonic()
    if outcome == "keyboard":
        with pytest.raises(KeyboardInterrupt):
            runner.run(script, {}, stop=interrupted)
    else:
        result = runner.run(script, {}, stop=interrupted)
        assert result.status == outcome and isinstance(result.decision(script), hooks.Block)
    assert time.monotonic() - started < 10
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), 0)
