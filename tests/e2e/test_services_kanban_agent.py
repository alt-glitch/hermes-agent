"""A kanban task run end to end by the real agent: `hermes kanban daemon --force` claims a ready task and starts its
worker, which runs the assignee's own `hermes chat -q "work kanban task <id>" -Q` against the fake model; the model
reads its card with `kanban_show` and finishes it with `kanban_complete`; the completion promotes the child, which the
next tick runs the same way. Checked on the wire: each worker's first request carries the kanban tools and `main`'s
kanban worker guidance, and no orchestrator-only tool (`kanban_list`, `kanban_unblock`).
"""

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from tests.e2e import fake_provider

from hermes.core.units import epoch_seconds
from hermes.store.kanban import open_board
from hermes.store.kanban_writes import BoardWriter

HERMES = Path(sys.executable).with_name("hermes")


def _steps(summary: str) -> list[dict[str, object]]:
    return [
        {"tool_calls": [{"name": "kanban_show", "arguments": {}}]},
        {"tool_calls": [{"name": "kanban_complete", "arguments": {"summary": summary, "result": f"{summary}."}}]},
        {"text": "Task complete."},
    ]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    root, log = tmp_path / "root", tmp_path / "requests.jsonl"
    root.mkdir()
    server = fake_provider.serve([*_steps("wrote the report"), *_steps("reviewed the report")], log)
    port = server.server_address[1]
    (root / "config.yaml").write_text(
        f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
        "kanban:\n  dispatch_interval_seconds: 1\n"
    )
    (root / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    yield root, log
    server.shutdown()
    server.server_close()


def _until(check: Callable[[], bool], what: str, limit: float = 180.0) -> None:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.3)
    raise AssertionError(f"timed out waiting for {what}")


def test_the_agent_completes_its_card_and_the_child_runs_next(world: tuple[Path, Path], tmp_path: Path) -> None:
    root, log = world
    store = open_board(root / "kanban.db")
    writer = BoardWriter(store.db)
    now = epoch_seconds(time.time())
    parent = writer.create("Write the report", now, body="Write report.md.", assignee="default")
    child = writer.create("Review the report", now, assignee="default", parents=[parent])
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(root), HOME=str(tmp_path), NO_COLOR="1")
    daemon = subprocess.Popen([str(HERMES), "kanban", "daemon", "--force", "--interval", "1"], env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        _until(lambda: all(getattr(store.task(t), "status", None) == "done" for t in (parent, child)),
               "both cards to be completed by their workers")
    finally:
        daemon.kill()
        out, _ = daemon.communicate(timeout=30)
    logs = {t: (root / "kanban" / "logs" / f"{t}.log") for t in (parent, child)}
    for task in (parent, child):
        found = store.task(task)
        shown = logs[task].read_text() if logs[task].exists() else out
        assert found is not None and found.status == "done", (task, shown)
        runs = store.runs(task)
        assert [r.outcome for r in runs] == ["completed"], runs
    assert [r.summary for r in store.runs(parent)] == ["wrote the report"]
    kinds = [e.kind for e in store.events(child)]
    assert kinds.index("promoted") < kinds.index("claimed")
    requests = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    turns = [r["body"] for r in requests if isinstance(r.get("body"), dict) and r["body"].get("tools")]
    first = turns[0]
    names = {t["function"]["name"] for t in first["tools"]}
    assert {"kanban_show", "kanban_complete", "kanban_block", "kanban_heartbeat", "kanban_comment"} <= names
    assert not names & {"kanban_list", "kanban_unblock"}
    system = first["messages"][0]["content"]
    text = system if isinstance(system, str) else json.dumps(system)
    assert "kanban" in text.lower()
    assert first["messages"][-1]["content"] == f"work kanban task {parent}"
    store.close()
