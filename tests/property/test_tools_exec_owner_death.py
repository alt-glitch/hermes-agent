"""Owned background work: a process whose owner died still reaches exactly one finished state.

Bug class (`plans/product.md` §5, the operator's "owned background work"): `main`'s `recover_from_checkpoint`
drops a dead owner's entries from `processes.json` when their pid is gone, recording nothing, so a
`process_manage poll` for the id answers "not found" and the run's end is never told. Here `recover` turns each
such entry into one receipt, `Lost(owner_died)`, never over a receipt that already says how it ended, and leaves
entries of a live owner and processes still running alone. Real pids: a reaped child is a dead pid, this test's
own parent a live one.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core.background import Lost, Signalled, from_receipt
from hermes.core.units import EpochSeconds
from hermes.tools.exec.processes import recover


def _dead_pid() -> int:
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


DEAD, ALIVE = _dead_pid(), os.getppid()

entries = st.lists(st.tuples(st.sampled_from(["dead", "alive"]), st.sampled_from(["dead", "alive", "sandbox"]),
                             st.booleans()), max_size=6)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(entries)
def test_a_dead_owners_processes_each_reach_one_end(rows: list[tuple[str, str, bool]]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        results = home / "logs" / "process-results"
        results.mkdir(parents=True)
        written: list[dict[str, Any]] = []
        for n, (owner, child, finished_before) in enumerate(rows):
            ident = f"proc_{n:012x}"
            written.append({"session_id": ident, "command": "sleep 1", "pid": DEAD if child == "dead" else ALIVE,
                            "pid_scope": "sandbox" if child == "sandbox" else "host",
                            "owner_pid": DEAD if owner == "dead" else ALIVE, "started_at": 1.0})
            if finished_before:  # it ended and was recorded before the crash; the checkpoint lagged
                (results / f"{ident}.json").write_text(json.dumps({
                    "id": ident, "exit_code": -15, "completion_reason": "killed",
                    "termination_source": "process.kill"}))
        (home / "processes.json").write_text(json.dumps(written))
        first = recover(home)
        second = recover(home)
        left = {row["session_id"] for row in json.loads((home / "processes.json").read_text())}
        assert second == []
        for n, (owner, child, finished_before) in enumerate(rows):
            ident = f"proc_{n:012x}"
            settles = owner == "dead" and child != "alive"
            assert (ident in first) == settles and (ident in left) != settles
            receipt = results / f"{ident}.json"
            if settles or finished_before:
                data = json.loads(receipt.read_text())
                state = from_receipt(data["exit_code"], data["completion_reason"], data["termination_source"],
                                     EpochSeconds(0.0))
                expected = Signalled if finished_before else Lost
                assert isinstance(state, expected)
                if isinstance(state, Lost):
                    assert state.cause == "owner_died"
            else:
                assert not receipt.exists()


def test_recovery_masks_old_checkpoints_and_leaves_invalid_ids_alone(tmp_path: Path) -> None:
    key = "sk-proj-" + "Q7f2" * 10
    entry = {"command": "echo " + key, "owner_pid": DEAD, "pid": DEAD}
    broken = dict(entry, session_id="proc_bad")
    ident = "proc_000000000001"
    checkpoint = tmp_path / "processes.json"
    checkpoint.write_text(json.dumps([broken, dict(entry, session_id=ident)]))
    assert recover(tmp_path) == [ident]
    assert json.loads(checkpoint.read_text()) == [broken]
    receipt = tmp_path / "logs" / "process-results" / f"{ident}.json"
    assert key not in receipt.read_text()
    assert list(receipt.parent.iterdir()) == [receipt]
