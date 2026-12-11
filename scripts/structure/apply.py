"""Apply the layout table (`layout.toml` beside this file) to a working tree.

    .venv/bin/python scripts/structure/apply.py            # convert this checkout
    .venv/bin/python scripts/structure/apply.py --check    # say what it would do, change nothing (exit 1 if anything)
    .venv/bin/python scripts/structure/apply.py --map src/hermes/gateway/_new.py=src/hermes/gateway/inbound/new.py

What a run does, each step a pure function of the table and the files, so a second run changes nothing and two
branches that both ran it have made the same edits:

1. Moves every file the table names with `git mv` (a row whose old path is gone and new path exists is done).
   A module named `_x.py` that the table does not name (a file added on a branch) is moved by rule: in
   `hermes` and `pm` to `x.py` in the same directory, in the plugin SDK into `hermes_plugin/_internal/`.
   `--map OLD=NEW` adds a row for this run (put a branch's new private module in the subpackage it belongs to).
2. In a moved module whose directory depth changed, `Path(__file__)...parents[N]` is shifted by the change;
   any other `__file__` use there is reported for a person to look at.
3. Rewrites every reference to an old module path in tracked text files (Python, TOML, Markdown, shell, YAML,
   JSON, TypeScript; never `contracts/` golden files or the decision logs): dotted paths in imports and strings
   (`"hermes.x.y:fn"`, `import_module(...)`, `-m`, monkeypatch targets), file paths (`src/hermes/x/_y.py`),
   `from package import _module` statements (split per new parent, and the bound name renamed in that file when
   the new name is free there), the bare module names in the old package's `__init__.py` (lazy `__getattr__`
   tables), sibling file names (`"_child.py"`), and backticked module names in the old package's docstrings.
4. Creates the `__init__.py` of each new subpackage (its docstring from the table) and adds each package's public
   submodules (the table's `[public]`) to its `__all__`.

It prints every file it moved by rule and every `__file__` use it could not adjust; those need a person.
"""

import argparse
import ast
import builtins
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
TABLE = HERE / "layout.toml"
SOURCE_ROOTS = ("src", "sdk/python/src")
SDK = "sdk/python/src/hermes_plugin"
TEXT_SUFFIXES = {
    ".py",
    ".toml",
    ".md",
    ".txt",
    ".sh",
    ".yaml",
    ".yml",
    ".json",
    ".ts",
    ".tsx",
    ".mjs",
    ".js",
    ".cfg",
    ".ini",
    ".nix",
    ".ps1",
    ".cmd",
    "",
}
# Logs record what was true when they were written; golden files are never edited; the table names old paths.
SKIP = ("contracts/", "DECISIONS.md", "decisions.tsv", "scripts/structure/layout.toml", "uv.lock", "pnpm-lock.yaml")
# ...but the reasons beside the golden files name code, and must follow it.
PROSE = ("contracts/intended/REASONS.md",)
PUBLIC_MARK = "# The submodules other packages may import (scripts/lint/boundaries.py checks it)."


def dotted(path: str) -> str | None:
    """`src/hermes/a/_b.py` -> `hermes.a._b`; a package's `__init__.py` names the package."""
    for root in SOURCE_ROOTS:
        if path.startswith(root + "/") and path.endswith(".py"):
            parts = path[len(root) + 1 : -3].split("/")
            if parts[-1] == "__init__":
                parts.pop()
            return ".".join(parts)
    return None


@dataclass
class Table:
    moves: dict[str, str]
    packages: dict[str, str]
    public: dict[str, list[str]]

    @classmethod
    def load(cls, path: Path, extra: dict[str, str]) -> Table:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls({**data["moves"], **extra}, data.get("packages", {}), data.get("public", {}))


@dataclass
class Report:
    moved: list[tuple[str, str]] = field(default_factory=list)
    by_rule: list[tuple[str, str]] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    file_uses: list[str] = field(default_factory=list)
    aliased: list[str] = field(default_factory=list)
    rewritten: list[str] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    declared: list[str] = field(default_factory=list)

    def changed(self) -> bool:
        return bool(self.moved or self.rewritten or self.created or self.declared)


class Tree:
    def __init__(self, root: Path, dry: bool) -> None:
        self.root = root
        self.dry = dry

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True).stdout

    def tracked(self) -> list[str]:
        return [p for p in self.git("ls-files", "-z").split("\0") if p]

    def exists(self, rel: str) -> bool:
        return (self.root / rel).exists()

    def move(self, old: str, new: str) -> None:
        if self.dry:
            return
        (self.root / new).parent.mkdir(parents=True, exist_ok=True)
        self.git("mv", old, new)

    def write(self, rel: str, text: str) -> None:
        if not self.dry:
            (self.root / rel).write_text(text, encoding="utf-8")

    def add(self, rel: str) -> None:
        if not self.dry:
            self.git("add", rel)


def plan_moves(tree: Tree, table: Table, report: Report) -> tuple[dict[str, str], dict[str, str]]:
    """The rows to apply now (old path still present), plus the rule rows for unnamed `_x.py` files."""
    rows = dict(table.moves)
    named = set(rows) | set(rows.values())
    # a package that moves takes along every file the table does not name (data files, a branch's new modules)
    packages = {
        o.rpartition("/")[0]: n.rpartition("/")[0]
        for o, n in rows.items()
        if o.endswith("/__init__.py") and n.endswith("/__init__.py") and o != n
    }
    for old_dir, new_dir in packages.items():
        if not (tree.root / old_dir).is_dir():
            continue
        for path in sorted((tree.root / old_dir).rglob("*")):
            rel = str(path.relative_to(tree.root))
            if path.is_dir() or "__pycache__" in rel or rel in named:
                continue
            inner = rel[len(old_dir) + 1 :]
            head, _, base = inner.rpartition("/")
            if base.endswith(".py") and base.startswith("_") and not base.startswith("__"):
                base = base[1:]
            new = f"{new_dir}/{head + '/' if head else ''}{base}"
            rows[rel] = new
            named |= {rel, new}
            report.by_rule.append((rel, new))
    for base in SOURCE_ROOTS:
        for path in sorted((tree.root / base).rglob("_*.py")):
            rel = str(path.relative_to(tree.root))
            if path.name.startswith("__") or rel in named or "/_internal/" in rel or "egg-info" in rel:
                continue
            if rel.startswith(SDK + "/"):
                new = f"{SDK}/_internal/{path.name[1:]}"
            else:
                new = str(path.with_name(path.name[1:]).relative_to(tree.root))
            rows[rel] = new
            report.by_rule.append((rel, new))
    olds, news = set(rows), list(rows.values())
    clash = olds & set(news)
    if clash:
        raise SystemExit(f"layout table: a path is both an old and a new path: {sorted(clash)[:5]}")
    # Two rows may share a destination (a module one branch renamed: `_cron.py` on one, `scheduler.py` on
    # another, both to `cron_host.py`) as long as a tree holds at most one of their sources.
    present = [n for o, n in rows.items() if tree.exists(o)]
    doubled = {n for n in present if present.count(n) > 1}
    if doubled:
        raise SystemExit(f"layout table: two present files move to the same path: {sorted(doubled)[:5]}")
    old_names = {d for o in olds if (d := dotted(o))}
    new_names = {d for n in news if (d := dotted(n))}
    for old, new in rows.items():
        if dotted(old) and dotted(old) == dotted(new):
            old_names.discard(dotted(old))
    new_packages = {n.rsplit(".", i)[0] for n in new_names for i in range(1, n.count(".") + 1)}
    reused = old_names & (new_names | new_packages)
    if reused:
        raise SystemExit(f"layout table: an old module name is reused as a new name: {sorted(reused)[:5]}")
    todo: dict[str, str] = {}
    for old, new in rows.items():
        if tree.exists(old) and tree.exists(new):
            report.conflicts.append(f"both {old} and {new} exist: merge them by hand, then run again")
        elif tree.exists(old):
            todo[old] = new
    return rows, todo


def depth(path: str) -> int:
    return path.count("/")


_PARENTS = re.compile(r"\.parents\[(\d+)\]")


def shift_parents(text: str, delta: int, rel: str, report: Report) -> str:
    """Keep `Path(__file__)...parents[N]` pointing at the same directory after a move `delta` levels down."""
    out = []
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        if "__file__" in line:
            if _PARENTS.search(line):
                line = _PARENTS.sub(lambda m: f".parents[{int(m.group(1)) + delta}]", line)
            else:
                report.file_uses.append(f"{rel}:{number}: {line.strip()}")
        out.append(line)
    return "".join(out)


@dataclass(frozen=True)
class Names:
    """Everything a rewrite needs to know about the table's module renames."""

    modules: dict[str, str]  # old dotted -> new dotted
    paths: dict[str, str]  # old path below a source root (`hermes/x/_y.py`) -> new
    by_dir: dict[str, dict[str, str]]  # old directory -> {old basename without .py -> new name relative to it}
    file_names: dict[str, dict[str, str]]  # old directory -> {"_x.py": "x.py"} for moves within the directory
    origin: dict[str, str]  # new path -> old path (for files moved)

    @classmethod
    def build(cls, rows: dict[str, str]) -> Names:
        modules, paths, by_dir, file_names, origin = {}, {}, {}, {}, {}
        for old, new in rows.items():
            origin[new] = old
            od, nd = dotted(old), dotted(new)
            if od and nd and od != nd:
                modules[od] = nd
            for root in SOURCE_ROOTS:
                if old.startswith(root + "/") and new.startswith(root + "/"):
                    paths[old[len(root) + 1 :]] = new[len(root) + 1 :]
        for old, new in rows.items():
            old_dir, _, old_base = old.rpartition("/")
            od, nd = dotted(old), dotted(new)
            if not (old_base.endswith(".py") and nd and od and od != nd) or old_base == "__init__.py":
                continue
            # the name relative to its package, where that package is now (a package can move whole)
            package = od.rpartition(".")[0]
            package = modules.get(package, package)
            relative = nd[len(package) + 1 :] if nd.startswith(package + ".") else nd
            if relative != old_base[:-3]:
                by_dir.setdefault(old_dir, {})[old_base[:-3]] = relative
            if new.rpartition("/")[0] == old_dir:
                file_names.setdefault(old_dir, {})[old_base] = new.rpartition("/")[2]
        return cls(modules, paths, by_dir, file_names, origin)


def _word_re(keys: list[str]) -> re.Pattern[str] | None:
    return re.compile(rf"(?<![\w.])({_alternation(keys)})(?!\w)") if keys else None


def _alternation(keys: list[str]) -> str:
    return "|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True))


class Rewriter:
    def __init__(self, names: Names) -> None:
        self.names = names
        self.dotted_re = _word_re(list(names.modules))
        self.path_re = _word_re(list(names.paths))

    def text(self, rel: str, text: str, report: Report) -> str:
        new = text
        if rel.endswith(".py"):
            new = self.imports(rel, new, report)
        if self.dotted_re:
            new = self.dotted_re.sub(lambda m: self.names.modules[m.group(1)], new)
        if self.path_re:
            new = self.path_re.sub(lambda m: self.names.paths[m.group(1)], new)
        old_dir = self.names.origin.get(rel, rel).rpartition("/")[0]
        local = self.names.by_dir.get(old_dir)
        if local and rel.endswith(".py"):
            names = _alternation(list(local))
            is_init = self.names.origin.get(rel, rel).endswith("/__init__.py")
            # `_x`, `_x.f`, `_x:f` can only mean the module; a plain old name (`platform`, `json`) can also be
            # the standard library's (`platform.machine()`), so only the package's own "`platform`" is renamed
            private = _alternation([k for k in local if k.startswith("_")])
            if private:
                new = re.sub(rf"(?<=`)({private})(?=[`.:(])", lambda m: local[m.group(1)], new)
            if is_init:
                new = re.sub(rf"(?<=`)({names})(?=`)", lambda m: local[m.group(1)], new)
                new = re.sub(rf"(?<=[\"'])({names})(?=[\"'])", lambda m: local[m.group(1)], new)
        siblings = self.names.file_names.get(old_dir)
        if siblings and rel.endswith(".py"):
            new = re.sub(rf"(?<=[\"'/])({_alternation(list(siblings))})(?=[\"'])", lambda m: siblings[m.group(1)], new)
        return new

    def imports(self, rel: str, text: str, report: Report) -> str:
        """`from package import _module` -> `from new_parent import module`, with the bound name renamed.

        A file that moved has its relative imports made absolute (they were relative to its old package)."""
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return text
        data = text.encode("utf-8")
        starts = [0]
        for line in data.splitlines(keepends=True):
            starts.append(starts[-1] + len(line))

        def span(node: ast.expr | ast.stmt) -> tuple[int, int]:
            end_line = node.end_lineno or node.lineno
            return starts[node.lineno - 1] + node.col_offset, starts[end_line - 1] + (node.end_col_offset or 0)

        old_rel = self.names.origin.get(rel, rel)
        moved_file = old_rel != rel
        package = dotted(old_rel) or ""
        if not old_rel.endswith("__init__.py"):
            package = package.rpartition(".")[0]
        modules = self.names.modules
        rewrites: list[tuple[ast.ImportFrom, dict[str, list[tuple[str, str | None, str | None]]]]] = []
        renames: dict[str, str] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                base = ".".join([*parts[: len(parts) - node.level + 1], *([node.module] if node.module else [])])
            # `from moved.module import name` keeps its formatting: the dotted pass rewrites the path.
            touched = any(f"{base}.{a.name}" in modules for a in node.names)
            if not touched and not (node.level and (moved_file or base in modules)):
                continue
            groups: dict[str, list[tuple[str, str | None, str | None]]] = {}
            for alias in node.names:
                target = modules.get(f"{base}.{alias.name}")
                if target is None:
                    groups.setdefault(modules.get(base, base), []).append((alias.name, alias.asname, None))
                    continue
                parent, _, name = target.rpartition(".")
                if alias.asname is None and name != alias.name:
                    renames[alias.name] = name
                groups.setdefault(parent, []).append((name, alias.asname, alias.name))
            rewrites.append((node, groups))
        if not rewrites:
            return text
        taken = _identifiers(tree) | set(dir(builtins))
        # the old name also bound another way (a field `platform: str`, a loop variable, a parameter): renaming
        # every use of it would rename those too, so the import keeps the old name with `as`
        rebound = _bound_otherwise(tree, {id(node) for node, _ in rewrites})
        blocked = {old for old, new in renames.items() if new in taken or old in rebound}
        for old in sorted(blocked):
            report.aliased.append(f"{rel}: `{renames.pop(old)} as {old}`, since that name is taken in the file")
        edits: list[tuple[int, int, str]] = []
        for node, groups in rewrites:
            lines = []
            for module, items in groups.items():
                parts = [_alias(name, asname or (old if old in blocked else None)) for name, asname, old in items]
                lines.append(f"from {module} import {', '.join(parts)}")
            edits.append((*span(node), ("\n" + " " * node.col_offset).join(lines)))
        if renames:
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in renames:
                    edits.append((*span(node), renames[node.id]))
        out = data
        for start, end, replacement in sorted(edits, key=lambda e: e[0], reverse=True):
            out = out[:start] + replacement.encode("utf-8") + out[end:]
        return out.decode("utf-8")


def _alias(name: str, asname: str | None) -> str:
    return f"{name} as {asname}" if asname else name


def _bound_otherwise(tree: ast.AST, rewritten: set[int]) -> set[str]:
    """Names the file binds other than by the `from ... import` statements being rewritten."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            names.update(node.names)
        elif isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom) and id(node) not in rewritten:
            names.update((a.asname or a.name).split(".")[0] for a in node.names)
    return names


def _identifiers(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.alias):
            names.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, ast.Global | ast.Nonlocal):
            names.update(node.names)
    return names


def ensure_packages(tree: Tree, table: Table, rows: dict[str, str], report: Report) -> None:
    """Every directory a module was moved into is a package with a docstring."""
    directories = {new.rpartition("/")[0] for new in rows.values() if new.endswith(".py")}
    for directory in sorted(directories):
        init = f"{directory}/__init__.py"
        if not (tree.root / directory).is_dir() or tree.exists(init):
            continue
        doc = table.packages.get(directory)
        if doc is None:
            doc = "TODO(structure): say what this package holds."
            report.conflicts.append(f"{init}: no docstring in layout.toml [packages]; wrote a TODO")
        tree.write(init, f'"""{doc}"""\n')
        tree.add(init)
        report.created.append(init)


def declare_public(tree: Tree, table: Table, report: Report) -> None:
    for package, names in sorted(table.public.items()):
        init = _package_init(tree, package)
        if init is None:
            continue
        text = (tree.root / init).read_text(encoding="utf-8")
        module = ast.parse(text)
        present = _children(tree.root / init)
        wanted = [n for n in names if n in present]
        declared = _declared(module)
        missing = [n for n in wanted if n not in (declared or set())]
        if not missing:
            continue
        if declared is None:
            defined = sorted(_defined(module))
            body = _format_all("__all__ =", sorted({*defined, *missing}, key=_all_key))
            new = text.rstrip("\n") + "\n\n" + body + "\n"
        elif PUBLIC_MARK in text:
            lines = text.split("\n")
            at = lines.index(PUBLIC_MARK)
            end = at + 1
            while end < len(lines) and lines[end].strip() and not lines[end].startswith("#"):
                end += 1
            current = set(re.findall(r'"([A-Za-z_]\w*)"', "\n".join(lines[at + 1 : end])))
            block = _format_all("__all__ +=", sorted(current | set(missing), key=_all_key))
            new = "\n".join([*lines[: at + 1], block, *lines[end:]])
        else:
            new = text.rstrip("\n") + "\n\n" + PUBLIC_MARK + "\n" + _format_all("__all__ +=", sorted(missing)) + "\n"
        tree.write(init, new)
        report.declared.append(f"{init}: {', '.join(missing)}")


def _all_key(name: str) -> tuple[int, str]:
    return (0 if name.isupper() else 1 if name[:1].isupper() else 2, name)


def _format_all(head: str, names: list[str]) -> str:
    one = f"{head} [{', '.join(chr(34) + n + chr(34) for n in names)}]"
    if len(one) <= 120:
        return one
    return f"{head} [\n" + "".join(f'    "{n}",\n' for n in names) + "]"


def _package_init(tree: Tree, package: str) -> str | None:
    for root in SOURCE_ROOTS:
        rel = f"{root}/{package.replace('.', '/')}/__init__.py"
        if tree.exists(rel):
            return rel
    return None


def _children(init: Path) -> set[str]:
    directory = init.parent
    found = {p.stem for p in directory.glob("*.py") if p.name != "__init__.py"}
    found |= {p.name for p in directory.iterdir() if p.is_dir() and (p / "__init__.py").exists()}
    return found


def _declared(module: ast.Module) -> set[str] | None:
    """The names `__all__` holds, None when the module has no `__all__`. Reads list and tuple literals and
    `sorted(TABLE)` / `list(TABLE)` over a module-level dict, list or set literal; any other form counts as
    present but empty, so the submodules are appended with `+=` and never replace it."""
    literals: dict[str, set[str]] = {}
    names: set[str] | None = None
    for node in module.body:
        target = (
            node.targets[0]
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            else getattr(node, "target", None)
        )
        value = getattr(node, "value", None)
        if not isinstance(target, ast.Name) or value is None:
            continue
        if target.id != "__all__":
            literals[target.id] = _strings(value)
            continue
        found = _strings(value)
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.args
            and isinstance(value.args[0], ast.Name)
        ):
            found = literals.get(value.args[0].id, set())
        names = (names or set()) | found
    return names


def _strings(value: ast.expr) -> set[str]:
    elements = value.keys if isinstance(value, ast.Dict) else getattr(value, "elts", [])
    return {e.value for e in elements if isinstance(e, ast.Constant) and isinstance(e.value, str)}


def _defined(module: ast.Module) -> set[str]:
    names = set()
    for node in module.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return {n for n in names if not n.startswith("_")}


def check_old_names(tree: Tree, todo: dict[str, str], report: Report) -> None:
    """A plain-named module to move whose name its package also hands out as something else (`def resolve`, or
    `"resolve": "routing"` in a lazy table): `from package import resolve` may mean either, and the rewrite would
    turn every such import into the module. Runs before the moves; such a row needs a person."""
    for old in sorted(todo):
        directory, _, base = old.rpartition("/")
        stem = base[:-3]
        init = tree.root / directory / "__init__.py"
        if base.startswith("_") or not base.endswith(".py") or base == "__init__.py" or not init.exists():
            continue
        module = ast.parse(init.read_text(encoding="utf-8"))
        lazy = [
            n
            for n in module.body
            if isinstance(n, ast.Assign | ast.AnnAssign)
            and isinstance(n.value, ast.Dict)
            and any(isinstance(k, ast.Constant) and k.value == stem for k in n.value.keys)
        ]
        package = dotted(f"{directory}/__init__.py")
        imported = {
            a.asname or a.name
            for n in module.body
            if isinstance(n, ast.ImportFrom) and n.module != package
            for a in n.names
        }
        if stem in _defined(module) or stem in imported or lazy:
            report.conflicts.append(
                f"{old}: {directory}/__init__.py also hands out a `{stem}` that is not the "
                f"module, so `from package import {stem}` is ambiguous: rename by hand or drop the row"
            )


def check_shadowing(tree: Tree, rows: dict[str, str], report: Report) -> None:
    """A moved module, or a new subpackage, whose name its package's `__init__` also binds or exports
    (`from .x import x`, `def x`, `"x"` in `__all__`): once the submodule is imported, the import system sets
    the package attribute to the module, so `from package import x` stops yielding the name."""
    children: set[tuple[str, str]] = set()
    for new in rows.values():
        directory, _, base = new.rpartition("/")
        if base.endswith(".py") and base != "__init__.py":
            children.add((directory, base[:-3]))
        parent, _, name = directory.rpartition("/")
        # a new subpackage's __init__.py is written after this check, so the directory is what counts
        if parent and (tree.root / directory).is_dir():
            children.add((parent, name))
    for directory, stem in sorted(children):
        init = tree.root / directory / "__init__.py"
        if not init.exists() or not (tree.exists(f"{directory}/{stem}.py") or (tree.root / directory / stem).is_dir()):
            continue
        package = dotted(f"{directory}/__init__.py")
        module = ast.parse(init.read_text(encoding="utf-8"))
        exported = _declared(module) or set()
        for node in module.body:
            bound: set[str] = set()
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                bound = {node.name}
            elif isinstance(node, ast.Assign):
                bound = {t.id for t in node.targets if isinstance(t, ast.Name)}
            elif isinstance(node, ast.ImportFrom) and node.module != package:
                bound = {a.asname or a.name for a in node.names}
            if stem in bound:
                report.conflicts.append(
                    f"{directory}/{stem}: {directory}/__init__.py also binds `{stem}` "
                    f"(line {node.lineno}); give the module another name with --map"
                )
                break
        else:
            lazy = any(isinstance(n, ast.FunctionDef) and n.name == "__getattr__" for n in module.body)
            if lazy and stem in exported and not _is_declared_submodule(init, stem):
                report.conflicts.append(
                    f"{directory}/{stem}: `{stem}` is a name {directory}/__init__.py exports "
                    f"lazily; give the module another name with --map"
                )


def _is_declared_submodule(init: Path, stem: str) -> bool:
    """Whether `stem` is in `__all__` as a submodule (the codemod's own block), not as a lazily loaded name."""
    text = init.read_text(encoding="utf-8")
    if PUBLIC_MARK not in text:
        return False
    return f'"{stem}"' in text.split(PUBLIC_MARK, 1)[1]


# `from __future__ import annotations` is banned in this tree (the operator's rule; FRESH.md, "The code
# wins"): Python 3.14 evaluates annotations lazily without it. It is removed here, in the one tool every
# branch runs, because a line at the top of a thousand files cannot be deleted by a merge without a
# conflict beside every import a branch touched. `pyproject.toml` bans it from then on (TID251).
FUTURE_LINE = "from __future__ import annotations\n"
# Shipped skill scripts run on whatever Python the user's machine has; they are not this tree's code.
FUTURE_KEPT = ("skills/", "optional-skills/")


def drop_future_annotations(rel: str, text: str) -> str:
    if not rel.endswith(".py") or rel.startswith(FUTURE_KEPT) or FUTURE_LINE not in text:
        return text
    lines = text.splitlines(keepends=True)
    at = next((i for i, line in enumerate(lines) if line == FUTURE_LINE), None)
    if at is None:  # only inside a string or a comment
        return text
    del lines[at]
    if 0 < at < len(lines) and not lines[at - 1].strip() and not lines[at].strip():
        del lines[at]  # it stood alone between two blank lines: keep one
    return "".join(lines)


def rewrite_tree(tree: Tree, rewriter: Rewriter, report: Report) -> None:
    for rel in tree.tracked():
        if (rel.startswith(SKIP) and rel not in PROSE) or rel in SKIP or Path(rel).suffix not in TEXT_SUFFIXES:
            continue
        path = tree.root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        new = drop_future_annotations(rel, rewriter.text(rel, text, report))
        if new != text:
            tree.write(rel, new)
            report.rewritten.append(rel)


def run(root: Path, extra: dict[str, str], dry: bool, table_path: Path = TABLE) -> Report:
    tree = Tree(root, dry)
    table = Table.load(table_path, extra)
    report = Report()
    rows, todo = plan_moves(tree, table, report)
    names = Names.build(rows)
    check_old_names(tree, todo, report)
    if report.conflicts and not dry:
        return report
    for old, new in sorted(todo.items()):
        tree.move(old, new)
        report.moved.append((old, new))
        delta = depth(new) - depth(old)
        if not dry and new.endswith(".py") and delta:
            path = tree.root / new
            path.write_text(shift_parents(path.read_text(encoding="utf-8"), delta, new, report), encoding="utf-8")
    if dry:
        return report
    rewrite_tree(tree, Rewriter(names), report)
    check_shadowing(tree, rows, report)
    ensure_packages(tree, table, rows, report)
    declare_public(tree, table, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the checkout to convert (default: here)")
    parser.add_argument("--check", action="store_true", help="report what would move; change nothing")
    parser.add_argument("--map", action="append", default=[], metavar="OLD=NEW", help="an extra row for this run")
    parser.add_argument("--table", type=Path, default=TABLE, help="another layout table (default: layout.toml)")
    args = parser.parse_args(argv)
    extra = dict(item.split("=", 1) for item in args.map)
    report = run(args.root.resolve(), extra, args.check, args.table)
    print(
        f"moved {len(report.moved)} files, rewrote {len(report.rewritten)}, created {len(report.created)} "
        f"packages, declared submodules in {len(report.declared)}"
    )
    for old, new in report.by_rule:
        if (old, new) in report.moved or args.check:
            print(f"by rule (no row in layout.toml): {old} -> {new}")
    for line in report.aliased:
        print(f"name kept: {line}")
    for line in report.file_uses:
        print(f"__file__ use to check by hand: {line}")
    for line in report.conflicts:
        print(f"needs a person: {line}")
    if args.check:
        return 1 if report.moved else 0
    return 1 if report.conflicts else 0


if __name__ == "__main__":
    sys.exit(main())
