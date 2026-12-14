"""The scale benchmark with budgets: run the drivers on a fixture and fail when an action is over its budget.

    .venv/bin/python scripts/bench/scale/fixture.py <home>                  # once: ~15 min, ~5.6 GB
    .venv/bin/python scripts/bench/scale/check.py <home> [--out DIR] [--surfaces rpc,cli,gateway,tui,desktop]

Budgets live in `budgets.json` beside this file, per surface and action (an action takes the budget whose name is
the longest start of its own): `ms` (wall time), `sql_ms` (time in SQLite: what load inflates least),
`queries` (statements), `repeated` (the most any one statement
runs in the action: the N+1 detector), `nodes` and `heap_mb` (desktop), and `full_scans: 0` (no SCAN of `messages`
or a full-text table without an index). A budget no action matched, and an action whose note says it failed, are
breaches too. Exit 1 on any breach, with one line per breach; the reports stay in --out.

Each desktop run sends one turn to the fixture's longest chat (the long reply), so the fixture grows two rows a run.

Every surface runs by default. The desktop run is an Electron E2E run: it waits until no other Electron runs on
the host (one E2E set at a time), needs `just desktop build renderer`, and takes ~5 minutes on the scale fixture.

Times are wall-clock on a shared host: a budget is a ceiling about twice the measured value, so load noise
passes and a change in kind (a page that reads every row again, a statement per row) does not.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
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
        case "tui":
            command = [str(PYTHON), str(HERE / "tui_bench.py"), str(home), str(report)]
        case "desktop":
            while subprocess.run(["pgrep", "-f", "electron/dist/electron"], capture_output=True).returncode == 0:
                time.sleep(15)  # another E2E run holds the host's one Electron slot
            command = ["xvfb-run", "-a", "bun", "--no-install", str(HERE / "desktop.ts"), str(home), str(report)]
        case _:
            raise SystemExit(f"unknown surface {surface}")
    subprocess.run(command, check=True, cwd=REPO)
    return json.loads(report.read_text())


def actions(surface: str, report: dict) -> list[dict]:
    match surface:
        case "cli" | "gateway" | "tui":
            found = report["new"]
            return found["actions"] if isinstance(found, dict) else found
        case _:
            return report["actions"]


FAILED_NOTES = ("FAILED", "NOT SHOWN")


def breaches(surface: str, found: list[dict], budgets: dict[str, dict]) -> list[str]:
    out = []
    used: set[str] = set()
    for a in found:
        if str(a.get("note", "")).startswith(FAILED_NOTES):
            out.append(f"{surface}: {a['action']}: {a['note']}")
        names = [name for name in budgets if a["action"].startswith(name)]
        if not names:
            continue
        name = max(names, key=len)
        used.add(name)
        checks = {
            "ms": a.get("ms"), "sql_ms": a.get("sql_ms"), "queries": a.get("queries"), "nodes": a.get("nodes"),
            "heap_mb": a.get("heap_mb"),
            "repeated": max(a.get("repeated", {}).values(), default=0),
            "full_scans": len(a.get("full_scans", ())),
        }
        for key, ceiling in budgets[name].items():
            value = checks.get(key)
            if value is not None and value > ceiling:
                out.append(f"{surface}: {a['action']}: {key} {value} > {ceiling}")
    out += [f"{surface}: no action named {name!r} ran" for name in budgets if name not in used]
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("home", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--surfaces", default="rpc,cli,gateway,tui,desktop")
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
