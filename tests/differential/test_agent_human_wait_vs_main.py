"""Time parked on a person counts as `main` counts it: the same waits opened, closed and read at the same moments give
the same seconds in `main` (`approval/human_wait.human_wait_window` / `human_wait_seconds`, its ceiling read from
`approvals.timeout` in the home's config.yaml) and here (`hermes.tools.questions.waits.HumanWaits.for_config` on the
same config).

The fix history this pins: waits that overlap count their wall clock once (3305cfd2bb, the pending counter); an open
wait and a closed one both count at most `approvals.timeout` + 60 s (3305cfd2bb read side, 10fb01e725 close side);
two conversations never add to each other (#79719: keyed by session). Moments are given as a clock both sides read,
so nothing here sleeps.
"""

import json
import random
from contextlib import AbstractContextManager
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.config.store import ConfigStore
from hermes.tools.questions.waits import HumanWaits

MAIN = (
    "import json, sys\n"
    "from approval import human_wait\n"
    "now = [0.0]\n"
    "class Clock:\n"
    "    @staticmethod\n"
    "    def monotonic():\n"
    "        return now[0]\n"
    "human_wait.time = Clock\n"
    "out = []\n"
    "for n, steps in enumerate(json.load(sys.stdin)):\n"
    "    now[0], open_, reads = 0.0, {}, []\n"
    "    for op, who, arg in steps:\n"
    "        key = f'{n}:{who}'\n"
    "        if op == 'tick':\n"
    "            now[0] += arg\n"
    "        elif op == 'open':\n"
    "            open_[arg] = human_wait.human_wait_window(key)\n"
    "            open_[arg].__enter__()\n"
    "        elif op == 'close':\n"
    "            open_.pop(arg).__exit__(None, None, None)\n"
    "        else:\n"
    "            reads.append(human_wait.human_wait_seconds(key))\n"
    "    out.append(reads)\n"
    "print(json.dumps(out))\n")

Step = tuple[str, str, float | int]


def make_case(rng: random.Random, timeout: int) -> list[Step]:
    """A run of waits on two conversations: overlapping, nested, some held far past the ceiling."""
    steps: list[Step] = []
    open_: dict[int, str] = {}
    label = 0
    for _ in range(rng.randint(4, 40)):
        roll = rng.random()
        if roll < 0.3:
            who = rng.choice("ab")
            steps.append(("open", who, label))
            open_[label] = who
            label += 1
        elif roll < 0.5 and open_:
            wait = rng.choice(sorted(open_))
            steps.append(("close", open_.pop(wait), wait))
        elif roll < 0.8:
            far = rng.random() < 0.15
            steps.append(("tick", "", rng.choice([timeout + 61, timeout * 3, 10_000]) if far
                          else round(rng.uniform(0, 90), 3)))
        else:
            steps.append(("read", rng.choice("ab"), 0))
    steps.extend(("close", who, wait) for wait, who in open_.items())
    steps.extend(("read", who, 0) for who in "ab")
    return steps


def ours(steps: list[Step], home: Path) -> list[float]:
    now = [0.0]
    config = ConfigStore(home).load(lookup={}.get)
    waits = {who: HumanWaits.for_config(config, clock=lambda: now[0]) for who in "ab"}
    open_: dict[int, AbstractContextManager[None]] = {}
    reads: list[float] = []
    for op, who, arg in steps:
        match op:
            case "tick":
                now[0] += arg
            case "open":
                open_[int(arg)] = context = waits[who].waiting()
                context.__enter__()
            case "close":
                open_.pop(int(arg)).__exit__(None, None, None)
            case _:
                reads.append(waits[who].seconds())
    return reads


@requires_baseline
def test_waits_count_as_mains(tmp_path: Path) -> None:
    rng = random.Random(20261214)
    for timeout in (5, 300, 30):
        home = tmp_path / f"home-{timeout}"
        home.mkdir()
        (home / "config.yaml").write_text(f"approvals:\n  timeout: {timeout}\n")
        cases = [make_case(rng, timeout) for _ in range(150)]
        theirs = run_baseline(MAIN, cases, home=str(home))
        # the cases reach the ceiling and overlap
        assert any(read == timeout + 60 for reads in theirs for read in reads), timeout
        mismatches = [(steps, got, expected) for steps, expected in zip(cases, theirs, strict=True)
                      if (got := ours(steps, home)) != expected]
        assert not mismatches, (f"timeout {timeout}: {len(mismatches)} of {len(cases)} differ; first:\n"
                                + json.dumps(mismatches[0])[:4000])
