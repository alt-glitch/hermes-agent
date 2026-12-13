#!/usr/bin/env python3
"""Count, per package, the places where the Python tree gives up on its types; hold the counts to a
baseline that can only shrink.

    python3 scripts/lint/py_types.py               # table of counts per package, and per 1,000 lines
    python3 scripts/lint/py_types.py --check       # exit 1 when a count is above the baseline
    python3 scripts/lint/py_types.py --ratchet     # lower the baseline to today's counts (never raises it)
    python3 scripts/lint/py_types.py --files PKG   # the files of PKG with their counts, worst first
    python3 scripts/lint/py_types.py --reset       # overall lead only, at a merge: today's counts as the baseline

What is counted (by reading the syntax tree, so strings and comments never count):

- `any`: every use of the name `Any` (annotations, aliases, `cast(Any, ...)`; the `Any` inside each `any_map` too).
- `any_map`: `dict[str, Any]`, `Mapping[str, Any]`, `MutableMapping[str, Any]` (and `Dict`): a bag of keys
  read by name past the boundary that should have parsed it.
- `cast`: calls to `cast(...)`: the checker is told, not shown.
- `ignore`: `# type: ignore` and `# ty: ignore` comments.
- `bare_id`: parameters annotated `str` (or `str | None`) whose name says id (`session_id`, `uid`, ...).
- `bare_path`: parameters annotated `str` whose name says path (`path`, `cwd`, `home`, `*_dir`, `*_file`).
- `bare_time`: parameters annotated `int`/`float` whose name says time (`*_at`, `timeout`, `*_ms`, `seconds`).
- `bare_size`: parameters annotated `int` whose name says size (`*_bytes`, `*_size`, `max_chars`).
- `optional_bag`: dataclasses with three or more `X | None` fields: usually variants that want a tagged union.
  Not counted: the update requests declared by name in `py_types.toml` `[patch_types]`, where every absent field
  means "leave unchanged" (a different, legitimate shape). Each entry carries its reason; `--check` also fails on
  an entry without one, or one that names no counted bag any more.
- `brand_call`: a kernel brand called directly (`SessionId(x)`, `Seconds(x)`, `HomePath(p)`) outside `hermes.core`
  and `hermes.store`, or a platform id brand of the plugin SDK (`ChatId(x)`, `PlatformMessageId(x)`) outside
  `hermes_plugin/ids.py`: the way around the validating function (`ids.session_id(x)`, `units.seconds(x)`,
  `hermes_plugin.ids.chat_id(x)`).
- `newtype`: uses of `NewType` (reported, not ratcheted: more is better).

The baseline (`scripts/lint/py_types_baseline.json`) is per package and per count. `--check` (run by
`tests/integration/test_core_type_ratchet.py`) fails when any count rises; `--ratchet` writes the minimum of
the baseline and today. So a change that adds an `Any` must remove one in the same package. `--reset` exists for
one case only: the overall lead merging branches that were cut before a count existed takes the merged tree's
counts once, in the merge commit, and says so in its message.
"""

import argparse
import ast
import io
import json
import re
import sys
import tokenize
import tomllib
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BASELINE = REPO / "scripts" / "lint" / "py_types_baseline.json"
CONFIG = REPO / "scripts" / "lint" / "py_types.toml"
ROOTS = (REPO / "src", REPO / "sdk" / "python" / "src")

RATCHETED = ("any", "any_map", "cast", "ignore", "bare_id", "bare_path", "bare_time", "bare_size", "optional_bag",
             "brand_call")
REPORTED = (*RATCHETED, "newtype")

_ID = re.compile(r"(^|_)(id|ids|uid|key_id)$")
_PATH = re.compile(r"(^|_)(path|cwd|dir|directory|file|filename|home|root)$")
_TIME = re.compile(r"(^|_)(at|time|timestamp|timeout|deadline|delay|interval|seconds|secs|ms|ttl|age|epoch)$")
_SIZE = re.compile(r"(^|_)(bytes|size|max_chars|max_bytes|kb|mb)$")
_MAPS = frozenset({"dict", "Dict", "Mapping", "MutableMapping"})
# The kernel's brands (hermes.core.ids, units, layout): made by their checking functions only.
BRANDS = frozenset({"SessionId", "MessageId", "MessageUid", "TurnId", "ToolCallId", "ProviderId", "ModelId", "JobId",
                    "TaskId", "Seconds", "Millis", "EpochSeconds", "EpochMillis", "ByteCount", "HomePath",
                    "ChatId", "ThreadId", "UserId", "PlatformMessageId"})
TRUSTED = frozenset({"hermes.core", "hermes.store"})
# The plugin SDK's platform ids are made by their checking functions in this one module.
TRUSTED_FILES = frozenset({REPO / "sdk" / "python" / "src" / "hermes_plugin" / "ids.py"})


def load_patch_types(path: Path = CONFIG) -> dict[str, str]:
    """`[patch_types]`: `"module:Class" = "reason"`, the update requests not counted as bags."""
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {str(k): str(v) for k, v in raw.get("patch_types", {}).items()}


PATCH_TYPES = load_patch_types()


def module_of(path: Path) -> str:
    """`hermes.rpc.methods` for `src/hermes/rpc/methods.py`; "" outside the tree."""
    for root in ROOTS:
        if path.is_relative_to(root):
            parts = list(path.relative_to(root).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            return ".".join(parts)
    return ""


def package_of(path: Path) -> str:
    """`hermes.core` for `src/hermes/core/...`, `pm` for `src/pm/...`, `hermes_plugin` for the SDK."""
    for root in ROOTS:
        if path.is_relative_to(root):
            parts = path.relative_to(root).parts
            if parts[0] == "hermes" and len(parts) > 2:
                return f"hermes.{parts[1]}"
            return parts[0].removesuffix(".py")
    raise ValueError(path)


def _name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_any(node: ast.expr) -> bool:
    return _name(node) == "Any"


def _plain(annotation: ast.expr | None) -> str | None:
    """`str`, `int` or `float` when the annotation is that type, alone or with `| None`."""
    if annotation is None:
        return None
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        sides = [annotation.left, annotation.right]
        rest = [s for s in sides if not (isinstance(s, ast.Constant) and s.value is None)]
        if len(rest) == 1:
            return _plain(rest[0])
        return None
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return _plain(ast.parse(annotation.value, mode="eval").body)
        except SyntaxError:
            return None
    name = _name(annotation)
    return name if name in ("str", "int", "float") else None


def _optional(annotation: ast.expr) -> bool:
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        return any(isinstance(s, ast.Constant) and s.value is None for s in (annotation.left, annotation.right))
    if isinstance(annotation, ast.Subscript):
        return _name(annotation.value) == "Optional"
    return False


def _is_dataclass(node: ast.ClassDef) -> bool:
    for deco in node.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        if _name(target) == "dataclass":
            return True
    return False


class _Counter(ast.NodeVisitor):
    def __init__(self, trusted: bool = False, module: str = "", patch_types: frozenset[str] = frozenset()) -> None:
        self.counts: Counter[str] = Counter()
        self.trusted = trusted
        self.module = module
        self.patch_types = patch_types
        self.classes: list[str] = []
        self.patches_seen: set[str] = set()  # declared patch types found here as bags (not counted)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        return  # importing `Any` is not a use

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "Any":
            self.counts["any"] += 1
        elif node.id == "NewType":
            self.counts["newtype"] += 1

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == "Any":
            self.counts["any"] += 1
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if _name(node.value) in _MAPS and isinstance(node.slice, ast.Tuple) and len(node.slice.elts) == 2:
            key, value = node.slice.elts
            if _name(key) == "str" and _is_any(value):
                self.counts["any_map"] += 1
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _name(node.func)
        if name == "cast":
            self.counts["cast"] += 1
        elif name in BRANDS and not self.trusted:
            self.counts["brand_call"] += 1
        self.generic_visit(node)

    def _arguments(self, args: ast.arguments) -> None:
        for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs):
            kind = _plain(arg.annotation)
            name = arg.arg.lower()
            if kind == "str" and _ID.search(name):
                self.counts["bare_id"] += 1
            elif kind == "str" and _PATH.search(name):
                self.counts["bare_path"] += 1
            elif kind in ("int", "float") and _TIME.search(name):
                self.counts["bare_time"] += 1
            elif kind == "int" and _SIZE.search(name):
                self.counts["bare_size"] += 1

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._arguments(node.args)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._arguments(node.args)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.classes.append(node.name)
        if _is_dataclass(node):
            optional = sum(1 for item in node.body if isinstance(item, ast.AnnAssign) and _optional(item.annotation))
            qualified = f"{self.module}:{'.'.join(self.classes)}"
            if optional >= 3 and qualified in self.patch_types:
                self.patches_seen.add(qualified)
            elif optional >= 3:
                self.counts["optional_bag"] += 1
        self.generic_visit(node)
        self.classes.pop()


def _ignores(source: str) -> int:
    found = 0
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT and re.search(r"\b(type|ty):\s*ignore", token.string):
                found += 1
    except tokenize.TokenError, SyntaxError:
        pass
    return found


def _scan(path: Path, trusted: bool | None, patch_types: frozenset[str],
          module: str | None = None) -> tuple[_Counter, int]:
    source = path.read_text(encoding="utf-8")
    if trusted is None:
        try:
            trusted = package_of(path) in TRUSTED or path.resolve() in TRUSTED_FILES
        except ValueError:
            trusted = False
    visitor = _Counter(trusted, module_of(path) if module is None else module, patch_types)
    visitor.visit(ast.parse(source, filename=str(path)))
    visitor.counts["ignore"] += _ignores(source)
    return visitor, source.count("\n")


def count_file(path: Path, *, trusted: bool | None = None, patch_types: frozenset[str] | None = None,
               module: str | None = None) -> tuple[Counter[str], int]:
    """The counts of one file; `module` overrides the name its path gives (for a file outside the tree)."""
    visitor, lines = _scan(path, trusted, frozenset(PATCH_TYPES) if patch_types is None else patch_types, module)
    return visitor.counts, lines


def patch_type_problems(patch_types: dict[str, str] = PATCH_TYPES) -> list[str]:
    """Entries of `[patch_types]` with no reason, or that name no dataclass counted as a bag."""
    seen: set[str] = set()
    for path in files():
        visitor, _ = _scan(path, None, frozenset(patch_types))
        seen |= visitor.patches_seen
    problems = [f"py_types.toml: patch type {name} has no reason" for name, why in patch_types.items()
                if not why.strip()]
    problems += [f"py_types.toml: patch type {name} names no dataclass with three or more optional fields"
                 for name in sorted(set(patch_types) - seen)]
    return problems


def files() -> list[Path]:
    found: list[Path] = []
    for root in ROOTS:
        found += [p for p in root.rglob("*.py") if "__pycache__" not in p.parts and ".egg-info" not in str(p)]
    return sorted(found)


def measure() -> tuple[dict[str, Counter[str]], Counter[str], dict[Path, Counter[str]]]:
    per_package: dict[str, Counter[str]] = {}
    lines: Counter[str] = Counter()
    per_file: dict[Path, Counter[str]] = {}
    for path in files():
        counts, n = count_file(path)
        package = package_of(path)
        per_package.setdefault(package, Counter()).update(counts)
        lines[package] += n
        per_file[path] = counts
    return per_package, lines, per_file


def table(per_package: dict[str, Counter[str]], lines: Counter[str]) -> str:
    head = f"{'package':<18}{'lines':>8}" + "".join(f"{k:>13}" for k in REPORTED) + f"{'any/kloc':>10}"
    rows = [head]
    total: Counter[str] = Counter()
    for package in sorted(per_package):
        counts = per_package[package]
        total.update(counts)
        per_k = 1000 * (counts["any"] + counts["any_map"]) / max(lines[package], 1)
        rows.append(f"{package:<18}{lines[package]:>8}" + "".join(f"{counts[k]:>13}" for k in REPORTED)
                    + f"{per_k:>10.1f}")
    n = sum(lines.values())
    rows.append(f"{'total':<18}{n:>8}" + "".join(f"{total[k]:>13}" for k in REPORTED)
                + f"{1000 * (total['any'] + total['any_map']) / max(n, 1):>10.1f}")
    return "\n".join(rows)


def load_baseline() -> dict[str, dict[str, int]]:
    if not BASELINE.exists():
        return {}
    raw = json.loads(BASELINE.read_text(encoding="utf-8"))
    return {pkg: {k: int(v) for k, v in counts.items()} for pkg, counts in raw.items()}


def over_baseline(per_package: dict[str, Counter[str]]) -> list[str]:
    baseline = load_baseline()
    problems = []
    for package, counts in sorted(per_package.items()):
        allowed = baseline.get(package, {})
        for key in RATCHETED:
            if counts[key] > allowed.get(key, 0):
                problems.append(f"{package}: {key} {counts[key]} > baseline {allowed.get(key, 0)}")
    return problems


def ratchet(per_package: dict[str, Counter[str]]) -> dict[str, dict[str, int]]:
    baseline = load_baseline()
    lowered: dict[str, dict[str, int]] = {}
    for package, counts in sorted(per_package.items()):
        old = baseline.get(package)
        # A package or a count that is new to the baseline starts from today's value.
        lowered[package] = {k: counts[k] if old is None or k not in old else min(old[k], counts[k]) for k in RATCHETED}
    return lowered


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 when a count is above the baseline")
    ap.add_argument("--ratchet", action="store_true", help="lower the baseline to today's counts")
    ap.add_argument("--files", metavar="PACKAGE", help="per-file counts of one package, worst first")
    ap.add_argument("--json", action="store_true", help="counts per package as JSON")
    ap.add_argument("--reset", action="store_true", help="overall lead, at a merge only: today's counts as baseline")
    ns = ap.parse_args()
    per_package, lines, per_file = measure()
    if ns.files:
        rows = [(p, c) for p, c in per_file.items() if package_of(p) == ns.files]
        rows.sort(key=lambda r: -(r[1]["any"] + r[1]["any_map"]))
        for path, counts in rows:
            shown = " ".join(f"{k}={counts[k]}" for k in REPORTED if counts[k])
            print(f"{path.relative_to(REPO)}: {shown}")
        return 0
    if ns.json:
        print(json.dumps({p: {k: c[k] for k in REPORTED} | {"lines": lines[p]} for p, c in sorted(per_package.items())},
                         indent=1))
        return 0
    if ns.reset:
        today = {p: {k: c[k] for k in RATCHETED} for p, c in sorted(per_package.items())}
        BASELINE.write_text(json.dumps(today, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"reset {BASELINE.relative_to(REPO)} to today's counts")
        return 0
    if ns.ratchet:
        BASELINE.write_text(json.dumps(ratchet(per_package), indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE.relative_to(REPO)}")
        return 0
    if ns.check:
        problems = over_baseline(per_package) + patch_type_problems()
        for line in problems:
            print(line)
        if problems:
            print("A count rose above scripts/lint/py_types_baseline.json: type the value instead "
                  "(see src/hermes/core/README.md, 'Types').")
        return 1 if problems else 0
    print(table(per_package, lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
