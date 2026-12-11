"""Package boundaries: what one top-level package may import from another.

Two rules, read from the tree and from `boundaries.toml` beside this file:

1. **Public surface.** A package says what other packages may use with `__all__` in its
   `__init__.py`: the names it hands out and the submodules other packages may import
   (`__all__ = ["home", "paths", "Home"]`). An import from another top-level package must walk
   only through names in `__all__`, package by package (`hermes.tools.exec.backends.docker` needs
   `exec` in `hermes.tools`'s `__all__`, `backends` in `hermes.tools.exec`'s, `docker` in
   `hermes.tools.exec.backends`'s). Once the walk reaches a plain module, any name in it that does
   not start with an underscore is fair. Inside its own top-level package a module may import
   anything.
2. **Layers.** `boundaries.toml` gives each top-level package a layer, from `ARCHITECTURE.md`.
   A package imports from its own layer or below, never above; within a layer, only along the
   edges `boundaries.toml` lists. A package that sits beside several layers (`hermes.plugins`, beside
   2 to 4) says the highest it may import with `reaches`.

Imports are every `import`, every `from ... import`, at any depth and under `TYPE_CHECKING`
too, and every string that names a module the way the code loads it by name
(`"hermes.gateway.platforms.slack:create"`, `import_module("hermes.tools.questions.types")`).

Known violations are listed by name in `boundaries-baseline.txt`; the check fails on a violation
not listed there and on a listed one that no longer occurs, so the file only shrinks.

    python3 scripts/lint/boundaries.py            # check; exit 1 on a new or stale entry
    python3 scripts/lint/boundaries.py --list     # every violation, baseline or not
    python3 scripts/lint/boundaries.py --write-baseline
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
CONFIG = HERE / "boundaries.toml"
BASELINE = HERE / "boundaries-baseline.txt"
SOURCE_ROOTS = ("src", "sdk/python/src")
_NAMED = re.compile(r"(?:hermes|pm|hermes_plugin)(?:\.[A-Za-z_]\w*)+(?::[\w.]+)?")


@dataclass(frozen=True, slots=True)
class Module:
    name: str  # dotted
    path: Path
    is_package: bool


@dataclass(frozen=True, slots=True)
class Edge:
    source: str  # the importing module
    line: int
    target: str  # the module imported
    attr: str | None  # the name taken from it (`from target import attr`), when not a module
    by_name: bool  # a string naming the module, not an import statement


@dataclass(frozen=True, slots=True)
class Violation:
    kind: str  # "private" or "layer"
    source: str
    target: str  # the module, or "module:name"
    path: Path
    line: int

    @property
    def key(self) -> str:
        return f"{self.kind} {self.source} -> {self.target}"


def discover(root: Path = ROOT) -> dict[str, Module]:
    modules: dict[str, Module] = {}
    for source_root in SOURCE_ROOTS:
        base = root / source_root
        for path in sorted(base.rglob("*.py")):
            if "egg-info" in path.parts[-2] or not _importable(path.relative_to(base)):
                continue
            parts = list(path.relative_to(base).with_suffix("").parts)
            is_package = parts[-1] == "__init__"
            if is_package:
                parts.pop()
            modules[".".join(parts)] = Module(".".join(parts), path, is_package)
    return modules


def _importable(relative: Path) -> bool:
    return all(part.isidentifier() for part in relative.with_suffix("").parts)


def component(name: str, components: frozenset[str]) -> str | None:
    """The top-level package a dotted name belongs to: the longest configured prefix."""
    parts = name.split(".")
    for end in range(len(parts), 0, -1):
        candidate = ".".join(parts[:end])
        if candidate in components:
            return candidate
    return None


def edges(module: Module, modules: dict[str, Module]) -> Iterator[Edge]:
    tree = ast.parse(module.path.read_text(encoding="utf-8"), str(module.path))
    package = module.name if module.is_package else module.name.rpartition(".")[0]
    launched = _launched(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield Edge(module.name, node.lineno, _known(alias.name, modules), None, False)
        elif isinstance(node, ast.ImportFrom):
            base = _absolute(node, package)
            for alias in node.names:
                full = f"{base}.{alias.name}"
                if full in modules:
                    yield Edge(module.name, node.lineno, full, None, False)
                else:
                    yield Edge(module.name, node.lineno, _known(base, modules), alias.name, False)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in launched:
            named = _NAMED.fullmatch(node.value)
            dotted, _, attr = node.value.partition(":")
            if named and dotted in modules:
                yield Edge(module.name, node.lineno, dotted, attr.split(".")[0] or None, True)


def _launched(tree: ast.AST) -> set[int]:
    """String constants that follow `-m` in a list or tuple: a process started, not a module imported."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.List | ast.Tuple):
            for before, after in zip(node.elts, node.elts[1:], strict=False):
                if isinstance(before, ast.Constant) and before.value == "-m" and isinstance(after, ast.Constant):
                    found.add(id(after))
    return found


def _absolute(node: ast.ImportFrom, package: str) -> str:
    if not node.level:
        return node.module or ""
    parts = package.split(".")
    base = parts[: len(parts) - node.level + 1]
    return ".".join([*base, node.module] if node.module else base)


def _known(dotted: str, modules: dict[str, Module]) -> str:
    """The longest prefix of `dotted` that is a module of ours (the rest is attribute access)."""
    parts = dotted.split(".")
    for end in range(len(parts), 0, -1):
        if ".".join(parts[:end]) in modules:
            return ".".join(parts[:end])
    return dotted


def public_names(module: Module) -> frozenset[str] | None:
    """A package's `__all__`, read without importing it; None when it declares none.

    Reads list and tuple literals, `+=` of them, and `sorted(TABLE)` / `list(TABLE)` over a module-level dict,
    list or set literal (`pm`'s lazy table)."""
    tree = ast.parse(module.path.read_text(encoding="utf-8"))
    literals: dict[str, set[str]] = {}
    names: set[str] | None = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AugAssign | ast.AnnAssign):
            target = node.target
        else:
            continue
        if not isinstance(target, ast.Name) or node.value is None:
            continue
        found = _strings(node.value)
        if target.id != "__all__":
            literals[target.id] = found
            continue
        call = node.value
        if isinstance(call, ast.Call) and call.args and isinstance(call.args[0], ast.Name):
            found = literals.get(call.args[0].id, set())
        names = (names or set()) | found if isinstance(node, ast.AugAssign) else found
    return frozenset(names) if names is not None else None


def _strings(value: ast.expr) -> set[str]:
    elements = value.keys if isinstance(value, ast.Dict) else getattr(value, "elts", [])
    return {e.value for e in elements if isinstance(e, ast.Constant) and isinstance(e.value, str)}


def private_reason(edge: Edge, owner: str, modules: dict[str, Module]) -> str | None:
    """Why `edge` reaches past `owner`'s public surface, or None when it does not."""
    walk = [*edge.target.split(".")[len(owner.split(".")) :], *([edge.attr] if edge.attr else [])]
    current = modules.get(owner)
    for step in walk:
        if current is None:
            return None
        if not current.is_package:
            return None if not step.startswith("_") else f"{current.name}.{step} is private"
        declared = public_names(current) or frozenset()
        if step not in declared:
            return f"{step!r} is not in {current.name}.__all__"
        current = modules.get(f"{current.name}.{step}")
    return None


@dataclass(frozen=True, slots=True)
class Config:
    layers: dict[str, int]
    sideways: frozenset[tuple[str, str]]
    owners: dict[str, str]
    standalone: frozenset[str]
    reaches: dict[str, int] = field(default_factory=dict)  # a package beside several layers: the highest it imports

    @property
    def components(self) -> frozenset[str]:
        return frozenset(self.layers)


def load_config(path: Path = CONFIG) -> Config:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    layers = {name: int(spec["layer"]) for name, spec in data["package"].items()}
    owners = {name: spec.get("owner", "") for name, spec in data["package"].items()}
    sideways = frozenset((a, b) for a, targets in data.get("sideways", {}).items() for b in targets)
    standalone = frozenset(name for name, spec in data["package"].items() if spec.get("standalone"))
    reaches = {name: int(spec["reaches"]) for name, spec in data["package"].items() if "reaches" in spec}
    return Config(layers, sideways, owners, standalone, reaches)


def violations(root: Path = ROOT, config: Config | None = None) -> list[Violation]:
    config = config or load_config()
    modules = discover(root)
    found: dict[str, Violation] = {}
    for module in modules.values():
        source = component(module.name, config.components)
        if source is None:
            continue
        for edge in edges(module, modules):
            owner = component(edge.target, config.components)
            if owner is None or owner == source or edge.target not in modules:
                continue
            # a name taken from a package is shown with the package; from a module, the module is enough
            by_name = edge.attr and modules[edge.target].is_package and f"{edge.target}.{edge.attr}" not in modules
            shown = f"{edge.target}:{edge.attr}" if by_name else edge.target
            if (
                source in config.standalone
                or config.layers[owner] > config.reaches.get(source, config.layers[source])
                or (config.layers[owner] == config.layers[source] and (source, owner) not in config.sideways)
            ):
                v = Violation("layer", module.name, shown, module.path, edge.line)
                found.setdefault(v.key, v)
            if private_reason(edge, owner, modules) is not None:
                v = Violation("private", module.name, shown, module.path, edge.line)
                found.setdefault(v.key, v)
    return sorted(found.values(), key=lambda v: v.key)


def read_baseline(path: Path = BASELINE) -> dict[str, str]:
    """Each allowed violation's key, with the comment that names its owner."""
    allowed: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            entry, _, comment = line.partition("#")
            if entry.strip():
                allowed[" ".join(entry.split())] = comment.strip()
    return allowed


def write_baseline(found: list[Violation], config: Config, path: Path = BASELINE) -> None:
    lines = [
        "# Known boundary violations, one per line: kind, importer -> imported, then the lead who owns the fix.",
        "# The check fails on a violation missing here and on a line here that no longer occurs:",
        "# this file only shrinks.",
    ]
    for v in found:
        owner = config.owners.get(component(v.source, config.components) or "", "")
        lines.append(f"{v.key}  # {owner}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check(root: Path = ROOT, baseline: Path = BASELINE) -> tuple[list[Violation], list[str]]:
    """(violations not in the baseline, baseline lines that no longer occur)."""
    found = violations(root)
    allowed = read_baseline(baseline)
    keys = {v.key for v in found}
    return [v for v in found if v.key not in allowed], sorted(k for k in allowed if k not in keys)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--list", action="store_true", help="print every violation, baseline or not")
    parser.add_argument("--write-baseline", action="store_true", help="record today's violations as the baseline")
    args = parser.parse_args(argv)
    if args.list or args.write_baseline:
        found = violations()
        if args.write_baseline:
            write_baseline(found, load_config())
        for v in found:
            print(f"{v.path.relative_to(ROOT)}:{v.line}: {v.key}")
        print(f"{len(found)} violations", file=sys.stderr)
        return 0
    new, stale = check()
    for v in new:
        rule = "imports a higher layer" if v.kind == "layer" else "reaches past the package's __all__"
        print(f"{v.path.relative_to(ROOT)}:{v.line}: {v.source} {rule}: {v.target}")
    for key in stale:
        print(f"{BASELINE.relative_to(ROOT)}: no longer occurs, delete the line: {key}")
    if new or stale:
        print(f"boundaries: {len(new)} new, {len(stale)} stale", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
