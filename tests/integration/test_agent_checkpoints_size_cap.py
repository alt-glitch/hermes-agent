"""`checkpoints.max_total_size_mb` on a real store: the take path drops one round, the prune fits the store.

A store over its size cap drops the oldest snapshot of every project once when a checkpoint is taken and leaves
the repack to the periodic prune, so a tool call never waits on a full gc (main #112063). The dropped objects
stay on disk until that repack, so the next take measures the same size: before main 81bf0e9588 (#138039) it
dropped another round on every take, until each project held a single snapshot whatever `max_snapshots` said.
The prune then repacks and drops oldest snapshots round-robin until the store fits, never a project's last.
"""

import os
from pathlib import Path

from hermes.agent.checkpoints import CheckpointStore, prune
from hermes.agent.checkpoints.limits import Limits
from hermes.agent.checkpoints.shadow_git import dir_size

TAKES = 6


def _store(tmp_path: Path, cap_mb: int) -> CheckpointStore:
    return CheckpointStore(tmp_path / "checkpoints", {"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
                           Limits(max_snapshots=50, max_total_size_mb=cap_mb, max_file_size_mb=10))


def _edit(work: Path, n: int) -> None:
    (work / f"blob-{n}.bin").write_bytes(os.urandom(400 * 1024))   # incompressible: the pack grows by it


def test_takes_over_the_cap_drop_one_round_and_never_flatten_history(tmp_path: Path) -> None:
    store = _store(tmp_path, cap_mb=1)
    projects = [tmp_path / "book", tmp_path / "site"]
    for work in projects:
        work.mkdir()
    for n in range(TAKES):
        for work in projects:
            _edit(work, n)
            assert store.take(work, f"before edit {n}")
    kept = [len(store.checkpoints(work)) for work in projects]
    # one round of drops at the first take that found the store over the cap (a project with a single
    # snapshot then keeps it), none while its repack is due
    assert min(kept) == TAKES - 1 and max(kept) <= TAKES, kept
    assert dir_size(store.store) > 1024 * 1024


def test_the_prune_repacks_then_fits_the_store_keeping_each_newest_snapshot(tmp_path: Path) -> None:
    store = _store(tmp_path, cap_mb=0)
    work = tmp_path / "book"
    work.mkdir()
    for n in range(TAKES):
        _edit(work, n)
        assert store.take(work, f"before edit {n}")
    newest = store.checkpoints(work)[0]
    assert len(store.checkpoints(work)) == TAKES and dir_size(store.store) > 2 * 1024 * 1024

    result = prune(store, retention_days=0, delete_orphans=False, max_total_size_mb=1)
    left = store.checkpoints(work)
    assert result.errors == 1   # six 400 KB files are in the newest snapshot alone: the cap cannot be met
    assert [c.reason for c in left] == [newest.reason] and left[0].hash != ""

    roomy = prune(store, retention_days=0, delete_orphans=False, max_total_size_mb=50)
    assert (roomy.errors, len(store.checkpoints(work))) == (0, 1)


def test_the_prune_stops_dropping_once_the_store_fits(tmp_path: Path) -> None:
    store = _store(tmp_path, cap_mb=0)
    work = tmp_path / "book"
    work.mkdir()
    for n in range(TAKES):
        (work / "draft.bin").write_bytes(os.urandom(400 * 1024))   # each snapshot replaces the last one's bytes
        assert store.take(work, f"before edit {n}")
    result = prune(store, retention_days=0, delete_orphans=False, max_total_size_mb=1)
    kept = store.checkpoints(work)
    assert result.errors == 0 and dir_size(store.store) <= 1024 * 1024
    assert 1 <= len(kept) < TAKES and kept[0].reason == f"before edit {TAKES - 1}"
