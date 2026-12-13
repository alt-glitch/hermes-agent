"""Main's Playwright results as one line per test: spec, title, result (pass|fail|skip), seconds, commit.

    python3 -I results.py <main commit> report.json[=prefix] ...    one run's lines, to stdout
    python3 -I results.py merge OUT.tsv run.tsv ...                  OUT := OUT + runs (later wins), sorted

`spec` is the spec's path under `apps/desktop/e2e/` (a report's `prefix`, e.g. `core/`, in front of the
file name Playwright reports relative to its config's testDir). `title` is the test's own `test(...)`
title, without its describe blocks: what the desktop inventory's scenario rows carry (a title written as
a template appears once per value it was expanded with). A test retried to a pass is `pass`.
"""

import json
import sys
from pathlib import Path

HEADER = ["spec", "title", "result", "seconds", "commit"]
RESULT = {"expected": "pass", "flaky": "pass", "unexpected": "fail", "skipped": "skip"}


def walk(suite: dict, spec: str):
    spec = suite.get("file", spec)
    for child in suite.get("suites", []):
        yield from walk(child, spec)
    for case in suite.get("specs", []):
        for test in case.get("tests", []):
            seconds = sum(r.get("duration", 0) for r in test.get("results", [])) / 1000
            yield spec, case["title"], RESULT.get(test["status"], "fail"), seconds


def lines(commit: str, reports: list[str]) -> list[list[str]]:
    out = []
    for arg in reports:
        path, _, prefix = arg.partition("=")
        report = Path(path)
        data = json.loads(report.read_text()) if report.exists() else {}
        for spec, title, result, seconds in walk({"suites": data.get("suites", [])}, ""):
            out.append([prefix + spec, title, result, f"{seconds:.1f}", commit])
    return out


def read(path: Path) -> list[list[str]]:
    rows = [line.split("\t") for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    return [r for r in rows if r != HEADER]


def merge(out: Path, runs: list[Path]) -> None:
    by_test: dict[tuple[str, str], list[str]] = {}
    for path in [out, *runs]:
        for row in read(path):
            by_test[(row[0], row[1])] = row
    body = ["\t".join(HEADER)] + ["\t".join(by_test[k]) for k in sorted(by_test)]
    out.write_text("\n".join(body) + "\n")


def main() -> int:
    if sys.argv[1] == "merge":
        merge(Path(sys.argv[2]), [Path(p) for p in sys.argv[3:]])
        return 0
    print("\t".join(HEADER))
    for row in lines(sys.argv[1], sys.argv[2:]):
        print("\t".join(row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
