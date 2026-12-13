"""The doctor's output as data: `Report` collects rows and issues while the checks run; `render` prints
them in main's layout (glyph rows, `→` detail rows, `◆` section banners, the closing summary).

A check never prints: it appends to a `Report`. The whole report except the network probes is
computed before the first line is printed, so a form this build cannot answer raises `NotBuilt`
with nothing on stdout.
"""

import enum
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TextIO

RESET, BOLD, DIM = "\033[0m", "\033[1m", "\033[2m"
RED, GREEN, YELLOW, CYAN = "\033[31m", "\033[32m", "\033[33m", "\033[36m"
BOX = ("┌─────────────────────────────────────────────────────────┐",
       "│                 🩺 Hermes Doctor                        │",
       "└─────────────────────────────────────────────────────────┘")


class Kind(enum.Enum):
    OK = ("✓", GREEN)
    WARN = ("⚠", YELLOW)
    FAIL = ("✗", RED)
    INFO = ("→", CYAN)
    SECTION = ("◆", CYAN)
    RAW = ("", "raw")        # the second item only keeps the two glyph-less kinds distinct members
    PROBES = ("", "probes")


@dataclass(frozen=True, slots=True)
class Line:
    kind: Kind
    text: str = ""
    detail: str = ""
    colour: str = ""  # RAW rows: the colour main paints them in
    probes: Callable[[], Sequence[Probed]] | None = None


@dataclass(frozen=True, slots=True)
class Probed:
    """One connectivity probe's answer: its rows and the issues it adds (unless forgiven)."""

    rows: tuple[Line, ...]
    issues: tuple[str, ...] = ()
    count: bool = True
    manual: tuple[str, ...] = ()   # issues no `--fix` can repair (the live probes' failures)


@dataclass(slots=True)
class Report:
    """Rows in print order, `issues` (fixable with --fix) and `manual` ones, and how many `--fix` repaired."""

    lines: list[Line] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)
    fixed: int = 0
    fixing: bool = False   # `--fix`: the closing summary counts repairs and drops the tip

    def repaired(self, text: str, detail: str = "") -> None:
        """A `--fix` repair that worked: its row, counted in the summary."""
        self.ok(text, detail)
        self.fixed += 1

    def ok(self, text: str, detail: str = "") -> None:
        self.lines.append(Line(Kind.OK, text, detail))

    def warn(self, text: str, detail: str = "") -> None:
        self.lines.append(Line(Kind.WARN, text, detail))

    def fail(self, text: str, detail: str = "", *, issue: str | None = None, manual: str | None = None) -> None:
        self.lines.append(Line(Kind.FAIL, text, detail))
        if issue is not None:
            self.issues.append(issue)
        if manual is not None:
            self.manual.append(manual)

    def check(self, cond: object, ok: str | tuple[str, str], bad: str | tuple[str, str]) -> bool:
        """`ok` when *cond* holds, else `warn`; each side is a text or `(text, detail)`."""
        side = ok if cond else bad
        text, detail = side if isinstance(side, tuple) else (side, "")
        (self.ok if cond else self.warn)(text, detail)
        return bool(cond)

    def info(self, text: str) -> None:
        self.lines.append(Line(Kind.INFO, text))

    def section(self, title: str) -> None:
        self.lines.append(Line(Kind.SECTION, title))

    def raw(self, text: str, colour: str = "") -> None:
        self.lines.append(Line(Kind.RAW, text, colour=colour))

    def defer(self, status: str, probes: Callable[[], Sequence[Probed]]) -> None:
        """Rows computed while printing (the network probes, the only part that waits), under a
        *status* line shown while they run (none when it is empty)."""
        self.lines.append(Line(Kind.PROBES, status, probes=probes))


class Painter:
    def __init__(self, colour: bool) -> None:
        self.colour = colour

    def __call__(self, text: str, *codes: str) -> str:
        return "".join(codes) + text + RESET if self.colour and codes else text

    def row(self, line: Line) -> str:
        glyph, code = line.kind.value
        if line.kind is Kind.INFO:
            return f"    {self(glyph, code)} {line.text}"
        if line.kind is Kind.RAW:
            return self(line.text, line.colour) if line.colour else line.text
        return f"  {self(glyph, code)} {line.text}" + (f" {self(line.detail, DIM)}" if line.detail else "")


def render(report: Report, painter: Painter, out: TextIO | None = None) -> int:
    """Print *report* (running its deferred probes in place) and the summary; the exit code."""
    out = out or sys.stdout
    write = out.write
    write("\n" + "".join(painter(line, CYAN) + "\n" for line in BOX))
    for line in report.lines:
        if line.kind is Kind.SECTION:
            write("\n" + painter(f"◆ {line.text}", CYAN, BOLD) + "\n")
        elif line.kind is Kind.PROBES:
            _probes(line, painter, report, out)
        else:
            write(painter.row(line) + "\n")
    out.flush()
    return _summary(report, painter, out)


def _probes(line: Line, painter: Painter, report: Report, out: TextIO) -> None:
    """The status line stays up while the probes run; `\\r` clears it once their rows land."""
    assert line.probes is not None
    if line.text:
        out.write(f"  {painter(line.text, DIM)}")
        out.flush()
    results = line.probes()
    if line.text:
        out.write("\r" + " " * 70 + "\r")
    for probed in results:
        out.write("".join(painter.row(row) + "\n" for row in probed.rows))
        if probed.count:
            report.issues.extend(probed.issues)
        report.manual.extend(probed.manual)


def _summary(report: Report, painter: Painter, out: TextIO) -> int:
    remaining = [*report.issues, *report.manual]
    numbered = "".join(f"  {i}. {issue}\n" for i, issue in enumerate(remaining, 1))
    lines = [""]
    if report.fixing and report.fixed:
        manual = painter(f" {len(remaining)} issue(s) require manual intervention.", YELLOW, BOLD) if remaining else ""
        lines += [painter("─" * 60, GREEN), painter(f"  Fixed {report.fixed} issue(s).", GREEN, BOLD) + manual, ""]
        if remaining:
            lines.append(numbered)
    elif remaining:
        lines += [painter("─" * 60, YELLOW), painter(f"  Found {len(remaining)} issue(s) to address:", YELLOW, BOLD),
                  "", numbered]
        if report.issues and not report.fixing:
            lines.append(painter("  Tip: run 'hermes doctor --fix' to auto-fix what's possible.", DIM))
    else:
        lines += [painter("─" * 60, GREEN), painter("  All checks passed! 🎉", GREEN, BOLD)]
    lines.append("")
    out.write("\n".join(lines) + "\n")
    out.flush()
    return int(bool(remaining))
