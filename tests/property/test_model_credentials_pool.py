"""POOL-STATE-MERGE: the last acknowledged status change on a pool row (mark exhausted, mark dead,
reset) is what `auth.json` holds, whichever process's stale view made it; a remove is final
(formal/oauth_refresh, PoolStatusNew.tla: LastActionWins).

Several `Pool` views (each standing for a process with its own cache) work on one temp store:
add, mark (402, 429, a terminal 401), reset, remove, reload and pick (which counts uses and flushes
them in batches). After every step the store's status for each row equals the model's last action.

The `@example` on `test_last_action_wins_from_stale_views` is the counterexample reproduced on
`main` (bugclasses/config-auth-providers.md, `pool_interleave.py`): pools A and B are loaded; A marks
e1 exhausted with a 402; B, loaded before that, resets e1; `main` returned the cleared row but kept
`exhausted` on disk.

Also here: per-row operations on different rows commute (two orders, one store), use counts add up
whatever the order, and a rotation tries each row at most once whatever happens between tries.
"""
from __future__ import annotations

import json
import random
import shutil
import tempfile
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, consumes, invariant, rule

from hermes.model.credentials import AuthStore, Failure, Mark, Pool, Remove, Reset, RowStatus, Strategy, Use

PROVIDER = "openrouter"
NOW = 1_800_000_000.0
FAILURES = st.sampled_from([Failure(402), Failure(429), Failure(429, failure_reason="rate_limit"),
                            Failure(401, reason="invalid_grant"), Failure(500)])


def clock() -> float:
    return NOW


def expected_after_mark(previous: RowStatus | None, failure: Failure) -> RowStatus:
    return RowStatus.DEAD if previous is RowStatus.DEAD or failure.terminal() else RowStatus.EXHAUSTED


def statuses(home: Path) -> dict[str, RowStatus | None]:
    return {row.id: row.status for row in AuthStore.at(home).read().rows(PROVIDER)}


class PoolViews(RuleBasedStateMachine):
    rows = Bundle("rows")

    def __init__(self) -> None:
        super().__init__()
        self.home = Path(tempfile.mkdtemp(prefix="pool-merge-"))
        self.views = [Pool(AuthStore.at(self.home), PROVIDER, {}, clock=clock, flush_every=3) for _ in range(3)]
        self.model: dict[str, RowStatus | None] = {}
        self.removed: set[str] = set()
        self.keys = 0

    def teardown(self) -> None:
        shutil.rmtree(self.home, ignore_errors=True)

    @rule(target=rows, view=st.integers(0, 2))
    def add(self, view: int) -> str:
        self.keys += 1
        row = self.views[view].add(f"sk-test-{self.keys:04d}-key")
        self.model[row.id] = None
        return row.id

    @rule(view=st.integers(0, 2), row=rows, failure=FAILURES)
    def mark(self, view: int, row: str, failure: Failure) -> None:
        marked = self.views[view].mark(row, failure)
        if row in self.removed:
            assert marked is None
            return
        self.model[row] = expected_after_mark(self.model[row], failure)
        assert marked is not None and marked.status is self.model[row]

    @rule(view=st.integers(0, 2), row=rows)
    def reset(self, view: int, row: str) -> None:
        cleared = self.views[view].reset(row)
        if row not in self.removed:
            self.model[row] = None
            assert cleared is not None and cleared.status is None

    @rule(view=st.integers(0, 2), row=consumes(rows))
    def remove(self, view: int, row: str) -> None:
        self.views[view].remove(row)
        self.removed.add(row)
        self.model.pop(row, None)

    @rule(view=st.integers(0, 2))
    def reload(self, view: int) -> None:
        self.views[view].reload()

    @rule(view=st.integers(0, 2))
    def pick(self, view: int) -> None:
        self.views[view].select()

    @invariant()
    def store_holds_the_last_action(self) -> None:
        held = statuses(self.home)
        assert {row: held.get(row, "gone") for row in self.model} == self.model
        assert not self.removed & held.keys()


TestPoolViews = PoolViews.TestCase
TestPoolViews.settings = settings(max_examples=60, stateful_step_count=25, deadline=None)


def seeded(home: Path, count: int) -> list[str]:
    pool = Pool(AuthStore.at(home), PROVIDER, {}, clock=clock)
    return [pool.add(f"sk-seed-{i:04d}-key", label=f"e{i + 1}").id for i in range(count)]


STEP = st.tuples(st.integers(0, 1), st.sampled_from(["mark402", "mark429", "reset"]), st.integers(0, 1))


@settings(max_examples=60, deadline=None)
@given(steps=st.lists(STEP, max_size=8))
@example(steps=[(0, "mark402", 0), (1, "reset", 0)])
def test_last_action_wins_from_stale_views(steps: list[tuple[int, str, int]]) -> None:
    """Two views that only see the store when they act: each change lands on the current row."""
    with tempfile.TemporaryDirectory() as scratch:
        home = Path(scratch)
        ids = seeded(home, 2)
        views = [Pool(AuthStore.at(home), PROVIDER, {}, clock=clock) for _ in range(2)]
        last: dict[str, RowStatus | None] = dict.fromkeys(ids)
        for view, action, entry in steps:
            if action == "reset":
                views[view].reset(ids[entry])
                last[ids[entry]] = None
            else:
                views[view].mark(ids[entry], Failure(int(action[4:])))
                last[ids[entry]] = RowStatus.EXHAUSTED
            assert statuses(home) == last


OPS = st.one_of(FAILURES.map(Mark), st.just(Reset()), st.integers(1, 5).map(Use), st.just(Remove()))


def interleaving(ops: list[tuple[int, Any]], rng: random.Random) -> list[tuple[int, Any]]:
    """Another order of *ops*: uses anywhere, each row's other operations in their own order."""
    shuffled = ops[:]
    rng.shuffle(shuffled)
    queues = {entry: [op for e, op in ops if e == entry and not isinstance(op, Use)] for entry, _ in ops}
    return [(e, op if isinstance(op, Use) else queues[e].pop(0)) for e, op in shuffled]


def document(home: Path) -> dict[str, Any]:
    data = json.loads((home / "auth.json").read_text())
    data.pop("updated_at")
    return data


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(ops=st.lists(st.tuples(st.integers(0, 3), OPS), max_size=14), seed=st.integers(0, 2**32))
def test_operations_on_different_rows_commute(ops: list[tuple[int, Any]], seed: int) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        first, second = Path(scratch) / "a", Path(scratch) / "b"
        first.mkdir()
        seeded(first, 4)
        shutil.copytree(first, second, dirs_exist_ok=True)
        ids = [row.id for row in AuthStore.at(first).read().rows(PROVIDER)]
        for home, order in ((first, ops), (second, interleaving(ops, random.Random(seed)))):
            for entry, op in order:
                AuthStore.at(home).apply(PROVIDER, ids[entry], op, now=NOW)
        assert document(first) == document(second)


@settings(max_examples=80, deadline=None)
@given(count=st.integers(1, 5), strategy=st.sampled_from(list(Strategy)), data=st.data())
def test_rotation_tries_each_row_at_most_once(count: int, strategy: Strategy, data: st.DataObject) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        home = Path(scratch)
        seeded(home, count)
        pool = Pool(AuthStore.at(home), PROVIDER, {}, strategy=strategy, clock=clock, rng=random.Random(0))
        other = Pool(AuthStore.at(home), PROVIDER, {}, clock=clock)
        tried: list[str] = []
        quiet = True
        for row in pool.rotation():
            tried.append(row.id)
            assert len(tried) <= 50
            action = data.draw(st.sampled_from(["fail", "nothing", "peer_resets", "peer_adds"]))
            quiet &= action == "nothing"
            if action == "fail":
                pool.mark(row.id, Failure(429))
            elif action == "peer_resets":
                other.reload()
                for each in other.rows:
                    other.reset(each.id)
            elif action == "peer_adds":
                other.add(f"sk-added-{len(tried):04d}-key")
            pool.reload()
        assert len(tried) == len(set(tried))
        assert len(tried) <= len(AuthStore.at(home).read().rows(PROVIDER))
        if quiet:
            assert sorted(tried) == sorted(row.id for row in pool.rows)
