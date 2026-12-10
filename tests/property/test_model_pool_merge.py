"""POOL-STATE-MERGE: the last status change of a pool row wins in auth.json, whichever process makes it.

Several ``CredentialPool`` objects stand in for processes sharing one ``auth.json``. Each holds its
own (possibly stale) view and acts on it: mark a row exhausted, reset it, add or remove a row,
reload, select. After every step the store must say what the last action on each row said.

The confirmed counterexample from the original code is pinned as its own test: pools A and B load,
B benches ``e1`` (402), then A resets ``e1``; the reset returned success but auth.json kept the bench.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from hypothesis import given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule, run_state_machine_as_test

PROVIDER = "openrouter"
POOLS = ("A", "B", "C")


def _auth_json() -> Path:
    return Path(os.environ["HERMES_HOME"]) / "auth.json"


def _seed(ids: list[str]) -> None:
    rows = [dict(id=i, label=i, auth_type="api_key", priority=n, source="manual",
                 access_token=f"sk-or-v1-{i}{'x' * 40}") for n, i in enumerate(ids)]
    _auth_json().write_text(json.dumps({"version": 1, "providers": {}, "credential_pool": {PROVIDER: rows}}))


def _stored() -> dict[str, str]:
    """Row id -> "exhausted" or "ok", as auth.json says."""
    rows = json.loads(_auth_json().read_text()).get("credential_pool", {}).get(PROVIDER, [])
    return {r["id"]: "exhausted" if r.get("last_status") in ("exhausted", "dead") else "ok" for r in rows}


def _pool():
    from agent.credential_pool import load_pool
    return load_pool(PROVIDER)


def _visible(pool, entry_id: str) -> bool:
    return any(e.id == entry_id for e in pool.entries())


class PoolProcesses(RuleBasedStateMachine):
    """Model: the last action per row (``ok``/``exhausted``), and which rows exist."""

    @initialize()
    def start(self) -> None:
        self.model = {f"e{i}": "ok" for i in range(3)}
        self.added = 0
        _seed(list(self.model))
        self.pools = {name: _pool() for name in POOLS}

    @rule(p=st.sampled_from(POOLS), i=st.integers(0, 7))
    def mark(self, p: str, i: int) -> None:
        entry_id = sorted(self.model)[i % len(self.model)] if self.model else None
        pool = self.pools[p]
        if entry_id is None or not _visible(pool, entry_id):
            return
        failed = entry_id
        nxt = pool.mark_exhausted_and_rotate(status_code=402, credential_id=failed)
        assert nxt is None or nxt.id != failed
        self.model[failed] = "exhausted"

    @rule(p=st.sampled_from(POOLS), i=st.integers(0, 7))
    def reset(self, p: str, i: int) -> None:
        entry_id = sorted(self.model)[i % len(self.model)] if self.model else None
        if entry_id is None or self.pools[p].reset_status(entry_id) is None:
            return
        self.model[entry_id] = "ok"

    @rule(p=st.sampled_from(POOLS))
    def add(self, p: str) -> None:
        from agent.credential_pool import PooledCredential
        self.added += 1
        new_id = f"n{self.added}"
        self.pools[p].add_entry(PooledCredential(
            provider=PROVIDER, id=new_id, label=new_id, auth_type="api_key", priority=0, source="manual",
            access_token=f"sk-or-v1-{new_id}{'y' * 40}"))
        self.model[new_id] = "ok"

    @precondition(lambda self: len(self.model) > 1)
    @rule(p=st.sampled_from(POOLS), i=st.integers(0, 7))
    def remove(self, p: str, i: int) -> None:
        pool = self.pools[p]
        entries = pool.entries()
        known = [e for e in entries if e.id in self.model]
        if not known:
            return
        target = known[i % len(known)]
        index = next(n for n, e in enumerate(entries, start=1) if e.id == target.id)
        removed = pool.remove_index(index)
        assert removed is not None and removed.id == target.id
        del self.model[target.id]

    @rule(p=st.sampled_from(POOLS))
    def reload(self, p: str) -> None:
        self.pools[p] = _pool()

    @rule(p=st.sampled_from(POOLS))
    def select(self, p: str) -> None:
        chosen = self.pools[p].select()
        healthy = {i for i, s in self.model.items() if s == "ok"}
        if chosen is not None:
            assert chosen.id in healthy, f"selected {chosen.id}, which the last action benched or removed"

    @invariant()
    def store_matches_last_action(self) -> None:
        if not hasattr(self, "model"):
            return
        assert _stored() == self.model


def test_last_status_action_wins_across_processes() -> None:
    run_state_machine_as_test(
        PoolProcesses, settings=settings(max_examples=40, stateful_step_count=14, deadline=None))


def test_reset_after_a_peer_bench_sticks() -> None:
    """The original counterexample: a reset from a pool loaded before the bench."""
    _seed(["e0", "e1", "e2"])
    a, b = _pool(), _pool()
    b.mark_exhausted_and_rotate(status_code=402, credential_id="e1")
    assert _stored()["e1"] == "exhausted"
    assert a.reset_status("e1") is not None
    assert _stored()["e1"] == "ok"
    assert _pool().select() is not None


def test_bench_after_a_peer_reset_sticks() -> None:
    """The mirror image: a bench from a pool that loaded before another's reset is not undone by it."""
    _seed(["e0", "e1"])
    a, b = _pool(), _pool()
    a.mark_exhausted_and_rotate(status_code=402, credential_id="e0")
    b.reset_status("e0")
    a.mark_exhausted_and_rotate(status_code=402, credential_id="e0")
    assert _stored()["e0"] == "exhausted"
    b.reset_status("e1")  # a stale pool's next write, about another row, must keep the bench
    assert _stored() == {"e0": "exhausted", "e1": "ok"}


@settings(max_examples=30, deadline=None)
@given(size=st.integers(1, 5), benched=st.sets(st.integers(0, 4)))
def test_rotation_never_returns_the_failed_entry_and_ends(size: int, benched: set[int]) -> None:
    """Marking the current entry and rotating hands out a different entry each time and runs out
    within the pool's size."""
    ids = [f"r{i}" for i in range(size)]
    _seed(ids)
    pool = _pool()
    for i in sorted(benched):
        if i < size:
            pool.mark_exhausted_and_rotate(status_code=402, credential_id=ids[i])
    current = pool.select()
    steps = 0
    seen = set()
    while current is not None:
        assert current.id not in seen
        seen.add(current.id)
        failed = current.id
        current = pool.mark_exhausted_and_rotate(status_code=402, credential_id=failed)
        assert current is None or current.id != failed
        steps += 1
        assert steps <= size
