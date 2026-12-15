"""Which undelivered background results are too old to replay, decided as `main` decides at start-up: the same
`state.db` rows (pending results completed, or only dispatched, between 40 and 56 hours ago) end `dropped` or stay
pending alike after `main`'s `agent.subagents.background.restore_undelivered_completions` and after the rewrite's
`DelegationLedger.drop_unreplayable` (each on its own copy of one home the rewrite wrote).

Ages keep ten minutes away from the 48-hour line so the two processes' clocks never decide differently.
"""

import json
import random
import shutil
import time
from contextlib import closing
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.store import open_state
from hermes.store.delegations import DelegationLedger

MAIN = (
    "import json, sqlite3, sys, os\n"
    "from agent.subagents.background import restore_undelivered_completions\n"
    "json.load(sys.stdin)\n"
    "offered = []\n"
    "class Queue:\n"
    "    def put(self, event):\n"
    "        offered.append(event)\n"
    "restore_undelivered_completions(Queue())\n"
    "conn = sqlite3.connect(os.path.join(os.environ['HERMES_HOME'], 'state.db'))\n"
    "print(json.dumps(dict(conn.execute('SELECT delegation_id, delivery_state FROM async_delegations'))))\n")

ORIGIN = "20261214_120000_ab12cd"


def _seed(home: Path, rng: random.Random) -> list[tuple[str, float | None, float]]:
    now = time.time()
    rows = []
    for i in range(60):
        age = rng.choice([rng.uniform(40, 47.8), rng.uniform(48.2, 56)]) * 3600
        dispatched = now - age - (0 if rng.random() < 0.5 else rng.uniform(0, 600))
        completed = None if rng.random() < 0.25 else now - age
        if completed is None:
            dispatched = now - age
        rows.append((f"deleg_{i:03d}", completed, dispatched))
    with closing(open_state(home)) as db:
        db.write(lambda conn: conn.executemany(
            "INSERT INTO async_delegations (delegation_id, origin_session, state, dispatched_at, completed_at,"
            " updated_at, event_json, result_json, delivery_state, delivery_attempts)"
            " VALUES (?, ?, 'completed', ?, ?, ?, ?, ?, 'pending', 0)",
            [(i, ORIGIN, dispatched, completed, dispatched,
              json.dumps({"type": "async_delegation_complete", "delegation_id": i, "session_id": ORIGIN}),
              json.dumps({"results": [], "goals": []})) for i, completed, dispatched in rows]))
    return rows


@requires_baseline
def test_results_past_replay_age_are_dropped_as_mains(tmp_path: Path) -> None:
    seeded = tmp_path / "seeded"
    seeded.mkdir()
    rows = _seed(seeded, random.Random(20261215))
    theirs_home, ours_home = tmp_path / "main", tmp_path / "ours"
    shutil.copytree(seeded, theirs_home)
    shutil.copytree(seeded, ours_home)
    theirs = run_baseline(MAIN, {}, home=str(theirs_home))
    with closing(open_state(ours_home)) as db:
        DelegationLedger(db).drop_unreplayable(ORIGIN)
        ours = dict(db.read(lambda conn: conn.execute("SELECT delegation_id, delivery_state FROM async_delegations")))
    assert set(theirs.values()) == {"pending", "dropped"}   # the run reaches both sides of the line
    assert ours == theirs, [(i, ours.get(i), theirs.get(i)) for i, _c, _d in rows if ours.get(i) != theirs.get(i)]
