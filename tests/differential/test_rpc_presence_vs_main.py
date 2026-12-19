"""What a connection's presence reads after any sequence of input, reports and `away`, against `main`'s own
gateway/session_presence.py (connection level: what `active_clients()` hands a notification plugin).

The end-to-end differential (test_plugins_mobile_presence_vs_main.py) always ends with the turn's own message as the
newest input, so a report's `idle_seconds` never decides there; here it does. Seeded sequences of steps at
explicit times (a person's request on the connection, a `client.activity` report with any mix of sessions, idle
time, basis, `can_alert` and `away`, a read) run through `hermes.rpc.presence.Presence` with an injected clock and,
in one process under b.sh, through `main`'s `report()` / `ClientPresence` with its clock set to the same times
(main_presence_sequences.py). Every read must be equal: idle seconds and `can_alert`, or nothing seen.

`main`'s fix 456141668f (a newer report replaces the last one outright; only input seen by the owner never moves
its clock back) is the case a report saying the person has been idle longer than the last one exercises.
"""

import json
import operator
import os
import random
import subprocess
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from hermes.core.units import seconds
from hermes.rpc.presence import Presence

HERE = Path(__file__).resolve().parent
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not os.environ.get("HERMES_BASELINE"), reason="HERMES_BASELINE is not set")]

_STEPS = (0.0, 0.0, 0.5, 1.0, 7.0, 120.0, 301.0)
_IDLE = (0, 3, 250, 299.5, 300, 400, 5000)


def _report(rng: random.Random) -> dict[str, Any]:
    report: dict[str, Any] = {"sessions": [f"s{i}" for i in range(rng.choice((0, 0, 1, 3)))],
                              "idle_seconds": rng.choice(_IDLE), "basis": rng.choice(("system", "page"))}
    if (alert := rng.choice((None, True, False))) is not None:
        report["can_alert"] = alert
    if (away := rng.choice((None, None, None, True, False))) is not None:
        report["away"] = away
    return report


def _sequences(count: int, seed: int) -> list[list[list[Any]]]:
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        t, steps = 1000.0, []
        for _ in range(rng.randint(1, 9)):
            t += rng.choice(_STEPS)
            op = rng.choice(("input", "report", "report", "read"))
            steps.append([t, op, _report(rng) if op == "report" else None])
        steps.append([t + rng.choice(_STEPS), "read", None])
        out.append(steps)
    return out


def _ours(sequences: list[list[list[Any]]]) -> list[list[list[Any] | None]]:
    out = []
    for steps in sequences:
        now = [0.0]
        presence = Presence(clock=partial(operator.getitem, now, 0))
        reads: list[list[Any] | None] = []
        for t, op, params in steps:
            now[0] = t
            if op == "input":
                presence.input()
            elif op == "report" and params.get("away"):   # what the `client.activity` handler does with a report
                presence.away()
            elif op == "report":
                presence.reported(len(params["sessions"]), seconds(params["idle_seconds"]), params["basis"],
                                  params.get("can_alert"))
            else:
                client = presence.read("desktop")
                reads.append(None if client.idle_seconds is None else [client.idle_seconds, client.can_alert])
        out.append(reads)
    return out


def test_a_connections_presence_reads_as_mains_after_any_sequence() -> None:
    sequences = _sequences(400, seed=20261219)
    prefix = os.environ["HERMES_BASELINE"].split()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHONPATH"))}
    done = subprocess.run([*prefix, str(HERE / "main_presence_sequences.py")], input=json.dumps(sequences),
                          env=env, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    theirs = json.loads(done.stdout)
    ours = _ours(sequences)
    differing = [(steps, o, m) for steps, o, m in zip(sequences, ours, theirs, strict=True) if o != m]
    assert not differing, json.dumps(differing[:3], indent=1)
    # The sequences reach every outcome the connector distinguishes: nothing seen, alerting, not alerting, unknown.
    outcomes = {None if r is None else ("alert" if r[1] else "no-alert" if r[1] is False else "unknown")
                for reads in theirs for r in reads}
    assert outcomes == {None, "alert", "no-alert", "unknown"}
