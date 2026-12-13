"""The scale benchmark with budgets: run the drivers on a fixture and fail when an action is over its budget.

    .venv/bin/python scripts/bench/scale/fixture.py <home>                  # once: ~15 min, ~5.6 GB
    .venv/bin/python scripts/bench/scale/check.py <home> [--out DIR] [--surfaces rpc,cli,gateway,desktop]

Budgets live in `budgets.json` beside this file, per surface and action (matched by the start of the action's
name): `ms` (wall time), `queries` (statements), `repeated` (the most any one statement runs in the action: the
N+1 detector), `nodes` and `heap_mb` (desktop), and `full_scans: 0` (no SCAN of `messages` or a full-text table
without an index). Exit 1 on any breach, with one line per breach; the reports stay in --out.

Times are wall-clock on a shared host: a budget is a ceiling about twice the measured value, so load noise
passes and a change in kind (a page that reads every row again, a statement per row) does not.
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
PYTHON = REPO / ".venv" / "bin" / "python"


def run(surface: str, home: Path, out: Path) -> dict:
    report = out / f"{surface}.json"
    match surface:
        case "rpc":
            command = [str(PYTHON), str(HERE / "rpc_bench.py"), str(home), str(report)]
        case "cli":
            command = [str(PYTHON), str(HERE / "cli_bench.py"), str(home), str(report), "--runs", "3"]
        case "gateway":
            command = [str(PYTHON), str(HERE / "gateway_bench.py"), str(home), str(report)]
        case "desktop":
            command = ["xvfb-run", "-a", "bun", "--no-install", str(HERE / "desktop.ts"), str(home), str(report)]
        case _:
            raise SystemExit(f"unknown surface {surface}")
    subprocess.run(command, check=True, cwd=REPO)
    return json.loads(report.read_text())


def actions(surface: str, report: dict) -> list[dict]:
    match surface:
        case "cli" | "gateway":
            found = report["new"]
            return found["actions"] if isinstance(found, dict) else found
        case _:
            return report["actions"]


def breaches(surface: str, found: list[dict], budgets: dict[str, dict]) -> list[str]:
    out = []
    for name, budget in budgets.items():
        mine = [a for a in found if a["action"].startswith(name)]
        if not mine:
            out.append(f"{surface}: no action named {name!r} ran")
            continue
        for a in mine:
            checks = {
                "ms": a.get("ms"), "queries": a.get("queries"), "nodes": a.get("nodes"), "heap_mb": a.get("heap_mb"),
                "repeated": max(a.get("repeated", {}).values(), default=0),
                "full_scans": len(a.get("full_scans", ())),
            }
            for key, ceiling in budget.items():
                value = checks.get(key)
                if value is not None and value > ceiling:
                    out.append(f"{surface}: {a['action']}: {key} {value} > {ceiling}")
            if str(a.get("note", "")).startswith("FAILED"):
                out.append(f"{surface}: {a['action']}: {a['note']}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("home", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--surfaces", default="rpc,cli,gateway")
    args = parser.parse_args()
    out = args.out or Path(tempfile.mkdtemp(prefix="scale-check-"))
    out.mkdir(parents=True, exist_ok=True)
    budgets = json.loads((HERE / "budgets.json").read_text())
    failed: list[str] = []
    for surface in args.surfaces.split(","):
        report = run(surface, args.home, out)
        failed += breaches(surface, actions(surface, report), budgets.get(surface, {}))
    for line in failed:
        print("OVER BUDGET", line)
    print(f"{len(failed)} breaches; reports in {out}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
