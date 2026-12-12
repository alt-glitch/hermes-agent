"""V4A patch bodies. Headers are directives only at column zero, so a patch can edit its own examples."""

import re
from dataclasses import dataclass, field
from enum import StrEnum

from hermes.tools.files.patch import SIMILARITY, _miss, replace

_BEGIN = re.compile(r"\*\*\*\s*Begin\s+Patch\s*")
_END = re.compile(r"\*\*\*\s*End\s+Patch\s*")
_OPERATION = re.compile(r"\*\*\*\s*(Update|Add|Delete|Move)\s+File:\s*(.*)")
_HINT = re.compile(r"@@\s*(.+?)\s*@@")


class Kind(StrEnum):
    ADD = "Add"
    UPDATE = "Update"
    DELETE = "Delete"
    MOVE = "Move"


@dataclass(slots=True)
class Hunk:
    hint: str = ""
    lines: list[tuple[str, str]] = field(default_factory=list)

    def apply(self, content: str, path: str, index: int) -> tuple[str, str | None]:
        source = [text for prefix, text in self.lines if prefix != "+"]
        target = [text for prefix, text in self.lines if prefix != "-"]
        if source == target:
            return content, None
        old, new = "\n".join(source), "\n".join(target)
        if not source:
            return self._insert(content, new), None
        updated, error, strategy = replace(content, old, new, False)
        if updated is not None:
            return updated, strategy if strategy in SIMILARITY else None
        miss = _miss(path, content, old, new, error or "")
        if miss.get("no_change"):
            return content, None
        label = f"'{self.hint}'" if self.hint else "(no hint)"
        raise ValueError(f"hunk {index} {label} not found — {miss['error']}")

    def _insert(self, content: str, addition: str) -> str:
        if not self.hint:
            return content.rstrip("\n") + "\n" + addition + "\n"
        start = content.find(self.hint)
        if start == -1:
            raise ValueError(f"addition-only hunk context hint '{self.hint}' not found")
        if content.find(self.hint, start + 1) != -1:
            count = sum(1 for _ in re.finditer(f"(?={re.escape(self.hint)})", content))
            raise ValueError(f"addition-only hunk context hint '{self.hint}' is ambiguous ({count} occurrences)")
        end = content.find("\n", start)
        return (content + "\n" + addition if end < 0 else
                content[:end + 1] + addition + "\n" + content[end + 1:])


@dataclass(slots=True)
class Operation:
    kind: Kind
    path: str
    destination: str = ""
    hunks: list[Hunk] = field(default_factory=list)

    def added(self) -> list[str]:
        return [text for hunk in self.hunks for prefix, text in hunk.lines if prefix == "+"]

    def changes(self) -> bool:
        return self.kind != Kind.UPDATE or any(p in "+-" for h in self.hunks for p, _ in h.lines)


def parse(body: str) -> list[Operation]:
    """Read the body inside the outer markers. A bare sequence of file directives is also legal."""
    lines = [s.removesuffix("\r") for s in body.split("\n")]
    start = 0
    end = len(lines)
    for number, line in enumerate(lines):
        if _BEGIN.fullmatch(line):
            start = number + 1
        elif _END.fullmatch(line):
            end = number
            break
    operations: list[Operation] = []
    current: Operation | None = None
    hint = ""
    hunk: Hunk | None = None
    for line in lines[start:end]:
        if header := _OPERATION.fullmatch(line):
            kind = Kind(header[1])
            raw = header[2].strip()
            src, _, dst = raw.partition("->") if kind == Kind.MOVE else (raw, "", "")
            if not src.strip():
                raise ValueError("Operation with empty file path")
            if kind == Kind.MOVE and not dst.strip():
                raise ValueError(f"MOVE {src.strip()!r}: missing destination path (expected 'src -> dst')")
            op = Operation(kind, src.strip(), dst.strip())
            operations.append(op)
            current = op if kind in (Kind.UPDATE, Kind.ADD) else None
            hint, hunk = "", None
        elif line.startswith("@@"):
            hint = match[1] if (match := _HINT.match(line)) else ""
            hunk = None
        elif current and line and not line.startswith("\\"):
            if hunk is None:
                hunk = Hunk(hint)
                current.hunks.append(hunk)
            hunk.lines.append((line[0], line[1:]) if line[0] in "+- " else (" ", line))
    for op in operations:
        if op.kind == Kind.UPDATE and not op.hunks:
            raise ValueError(f"UPDATE {op.path!r}: no hunks found")
    return operations
