"""`@hermes/wire`'s own client (TypeScript, run by bun) against the real WebSocket server: every
result and event it receives passes the generated runtime shapes, a mid-turn drop and re-attach
delivers each seq once and in order, and a resent request id is answered from the ledger."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import test_rpc_conversation as conversation  # a sibling module, found through the path above

world = conversation.world  # its fixture: a temp home against the fake provider

REPO = Path(__file__).resolve().parents[2]
BUN = shutil.which("bun") or "/home/dev/ci-lab/.bun/bin/bun"


@pytest.mark.skipif(not Path(BUN).exists(), reason="bun is not installed")
def test_the_typescript_client_follows_a_turn_across_a_reconnect(world: Any) -> None:
    turn = conversation.TOOL_TURN
    home, _log = world([{"delay": 1.0, **turn[0]}, turn[1]])
    proc = subprocess.Popen([sys.executable, "-m", "hermes.rpc", "--ws", "127.0.0.1:0"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env=conversation.environ(home), cwd=home)
    try:
        assert proc.stdout is not None
        ready = json.loads(proc.stdout.readline())
        out = subprocess.run([BUN, "--no-install", str(REPO / "packages/wire/test/drive.ts"), ready["url"],
                              ready["token"]], capture_output=True, text=True, timeout=60, check=False,
                             env={"PATH": "/usr/bin:/bin", "HOME": str(home)})
        assert out.returncode == 0, out.stderr
        report = json.loads(out.stdout.strip().splitlines()[-1])
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    assert report["errors"] == []
    seqs = [frame["seq"] for frame in report["frames"]]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs))), seqs
    kinds = [frame["kind"] for frame in report["frames"]]
    assert kinds[0] == "reset" and kinds.count("turn.started") == 1
    assert set(kinds[kinds.index("turn.finished") + 1:]) <= {"session.updated"}  # its header, then the title
    assert report["receipt"]["status"] == "started" and report["again"]["duplicate"] is True
    assert report["messages"] == ["user", "assistant", "tool", "assistant"] and report["user"] is True
    assert report["listed"] == [report["session"]]
