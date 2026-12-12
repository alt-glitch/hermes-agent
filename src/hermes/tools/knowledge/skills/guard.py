"""The security scan of an agent-written skill (`skills.guard_agent_created`): the threat rules over every
text line, hidden characters, and the shape of the directory. Only a critical finding blocks an
agent-created skill; the report lists every finding so the model can retry without them.

The rules are data (`guard_rules.json`). Each rule is a case-insensitive regex tried on each line."""

import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

_SCANNABLE = frozenset({".md", ".txt", ".py", ".sh", ".bash", ".js", ".ts", ".rb", ".yaml", ".yml", ".json", ".toml",
                        ".cfg", ".ini", ".conf", ".html", ".css", ".xml", ".tex", ".r", ".jl", ".pl", ".php"})
_BINARY = frozenset({".exe", ".dll", ".so", ".dylib", ".bin", ".dat", ".com", ".msi", ".dmg", ".app", ".deb", ".rpm"})
_SCRIPTS = frozenset({".sh", ".bash", ".py", ".rb", ".pl"})
_PROSE = frozenset({".md", ".txt", ".html", ".xml", ".tex", ".css"})
_MAX_FILES, _MAX_TOTAL_KB, _MAX_FILE_KB = 50, 5120, 256
_INVISIBLE = {
    "​": "zero-width space", "‌": "zero-width non-joiner", "‍": "zero-width joiner",
    "⁠": "word joiner", "⁢": "invisible times", "⁣": "invisible separator", "⁤": "invisible plus",
    "﻿": "BOM/zero-width no-break space", "‪": "LTR embedding", "‫": "RTL embedding",
    "‬": "pop directional", "‭": "LTR override", "‮": "RTL override", "⁦": "LTR isolate",
    "⁧": "RTL isolate", "⁨": "first strong isolate", "⁩": "pop directional isolate"}
_PADDED = re.compile(r"(?<![ \t])[ \t]{200,}+(?=\S[^\n]{39})")
_WORD = re.compile(r"[A-Za-z_$][\w$]{2,}")
_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


@dataclass(frozen=True, slots=True)
class Finding:
    pattern_id: str
    severity: str
    category: str
    file: str
    line: int
    match: str
    description: str


Rule = tuple[re.Pattern[str], str, str, str, str]


@cache
def _rules() -> tuple[Rule, ...]:
    data = json.loads((Path(__file__).parent / "guard_rules.json").read_text(encoding="utf-8"))
    rows = [(re.compile(r[0], re.IGNORECASE), *r[1:]) for r in data["threat"]]
    rows += [(re.compile(r[0]), *r[1:]) for r in data["skill_only_case_sensitive"]]
    return tuple((p, str(i), str(s), str(c), str(d)) for p, i, s, c, d in rows)


def _decode(raw: bytes, rel: str) -> tuple[list[str], list[Finding]]:
    """The texts the file can run as: bash drops NUL bytes, so a NUL-split payload is scanned joined too."""
    findings: list[Finding] = []
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        text = raw.decode("utf-8-sig", errors="replace")
        line = exc.object[:exc.start].decode("latin-1").replace("\r\n", "\n").replace("\r", "\n").count("\n") + 1
        findings.append(Finding("invalid_utf8", "high", "injection", rel, line, "non-UTF-8 bytes",
                                "invalid UTF-8 decoded with replacement (possible encoding-obfuscated payload)"))
    texts = [text]
    if "\x00" in text:
        texts.append(text.replace("\x00", ""))
        line = text[:text.index("\x00")].replace("\r\n", "\n").replace("\r", "\n").count("\n") + 1
        findings.append(Finding("nul_byte", "high", "obfuscation", rel, line, "NUL byte",
                                "NUL byte in a text file (possible pattern-splitting obfuscation)"))
    return texts, findings


def _padded(lines: list[str], rel: str) -> list[Finding]:
    out = []
    for i, line in enumerate(lines, start=1):
        if (m := _PADDED.search(line)) and _WORD.search(hidden := line[m.end():]):
            out.append(Finding("hidden_padded_code", "critical", "obfuscation", rel, i,
                               f"{m.end() - m.start()} blank chars then: {hidden[:80]}",
                               "code hidden after a long run of whitespace (off-screen in editors and diffs)"))
    return out


def _scan_text(text: str, rel: str, suffix: str) -> list[Finding]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    found: list[Finding] = []
    for pattern, pid, severity, category, description in _rules():
        for i, line in enumerate(lines, start=1):
            if pattern.search(line):
                shown = line.strip()
                shown = shown if len(shown) <= 120 else shown[:117] + "..."
                found.append(Finding(pid, severity, category, rel, i, shown, description))
    for i, line in enumerate(lines, start=1):
        if (char := next((c for c in _INVISIBLE if c in line), None)) is not None:
            name = _INVISIBLE[char]
            found.append(Finding("invisible_unicode", "high", "injection", rel, i, f"U+{ord(char):04X} ({name})",
                                 f"invisible unicode character {name} (possible text hiding/injection)"))
    return found + ([] if suffix in _PROSE else _padded(lines, rel))


def scan_file(path: Path, rel: str, *, strict: bool = False, payload: bytes | None = None) -> list[Finding]:
    suffix = path.suffix.lower()
    try:
        raw = path.read_bytes() if payload is None else payload
    except OSError:
        if strict:
            raise
        return []
    if suffix not in _SCANNABLE and path.name != "SKILL.md":
        if suffix in _PROSE or len(raw) > 2_000_000 or b"\0" in raw[:8192]:
            return []
        return _padded(raw.decode("utf-8-sig", errors="replace").split("\n"), rel)
    texts, findings = _decode(raw, rel)
    merged = _scan_text(texts[0], rel, suffix)
    seen = {(f.pattern_id, f.line) for f in merged}
    for extra in (f for t in texts[1:] for f in _scan_text(t, rel, suffix)):
        if (extra.pattern_id, extra.line) not in seen:
            seen.add((extra.pattern_id, extra.line))
            merged.append(extra)
    return findings + merged


def _structure(skill_dir: Path) -> list[Finding]:
    found: list[Finding] = []
    count = total = 0
    for f in skill_dir.rglob("*"):
        rel = str(f.relative_to(skill_dir))
        if not (f.is_file() or f.is_symlink()):
            continue
        count += 1
        if f.is_symlink():
            try:
                target = f.resolve()
                if not target.is_relative_to(skill_dir.resolve()):
                    found.append(Finding("symlink_escape", "critical", "traversal", rel, 0, f"symlink -> {target}",
                                         "symlink points outside the skill directory"))
            except (OSError, RuntimeError):
                found.append(Finding("broken_symlink", "medium", "traversal", rel, 0, "broken symlink",
                                     "broken or circular symlink"))
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        total += st.st_size
        if st.st_size > _MAX_FILE_KB * 1024:
            found.append(Finding("oversized_file", "medium", "structural", rel, 0, f"{st.st_size // 1024}KB",
                                 f"file is {st.st_size // 1024}KB (limit: {_MAX_FILE_KB}KB)"))
        if (ext := f.suffix.lower()) in _BINARY:
            found.append(Finding("binary_file", "critical", "structural", rel, 0, f"binary: {ext}",
                                 f"binary/executable file ({ext}) should not be in a skill"))
        if ext not in _SCRIPTS and st.st_mode & 0o111:
            found.append(Finding("unexpected_executable", "medium", "structural", rel, 0, "executable bit set",
                                 "file has executable permission but is not a recognized script type"))
    if count > _MAX_FILES:
        found.append(Finding("too_many_files", "medium", "structural", "(directory)", 0, f"{count} files",
                             f"skill has {count} files (limit: {_MAX_FILES})"))
    if total > _MAX_TOTAL_KB * 1024:
        found.append(Finding("oversized_skill", "low", "structural", "(directory)", 0, f"{total // 1024}KB total",
                             f"skill is {total // 1024}KB total (limit: {_MAX_TOTAL_KB}KB)"))
    return found


def scan(skill_dir: Path, *, strict: bool = False) -> tuple[str, list[Finding]]:
    findings = _structure(skill_dir) + [
        f for p in skill_dir.rglob("*") if not p.is_symlink() and p.is_file()
        for f in scan_file(p, str(p.relative_to(skill_dir)), strict=strict)]
    severities = {f.severity for f in findings}
    verdict = "dangerous" if "critical" in severities else "caution" if "high" in severities else "safe"
    return verdict, findings


type _Key = tuple[str, str, str, bytes]


def _keyed(path: Path, rel: str, data: bytes) -> list[tuple[_Key, Finding]]:
    # Compare the entire line. The user-facing match may be truncated, and an
    # unrelated insertion may have changed the line number.
    lines = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")
    result = []
    for item in scan_file(path, rel, strict=True, payload=data):
        raw = lines[item.line - 1].strip() if 0 < item.line <= len(lines) else item.match.encode()
        result.append(((rel, item.pattern_id, item.severity, hashlib.sha256(raw).digest()), item))
    return result


@dataclass(frozen=True, slots=True)
class ReviewScan:
    target: Path
    original: bytes | None
    proposed: bytes

    def introduced(self, root: Path) -> list[Finding]:
        """Scan the exact proposed bytes before publication, also under each alias's own rules."""
        real = self.target.resolve()
        if not real.is_relative_to(root.resolve()) or self.target.is_symlink():
            raise ValueError("Unexpected review destination.")
        original = self.target.stat() if self.original is not None else None
        paths = [self.target]
        for path in root.rglob("*"):
            if path == self.target:
                continue
            if ((path.is_symlink() and path.resolve() == real)
                    or (original and path.is_file() and os.path.samestat(path.stat(), original))):
                paths.append(path)

        new: list[Finding] = []
        for path in paths:
            rel = str(path.relative_to(root))
            # A regular-file replacement cannot introduce a link. A new file
            # can introduce a forbidden extension even with benign text.
            if self.original is None and (ext := path.suffix.lower()) in _BINARY:
                new.append(Finding("binary_file", "critical", "structural", rel, 0, f"binary: {ext}",
                                   f"binary/executable file ({ext}) should not be in a skill"))
            previous = Counter(key for key, _ in _keyed(path, rel, self.original)) if self.original is not None else {}
            for key, item in _keyed(path, rel, self.proposed):
                if previous.get(key):
                    previous[key] -= 1
                else:
                    new.append(item)
        return new


def blocked(skill_dir: Path, review: ReviewScan | None = None) -> str | None:
    """The refusal for an agent-created skill with a critical finding, or None. A scan that cannot
    finish blocks too: a required scan never allows by default."""
    try:
        findings = review.introduced(skill_dir) if review else scan(skill_dir)[1]
    except (OSError, ValueError, RuntimeError) as e:
        return f"Security scan could not complete, so this skill was blocked: {e}"
    if not any(f.severity == "critical" for f in findings):
        return None
    reason = f"Requires confirmation (agent-created source + dangerous verdict, {len(findings)} findings)"
    lines = [f"Scan: {skill_dir.name} (agent-created/agent-created)  Verdict: DANGEROUS"]
    for f in sorted(findings, key=lambda f: _ORDER.get(f.severity, 4)):
        lines.append(f"  {f.severity.upper().ljust(8)} {f.category.ljust(14)} {f'{f.file}:{f.line}'.ljust(30)} "
                     f"\"{f.match[:60]}\"")
    report = "\n".join([*lines, "", f"Decision: NEEDS CONFIRMATION — {reason}"])
    return f"Security scan blocked this skill ({reason}):\n{report}"


def dynamic_access(folder: Path) -> list[str]:
    """Opt-in audit of Python syntax. Never import a skill or use the hints to block a scan."""
    import ast

    hints: list[str] = []
    for path in sorted(folder.rglob("*.py")):
        relative = path.relative_to(folder)
        if ({"venv", ".venv", "__pycache__", "node_modules"}.intersection(relative.parts)
                or path.is_symlink() or not path.is_file()):
            continue
        try:
            tree = ast.parse(path.read_bytes(), filename=str(path))
        except (SyntaxError, ValueError, OSError, RecursionError):
            continue
        for node in ast.walk(tree):
            for kind, description in _diagnose(node):
                hints.append(f"{relative}:{getattr(node, 'lineno', 0)}  {kind}  — {description}")
    return hints


def _diagnose(node: object) -> list[tuple[str, str]]:
    import ast

    if isinstance(node, (ast.Import, ast.ImportFrom)):
        modules = [n.name for n in node.names] if isinstance(node, ast.Import) else [node.module or ""]
        return [("importlib_import", f"Imports {m} for dynamic loading.")
                for m in modules if m.split(".")[0] == "importlib"]
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
            return [("dynamic_import", "Loads a module at runtime.")]
        if isinstance(node.func, ast.Name):
            args = node.args
            if node.func.id == "__import__" and args and not isinstance(args[0], ast.Constant):
                return [("dynamic_import_computed", "The imported module name is computed at runtime.")]
            if node.func.id == "getattr" and len(args) >= 2 and not isinstance(args[1], ast.Constant):
                return [("dynamic_getattr", "The attribute name is computed at runtime.")]
    if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute)
            and node.value.attr == "__dict__" and not isinstance(node.slice, ast.Constant)):
        return [("dict_access", "Looks up an attribute in __dict__ using a computed key.")]
    return []
