"""One line per test from a Playwright JSON report: spec, title, result (pass|fail|skip), seconds, commit.

    python3 -I results.py results.json <main commit>

`title` is the test's own `test(...)` title (what the desktop inventory's scenario rows carry), with
its describe blocks in front when it has any, joined by " > ". A test retried to a pass is `pass`.
"""

import json
import sys
from pathlib import Path

RESULT = {"expected": "pass", "flaky": "pass", "unexpected": "fail", "skipped": "skip"}


def walk(suite: dict, path: list[str], spec: str):
    spec = suite.get("file", spec)
    for child in suite.get("suites", []):
        yield from walk(child, path + [child["title"]] if child.get("title") != child.get("file") else path, spec)
    for case in suite.get("specs", []):
        for test in case.get("tests", []):
            seconds = sum(r.get("duration", 0) for r in test.get("results", [])) / 1000
            yield Path(spec).name, " > ".join(path + [case["title"]]), RESULT.get(test["status"], "fail"), seconds


def main() -> int:
    report, commit = Path(sys.argv[1]), sys.argv[2]
    data = json.loads(report.read_text()) if report.exists() else {"suites": []}
    print("spec\ttitle\tresult\tseconds\tcommit")
    for spec, title, result, seconds in walk({"suites": data.get("suites", [])}, [], ""):
        print(f"{spec}\t{title}\t{result}\t{seconds:.1f}\t{commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
