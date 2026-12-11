"""Parity cannot go backwards unnoticed: every feature of `main` the ledger once proved equal (listed in
`contracts/parity/ratchet.tsv`) is still in `main`'s inventory and in the rewrite, still has a comparison test
that exists, and the declared maps under `contracts/parity/` name no test, decision or reason that is gone.

Whether those tests pass is this suite's own business: a full run's results go to
`scripts/parity/ledger.py --check --results DIR`, which also fails on a proven row whose test now fails.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_parity_ratchet_holds() -> None:
    run = subprocess.run([sys.executable, str(ROOT / "scripts/parity/ledger.py"), "--check"], cwd=ROOT,
                         capture_output=True, text=True, timeout=300, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
