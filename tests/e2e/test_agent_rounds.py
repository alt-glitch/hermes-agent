"""One reply with several tool calls, through the real `hermes -z` against the scripted provider (harness items 2
and 3): independent calls run together, dependent ones in order, and the model reads the results in the order it
wrote the calls (`main` agent/tool_dispatch_helpers.py `_plan_tool_batch_segments`, 271a9d8ec6, cb1e059a98)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

pytestmark = pytest.mark.platforms("posix")

HERMES = Path(sys.executable).with_name("hermes")
SERVER = Path(__file__).resolve().parents[1] / "integration" / "mcp_servers" / "server.py"


def _call(name: str, **arguments: object) -> dict:
    return {"name": name, "arguments": arguments}


def _bridged(name: str) -> dict:
    return _call("tool_call", calls=[{"name": name, "arguments": {}}])


def _run(tmp_path: Path, reply: list[dict], config: str = "", flags: tuple[str, ...] = ()) -> list[str]:
    """The tool results the model read after *reply*, in the order it wrote the calls."""
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir()
    (work / "a.txt").write_text("A\n")
    (work / "b.txt").write_text("B\n")
    server = fake_provider.serve([{"tool_calls": reply}, {"text": "done"}], log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            f"approvals:\n  mode: off\n{config}")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), "-z", "go", *flags], cwd=work, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=180, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr[-2000:]
    last = [json.loads(line)["body"] for line in log.read_text().splitlines() if line][-1]
    calls = [c for m in last["messages"] if m.get("role") == "assistant" for c in m.get("tool_calls") or ()]
    results = {m["tool_call_id"]: str(m["content"]) for m in last["messages"] if m.get("role") == "tool"}
    return [results[c["id"]] for c in calls]


def test_a_read_after_a_write_in_the_same_reply_sees_the_new_bytes(tmp_path: Path) -> None:
    results = _run(tmp_path, [_call("write_file", path="n.txt", content="NEW\n"), _call("read_file", path="n.txt"),
                              _call("patch", path="n.txt", old_string="NEW", new_string="PATCHED"),
                              _call("search_files", pattern="PATCHED", target="content")])
    assert "1|NEW" in results[1], results[1]
    assert "n.txt" in results[3] and "PATCHED" in results[3], results[3]


def test_independent_calls_run_together_around_a_command(tmp_path: Path) -> None:
    """Two calls to an MCP server that allows parallel calls, made through `tool_call`, each wait for the other: they
    meet only if they run at once. The reads before the command run beside them; the command runs alone."""
    config = (f"mcp_servers:\n  test:\n    command: {sys.executable}\n"
              f'    args: ["{SERVER}", "--mode", "tools,meet"]\n    supports_parallel_tool_calls: true\n')
    results = _run(tmp_path, [_bridged("mcp__test__meet"), _call("read_file", path="a.txt"),
                              _bridged("mcp__test__meet"), _call("terminal", command="echo between"),
                              _call("read_file", path="b.txt")], config)
    assert "met" in results[0] and "met" in results[2], results
    assert "1|A" in results[1] and "between" in results[3] and "1|B" in results[4], results


def test_calls_after_a_cd_are_planned_where_they_will_open_their_files(tmp_path: Path) -> None:
    """A command that moves the terminal's directory changes which file a relative path names; the calls after it are
    planned once it has run. `f.txt` written and `../sub/f.txt` read after `cd sub` are one file, so the read runs
    after the write and sees all of it (planned up front, both resolved from the old directory and looked unrelated)."""
    body = "x" * 2_000_000
    for attempt in range(3):
        results = _run(tmp_path / str(attempt), [
            _call("terminal", command="mkdir -p sub && cd sub"), _call("write_file", path="f.txt", content=body),
            _call("read_file", path="../sub/f.txt", limit=1)])
        assert '"total_lines": 1' in results[2] and '"file_size": 2000000' in results[2], results[2][:300]


def test_writes_in_one_reply_keep_their_bytes_results_and_one_checkpoint(tmp_path: Path) -> None:
    """Writers to different files now run together. Each lands whole, the model reads the results in the order it
    wrote the calls, and `--checkpoints` takes one snapshot before the first write (`main` runs the same calls as one
    parallel batch)."""
    from hermes.agent.checkpoints import CheckpointStore
    from hermes.core.home import Home

    for attempt in range(3):
        root = tmp_path / str(attempt)
        results = _run(root, [_call("write_file", path="one.txt", content="ONE\n"),
                              _call("write_file", path="two.txt", content="TWO\n"),
                              _call("patch", path="a.txt", old_string="A", new_string="AA")], flags=("--checkpoints",))
        assert '"bytes_written": 4' in results[0] and "one.txt" in results[0], results
        assert '"bytes_written": 4' in results[1] and "two.txt" in results[1], results
        assert '"success": true' in results[2] and "a.txt" in results[2], results
        work = root / "work"
        assert ((work / "one.txt").read_text(), (work / "two.txt").read_text(), (work / "a.txt").read_text()) \
            == ("ONE\n", "TWO\n", "AA\n")
        environ = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        (taken,) = CheckpointStore.of(Home.at(root / "home"), {**environ, "HERMES_HOME": str(root / "home")}) \
            .checkpoints(work)
        assert taken.reason, taken
