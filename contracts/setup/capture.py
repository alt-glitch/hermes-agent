"""Write `main`'s record of each setup scenario to `contracts/setup/<scenario>.txt`.

    .venv/bin/python contracts/setup/capture.py [--side main|new] [--jobs 3] [NAME ...]

The scenarios and the pty driver are in `tests/differential/test_services_setup_vs_main.py` (and the
`hermes model` ones in `test_services_model_vs_main.py`). Homes are
made under `_refs/tmp/services-setup/capture/<side>/<scenario>/` and kept for a look afterwards. With
`--side new` the rewrite's records go to `_refs/tmp/services-setup/capture/new-txt/` instead (never here).
"""

from __future__ import annotations

import argparse
import shutil
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from tests.differential.test_services_model_vs_main import CAPTURE as MODEL_SCRATCH  # noqa: E402
from tests.differential.test_services_model_vs_main import SCENARIOS as MODEL  # noqa: E402
from tests.differential.test_services_setup_vs_main import SCENARIOS, Scenario, drive, render  # noqa: E402

SCRATCH = Path("/home/dev/workspaces/_refs/tmp/services-setup/capture")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*")
    parser.add_argument("--side", default="main", choices=("main", "new"))
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    chosen = [s for s in (*SCENARIOS, *MODEL) if not args.names or s.name in args.names]

    def one(scenario: Scenario) -> str:
        scratch = MODEL_SCRATCH if scenario in MODEL else SCRATCH
        out = HERE if args.side == "main" else scratch / "new-txt"
        out.mkdir(parents=True, exist_ok=True)
        home = scratch / args.side / scenario.name
        shutil.rmtree(home, ignore_errors=True)
        try:
            text = render(scenario, drive(args.side, home, scenario), home)
        except Exception:
            return f"FAIL {scenario.name}\n{traceback.format_exc()}"
        (out / f"{scenario.name}.txt").write_text(text)
        return f"ok   {scenario.name}"

    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, 4))) as pool:
        for line in pool.map(one, chosen):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
