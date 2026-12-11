"""TS04 (shared state files: a bad read must never read as "empty and permissive"), on the
checkpoints' agent-write ledger, the file that tells a safe `/rollback` which changes are the
agent's to revert and which are the user's to keep.

Over a generated history of agent writes (from two sessions sharing the store, as two processes
on one profile do), user hand edits, snapshots and ledger corruptions (a torn write, bytes that
are not UTF-8, an empty file, JSON that is not an object), a safe restore to the oldest snapshot
never changes a file whose content is not what the agent last wrote to it. The one exception is
`main`'s by design: a store whose ledger was never written (from before the ledger existed)
restores everything.

Counterexample in `main` (`_refs/tmp/agent2/ckpt/ts04_main_repro.txt`): the agent writes `a.txt`,
the user edits it, the ledger is torn; `main` reads the torn ledger as no ledger and the "safe"
restore overwrites the user's edit.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.agent.checkpoints import CheckpointStore

FILES = ("a.txt", "b.txt", "sub/c.txt")
CORRUPTIONS = {"torn": b'{"/x": {"sha256": "ab', "not-utf8": b"\xff\xfe\x00{", "empty": b"", "list": b"[]",
               "string": b'"x"'}

Agent = tuple[str, int, int]      # ("agent", session 0/1, file index)
User = tuple[str, int]            # ("user", file index)
action = st.one_of(
    st.tuples(st.just("agent"), st.integers(0, 1), st.integers(0, len(FILES) - 1)),
    st.tuples(st.just("user"), st.integers(0, len(FILES) - 1)),
    st.tuples(st.just("snapshot")),
    st.tuples(st.just("corrupt"), st.sampled_from(sorted(CORRUPTIONS))),
)


def run(history: list[tuple]) -> None:
    root = Path(tempfile.mkdtemp(prefix="ts04-", dir=os.environ.get("HERMES_TEST_TMP")))
    try:
        check(root, history)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def check(root: Path, history: list[tuple]) -> None:
    work = root / "work"
    (work / "sub").mkdir(parents=True)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(root)}
    sessions = [CheckpointStore(root / "home" / "checkpoints", environ) for _ in range(2)]
    store = sessions[0]
    agent_wrote: dict[str, bytes] = {}
    for step, act in enumerate(history):
        match act:
            case ("agent", session, i):
                (work / FILES[i]).write_bytes(f"agent {step}\n".encode())
                sessions[session].record_write(work / FILES[i])
                agent_wrote[FILES[i]] = (work / FILES[i]).read_bytes()
            case ("user", i):
                (work / FILES[i]).write_bytes(f"user {step}\n".encode())
            case ("snapshot",):
                store.take(work, "before write_file")
            case ("corrupt", kind):
                for ledger in (store.store / "ledgers").glob("*.json"):
                    ledger.write_bytes(CORRUPTIONS[kind])
    snapshots = store.checkpoints(work)
    if not snapshots:
        return
    before = {name: (work / name).read_bytes() for name in FILES if (work / name).exists()}
    store.restore(work, snapshots[-1].hash, safe=True)
    # `main`'s full restore when this project's ledger was never written (a store from before it)
    if not (store.store / "ledgers" / f"{hashlib.sha256(str(work.resolve()).encode()).hexdigest()[:16]}.json").exists():
        return
    for name, content in before.items():
        if agent_wrote.get(name) != content:
            assert (work / name).exists() and (work / name).read_bytes() == content, \
                f"{name}: the user's content was overwritten by a safe restore"


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.lists(action, min_size=1, max_size=10))
@example([("user", 0), ("snapshot",), ("agent", 0, 0), ("user", 0), ("corrupt", "torn")])   # main's
@example([("agent", 1, 0), ("snapshot",), ("agent", 0, 1), ("user", 0), ("user", 1)])
@example([("user", 0), ("agent", 0, 2), ("snapshot",), ("user", 0)])   # the ledger is not this project's
def test_ts04_an_unreadable_ledger_never_lets_a_safe_restore_overwrite_the_user(history: list[tuple]) -> None:
    run(history)
