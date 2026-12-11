"""What the latest full test run says about one test id.

Input: the directory `scripts/test/shards.py --homes DIR` wrote (`shard-*.log`, and `shard-*.xml` when the
runner wrote JUnit files), or one pytest log. A log run with `-rfEs` names every failure, error and skip but
no pass, so in a log-only run a test counts as passed when its file and function exist and no FAILED, ERROR
or SKIPPED line reaches it; JUnit files make that exact.

A SKIPPED line names the file and line of the `skip` call. It reaches a test when the line is inside that
test's function, or inside a helper or fixture of the same file (conservative: the helper may be what every
test calls), or at module level. A whole-file id is reached only by a module-level skip.
"""

import ast
import enum
import functools
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


class Outcome(enum.StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    MISSING = "missing"  # the file or function is gone: the map naming it is stale
    NOT_RUN = "not run"  # JUnit results exist and do not list it


_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$")
_SKIPPED = re.compile(r"^SKIPPED \[\d+\] ([^:]+):(\d+): (.*)$")


@dataclass
class Results:
    source: str
    failed: set[str] = field(default_factory=set)
    skipped: list[tuple[str, int, str]] = field(default_factory=list)
    passed: set[str] | None = None  # JUnit only
    totals: str = ""

    @classmethod
    def load(cls, path: Path, repo: Path) -> Results:
        logs = sorted(path.glob("shard-*.log")) if path.is_dir() else [path]
        out = cls(str(path))
        for log in logs:
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
                if m := _FAILED.match(line):
                    out.failed.add(m.group(1))
                elif m := _SKIPPED.match(line):
                    out.skipped.append((m.group(1), int(m.group(2)), m.group(3)))
                elif re.match(r"^=+ .*(passed|failed).* in [\d.]+s", line):
                    out.totals = f"{out.totals}; {line.strip('= ')}".strip("; ")
        xmls = sorted(path.glob("shard-*.xml")) if path.is_dir() else []
        if xmls:
            out.passed = set()
            for xml in xmls:
                for case in ET.parse(xml).getroot().iter("testcase"):
                    if not any(child.tag in ("failure", "error", "skipped") for child in case):
                        out.passed.add(_nodeid(repo, case.get("classname", ""), case.get("name", "")))
        return out

    def outcome(self, repo: Path, test_id: str) -> Outcome:
        file, _, name = test_id.partition("::")
        span = _functions(repo / file).get(name.split("[")[0]) if name else (0, 0)
        if not (repo / file).is_file() or span is None:
            return Outcome.MISSING
        if any(_reaches(test_id, failed) for failed in self.failed):
            return Outcome.FAILED
        if self.passed is not None:
            return Outcome.PASSED if any(_reaches(test_id, p) for p in self.passed) else Outcome.NOT_RUN
        functions = _functions(repo / file)
        for skip_file, line, _reason in self.skipped:
            if skip_file != file:
                continue
            owner = next((fn for fn, (a, b) in functions.items() if a <= line <= b), None)
            if owner is None or (name and (owner == name.split("[")[0] or not owner.startswith("test"))):
                return Outcome.SKIPPED
        return Outcome.PASSED


def _reaches(test_id: str, nodeid: str) -> bool:
    if "::" not in test_id:
        return nodeid.startswith(test_id + "::")
    if "[" in test_id:
        return nodeid == test_id
    return nodeid == test_id or nodeid.startswith(test_id + "[")


def _nodeid(repo: Path, classname: str, name: str) -> str:
    """pytest's JUnit `classname` is the file's dotted path, then any class: back to a node id."""
    parts = classname.split(".")
    for cut in range(len(parts), 0, -1):
        file = "/".join(parts[:cut]) + ".py"
        if (repo / file).is_file():
            return "::".join([file, *parts[cut:], name])
    return f"{classname}::{name}"


@functools.cache
def _functions(path: Path) -> dict[str, tuple[int, int]]:
    """Top-level and class-level functions of a test file -> (first line incl. decorators, last line)."""
    if not path.is_file():
        return {}
    spans: dict[str, tuple[int, int]] = {}
    tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            first = min([d.lineno for d in node.decorator_list] + [node.lineno])
            spans.setdefault(node.name, (first, node.end_lineno or node.lineno))
    return spans
