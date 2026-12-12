"""What the latest full test run says about one test id.

Input: the directory `scripts/test/shards.py --homes DIR` wrote, or one pytest log. A stamped run requires
JUnit evidence for a pass. For a standalone log, use pytest -v or -rA to name passing tests explicitly.
Totals and the absence of a failure do not establish that a particular test ran.

A SKIPPED line names the file and line of the `skip` call. It reaches a test when the line is inside that
test's function, or inside a helper or fixture of the same file (conservative: the helper may be what every
test calls), or at module level. A whole-file id is reached only by a module-level skip.
"""

import ast
import enum
import functools
import re
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


class Outcome(enum.StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    MISSING = "missing"  # the file or function is gone: the map naming it is stale
    NOT_RUN = "not run"  # no recorded result for this test


_FAILED = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?: - .*)?$")
_SKIPPED = re.compile(r"^SKIPPED \[\d+\] ([^:]+):(\d+): (.*)$")
_PASSED = re.compile(r"^PASSED (.+\.py::.+)$")
_VERBOSE = re.compile(r"^(.+\.py::.+?)\s+(PASSED|FAILED|ERROR|SKIPPED)(?:\s+\[\s*\d+%\])?$")


@dataclass
class Results:
    source: str
    failed: set[str] = field(default_factory=set)
    skipped: list[tuple[str, int, str]] = field(default_factory=list)
    passed: set[str] = field(default_factory=set)
    skipped_nodes: set[str] = field(default_factory=set)
    totals: str = ""
    commit: str = ""  # the commit the run tested: skip lines are read against its test files

    @classmethod
    def load(cls, path: Path, repo: Path, commit: str = "") -> Results:
        logs = sorted(path.glob("shard-*.log")) if path.is_dir() else [path]
        xmls = sorted(path.glob("shard-*.xml")) if path.is_dir() else []
        stamp = path / "RUN"
        stamped = path.is_dir() and stamp.is_file()
        if stamped and not commit:
            fields = stamp.read_text(encoding="utf-8").split()
            commit = fields[0] if fields else ""
        log_only = not xmls and not stamped
        out = cls(str(path), commit=commit)
        for log in logs:
            for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
                if m := _FAILED.match(line):
                    out.failed.add(m.group(1))
                elif log_only and (m := _SKIPPED.match(line)):
                    out.skipped.append((m.group(1), int(m.group(2)), m.group(3)))
                elif log_only and (m := _PASSED.match(line)):
                    out.passed.add(m.group(1))
                elif log_only and (m := _VERBOSE.match(line)):
                    nodeid, status = m.groups()
                    if status == "PASSED":
                        out.passed.add(nodeid)
                    elif status == "SKIPPED":
                        out.skipped_nodes.add(nodeid)
                    else:
                        out.failed.add(nodeid)
                elif re.match(r"^=+ .*(passed|failed).* in [\d.]+s", line):
                    out.totals = f"{out.totals}; {line.strip('= ')}".strip("; ")
        for xml in xmls:
            for case in ET.parse(xml).getroot().iter("testcase"):
                nodeid = _nodeid(repo, case.get("classname", ""), case.get("name", ""))
                tags = {child.tag for child in case}
                if tags & {"failure", "error"}:
                    out.failed.add(nodeid)
                elif "skipped" in tags:
                    out.skipped_nodes.add(nodeid)
                else:
                    out.passed.add(nodeid)
        return out

    def outcome(self, repo: Path, test_id: str) -> Outcome:
        file, _, name = test_id.partition("::")
        span = _functions(repo / file).get(name.split("[")[0]) if name else (0, 0)
        if not (repo / file).is_file() or span is None:
            return Outcome.MISSING
        if any(_reaches(test_id, failed) for failed in self.failed):
            return Outcome.FAILED
        if any(_reaches(test_id, p) for p in self.passed):
            return Outcome.PASSED
        if any(_reaches(test_id, s) for s in self.skipped_nodes):
            return Outcome.SKIPPED
        if not self.skipped:
            return Outcome.NOT_RUN
        functions = _functions_at(repo, self.commit, file) if self.commit else _functions(repo / file)
        if not functions or (name and name.split("[")[0] not in functions):
            return Outcome.NOT_RUN  # the test did not exist in the commit the run tested
        for skip_file, line, _reason in self.skipped:
            if skip_file != file:
                continue
            owner = next((fn for fn, (a, b) in functions.items() if a <= line <= b), None)
            if owner is None or (name and (owner == name.split("[")[0] or not owner.startswith("test"))):
                return Outcome.SKIPPED
        return Outcome.NOT_RUN


def exists(repo: Path, test_id: str) -> bool:
    """The test's file, and its function when named, are in the working tree."""
    file, _, name = test_id.partition("::")
    return (repo / file).is_file() and (not name or name.split("[")[0] in _functions(repo / file))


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
    return _spans(path.read_text(encoding="utf-8", errors="replace")) if path.is_file() else {}


@functools.cache
def _functions_at(repo: Path, commit: str, file: str) -> dict[str, tuple[int, int]]:
    shown = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{file}"], capture_output=True, text=True,
                           check=False)
    return _spans(shown.stdout) if shown.returncode == 0 else {}


def _spans(text: str) -> dict[str, tuple[int, int]]:
    spans: dict[str, tuple[int, int]] = {}
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            first = min([d.lineno for d in node.decorator_list] + [node.lineno])
            spans.setdefault(node.name, (first, node.end_lineno or node.lineno))
    return spans
