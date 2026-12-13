#!/usr/bin/env python3
"""Count, per package, the structural habits this rewrite exists to leave behind (the operator's list in
`notes/operator-slop-list.md`); hold each count to a baseline that may only go down.

    python3 scripts/lint/slop.py                 # table of counts per package
    python3 scripts/lint/slop.py --check         # exit 1 when a count is above the baseline
    python3 scripts/lint/slop.py --list KIND     # every site of one kind (add --package PKG to narrow)
    python3 scripts/lint/slop.py --ratchet       # lower the baseline to today's counts (never raises it)
    python3 scripts/lint/slop.py --reset         # overall lead only, at a merge: today's counts as baseline

What is counted, by reading the syntax tree (strings in comments never count):

- `late_import`: an `import` or `importlib.import_module(...)` inside a function body, outside the declared
  lazy seams (`slop.toml` `[lazy_seams]`). Start-up is kept by one typed seam per table, not by an import in
  every function.
- `module_string`: a string literal that names a module the way code loads it by name
  (`"hermes.cli.commands.cron:main"`, `"hermes.model.wire.chat"`), outside the declared tables
  (`[module_tables]`). Docstrings and `logging.getLogger("hermes.x")` names are not counted, nor a dotted string
  that names no module of the tree (`"hermes.exe"` a file, `"hermes.session.deleted"` a wire event): the name
  counts when its first two or more parts are a module or package under `src/` or the SDK. A module the product
  starts as a separate process is not counted where it stands right after `"-m"` in a list or tuple
  (`[sys.executable, "-m", "hermes.gateway"]`) and is declared in `[detached_entries]`; the same name anywhere
  else, or an undeclared `-m` target, still counts.
- `broad_except`: `except:`, `except Exception` or `except BaseException` (alone or in a tuple) whose
  body has no `raise`. Catch the exceptions the call can raise, or re-raise; a declared boundary that
  must hear everything (a thread's run loop, a request handler) is listed in `[broad_except]`.
- `background`: `threading.Thread(...)`, `asyncio.create_task(...)`, `asyncio.ensure_future(...)`,
  `<loop>.create_task(...)`, `<loop>.run_in_executor(...)` outside the declared owner modules
  (`[background]`). A task made inside `async with TaskGroup() as tg` (`tg.create_task`) is owned and
  not counted.
- `environ`: `os.environ`, `os.getenv`, `os.putenv`, `os.unsetenv`, or `environ` imported from `os`,
  outside the kernel (`[environ]`). Everything above the kernel takes the environment as an argument.
- `config_read`: a raw read of `config.yaml` by key above the kernel: `<x>.get("<key>")` where the receiver is
  named `config`, `cfg` or `*_config`/`*.config` (not `model_config`, a column) and the key is a top-level section of
  the schema table (`hermes/core/config/table.py`). Read the section's typed view instead
  (`config.view(DisplaySection)`, or `DisplaySection.of(tree)` on a mapping). The kernel reads its own file
  (`[config_reads]`).
- `module_state`: module-level mutable state: a `global` statement, a module-level empty container or
  mutable constructor (`{}`, `[]`, `set()`, `dict()`, `defaultdict(...)`, `deque(...)`, `WeakValueDictionary()`),
  and a module-level name a function mutates (`NAME[k] = v`, `NAME.append(...)`, `.update`, `.add`, ...).
- `module_getattr`: a module-level `def __getattr__` (a map of names to module paths behind PEP 562).
- `type_checking_false`: `TYPE_CHECKING = False` (an import hidden from the start-up path by a trick).
- `test_sleep` (tests only): `time.sleep(...)`, and `asyncio.sleep(x)` with `x` other than the literal 0:
  a wall-clock wait, where the test should wait on the event it means.
- `test_tmp_leak` (tests only): `tempfile.mkdtemp(...)`, `tempfile.mkstemp(...)`: a directory or file nothing
  removes (one per Hypothesis example: the suite has left about 190,000 directories in /tmp). Use `tmp_path`,
  or `tempfile.TemporaryDirectory()` as a context manager.
- `test_lax_xfail` (tests only): `xfail(..., strict=False)`: a test that passes whether the code works or not.
- `ruff`: findings of `ruff check` under the project's own configuration (`pyproject.toml`), which nothing
  else runs: the tree is supposed to be ruff clean.

Every allow list in `slop.toml` takes module patterns (`hermes.core.*`) and function patterns
(`hermes.cli.entry:main`).

The baseline (`scripts/lint/slop_baseline.json`) is per package and per kind. `--check` (run by
`tests/integration/test_structure_slop.py` and `just slop`) fails when any count rises; `--ratchet` writes
the minimum of the baseline and today. A change that adds one removes one in the same package.
"""

import argparse
import ast
import fnmatch
import itertools
import json
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BASELINE = HERE / "slop_baseline.json"
CONFIG = HERE / "slop.toml"
SOURCE_ROOTS = ("src", "sdk/python/src")
TEST_ROOTS = ("tests", "plugins")

KINDS = (
    "late_import",
    "module_string",
    "broad_except",
    "background",
    "environ",
    "config_read",
    "module_state",
    "module_getattr",
    "type_checking_false",
    "ruff",
    "test_sleep",
    "test_tmp_leak",
    "test_lax_xfail",
)

_MODULE_STRING = re.compile(r"^(?:hermes|pm|hermes_plugin)(?:\.[A-Za-z_]\w*)+(?::[A-Za-z_][\w.]*)?$")


def _names_a_module(text: str, roots: tuple[Path, ...]) -> bool:
    """`hermes.cli.commands.cron:main` or `hermes.model.wire.chat`: a dotted name whose leading parts (two or more)
    are a module or package under one of *roots*. `hermes.exe` (a file) and `hermes.session.deleted` (a wire event)
    are not."""
    parts = text.partition(":")[0].split(".")
    for root in roots:
        for size in range(len(parts), 1, -1):
            path = root.joinpath(*parts[:size])
            if path.with_suffix(".py").is_file() or (path / "__init__.py").is_file():
                return True
    return False


_MUTATORS = frozenset(
    {
        "append",
        "extend",
        "insert",
        "update",
        "add",
        "setdefault",
        "pop",
        "popitem",
        "clear",
        "remove",
        "discard",
        "appendleft",
        "extendleft",
        "__setitem__",
    }
)
_MUTABLE_CALLS = frozenset(
    {
        "dict",
        "list",
        "set",
        "defaultdict",
        "OrderedDict",
        "deque",
        "Counter",
        "bytearray",
        "WeakValueDictionary",
        "WeakKeyDictionary",
        "WeakSet",
        "ChainMap",
    }
)
_BROAD = frozenset({"Exception", "BaseException"})


@dataclass(frozen=True, slots=True)
class Site:
    kind: str
    path: Path
    line: int
    what: str


@dataclass(frozen=True, slots=True)
class Config:
    lazy_seams: tuple[str, ...]
    module_tables: tuple[str, ...]
    broad_boundaries: tuple[str, ...]
    background_owners: tuple[str, ...]
    environ_readers: tuple[str, ...]
    config_readers: tuple[str, ...] = ()
    detached_entries: tuple[str, ...] = ()  # exact module names, each started as `python -m <module>`


def load_config(path: Path = CONFIG) -> Config:
    raw = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def names(table: str) -> tuple[str, ...]:
        return tuple(raw.get(table, {}).get("allow", ()))

    return Config(
        names("lazy_seams"), names("module_tables"), names("broad_except"), names("background"), names("environ"),
        names("config_reads"), names("detached_entries"),
    )


def schema_sections(table: Path = REPO / "src" / "hermes" / "core" / "config" / "table.py") -> frozenset[str]:
    """The top-level keys of the schema table (`TABLE` and `UNSEEDED`), read from its source."""
    keys: set[str] = set()
    if not table.exists():
        return frozenset()
    for stmt in ast.parse(table.read_text(encoding="utf-8")).body:
        if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Dict) and any(
                isinstance(t, ast.Name) and t.id in ("TABLE", "UNSEEDED") for t in stmt.targets):
            keys |= {k.value.split(".")[0] for k in stmt.value.keys
                     if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    return frozenset(keys)


SECTIONS = schema_sections()


def _matches(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) or (p.endswith(".*") and name == p.removesuffix(".*")) for p in patterns)


def module_name(path: Path, root: Path = REPO) -> str:
    rel = path.relative_to(root)
    for source in SOURCE_ROOTS:
        if rel.is_relative_to(source):
            parts = list(rel.relative_to(source).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            return ".".join(parts)
    return ".".join(rel.with_suffix("").parts)


def package_of(module: str) -> str:
    """`hermes.core` for `hermes.core.paths`; `pm`, `hermes_plugin`; `tests.<kind>` for a test file."""
    parts = module.split(".")
    if parts[0] in ("hermes", "tests") and len(parts) >= 2:
        return ".".join(parts[:2])
    if parts[0] == "plugins":
        return "tests.plugins"
    return parts[0]


def _dotted(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else node.attr
    return ""


class _Scan(ast.NodeVisitor):
    def __init__(self, module: str, path: Path, config: Config, is_test: bool, roots: tuple[Path, ...]) -> None:
        self.module = module
        self.roots = roots  # the tree's source roots, against which a module string is resolved
        self.path = path
        self.config = config
        self.is_test = is_test
        self.sites: list[Site] = []
        self.functions: list[str] = []  # the enclosing classes and functions, innermost last
        self.fn_depth = 0  # how many of those are functions
        self.task_groups: list[set[str]] = [set()]
        self.from_os: set[str] = set()  # names imported from os that read the environment
        self.from_time_sleep: set[str] = set()
        self.from_threading: set[str] = set()
        self.module_names: set[str] = set()
        self.docstrings: set[int] = set()
        self.spawned: set[int] = set()  # declared detached entries standing right after "-m"

    def add(self, kind: str, node: ast.AST, what: str) -> None:
        self.sites.append(Site(kind, self.path, getattr(node, "lineno", 0), what))

    def _qualname(self) -> str:
        return f"{self.module}:{'.'.join(self.functions)}"

    def allowed(self, patterns: tuple[str, ...]) -> bool:
        """This place is on an allow list, by its module or by its function."""
        return _matches(self.module, patterns) or (self.fn_depth > 0 and _matches(self._qualname(), patterns))

    # imports ------------------------------------------------------------------------------------------
    def _import(self, node: ast.Import | ast.ImportFrom) -> None:
        if isinstance(node, ast.ImportFrom) and node.module == "os":
            self.from_os |= {
                a.asname or a.name for a in node.names if a.name in ("environ", "getenv", "putenv", "unsetenv")
            }
        if isinstance(node, ast.ImportFrom) and node.module == "time":
            self.from_time_sleep |= {a.asname or a.name for a in node.names if a.name == "sleep"}
        if isinstance(node, ast.ImportFrom) and node.module == "threading":
            self.from_threading |= {a.asname or a.name for a in node.names if a.name == "Thread"}
        if self.fn_depth and not self.is_test and not self.allowed(self.config.lazy_seams):
            names = node.module if isinstance(node, ast.ImportFrom) else ", ".join(a.name for a in node.names)
            self.add("late_import", node, f"in {'.'.join(self.functions)}: {names}")

    def visit_Import(self, node: ast.Import) -> None:
        self._import(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._import(node)

    # functions and modules ----------------------------------------------------------------------------
    def _docstring(self, body: list[ast.stmt]) -> None:
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
            self.docstrings.add(id(body[0].value))

    def visit_Module(self, node: ast.Module) -> None:
        self._docstring(node.body)
        for stmt in node.body:
            self._module_statement(stmt)
        self.generic_visit(node)

    def _module_statement(self, stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.FunctionDef) and stmt.name == "__getattr__" and not self.is_test:
            self.add("module_getattr", stmt, "module-level __getattr__")
        targets: list[ast.expr] = []
        value: ast.expr | None = None
        if isinstance(stmt, ast.Assign):
            targets, value = stmt.targets, stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            targets, value = [stmt.target], stmt.value
        for target in targets:
            if isinstance(target, ast.Name):
                self.module_names.add(target.id)
                if target.id == "TYPE_CHECKING" and isinstance(value, ast.Constant) and value.value is False:
                    if not self.is_test:
                        self.add("type_checking_false", stmt, "TYPE_CHECKING = False")
                elif (
                    value is not None
                    and _empty_or_mutable(value)
                    and not target.id.startswith("__")
                    and not self.is_test
                ):
                    self.add("module_state", stmt, f"{target.id} = {ast.unparse(value)[:40]}")

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._docstring(node.body)
        self.functions.append(node.name)
        self.fn_depth += 1
        self.task_groups.append(set())
        self.generic_visit(node)
        self.task_groups.pop()
        self.fn_depth -= 1
        self.functions.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._function(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._docstring(node.body)
        self.functions.append(node.name)
        self.generic_visit(node)
        self.functions.pop()

    def visit_Global(self, node: ast.Global) -> None:
        if not self.is_test:
            self.add("module_state", node, f"global {', '.join(node.names)}")

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        for item in node.items:
            if isinstance(item.optional_vars, ast.Name):
                self.task_groups[-1].add(item.optional_vars.id)
        self.generic_visit(node)

    def visit_With(self, node: ast.With) -> None:
        for item in node.items:
            if isinstance(item.optional_vars, ast.Name):
                self.task_groups[-1].add(item.optional_vars.id)
        self.generic_visit(node)

    # excepts ------------------------------------------------------------------------------------------
    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if (
            not self.is_test
            and _is_broad(node.type)
            and not _reraises(node.body)
            and not self.allowed(self.config.broad_boundaries)
        ):
            kind = "bare" if node.type is None else ast.unparse(node.type)
            self.add("broad_except", node, f"except {kind} in {'.'.join(self.functions) or '<module>'}")
        self.generic_visit(node)

    # calls --------------------------------------------------------------------------------------------
    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func)
        last = name.rpartition(".")[2]
        if not self.is_test:
            self._background(node, name, last)
            self._environ_call(node, name)
            self._config_read(node, name, last)
            if name.endswith("getLogger"):
                for arg in node.args:
                    if isinstance(arg, ast.Constant):
                        self.docstrings.add(id(arg))
        elif self._is_sleep(node, name):
            self.add("test_sleep", node, ast.unparse(node)[:60])
        elif last in ("mkdtemp", "mkstemp"):
            self.add("test_tmp_leak", node, ast.unparse(node)[:60])
        elif last == "xfail" and any(
            k.arg == "strict" and isinstance(k.value, ast.Constant) and k.value.value is False for k in node.keywords
        ):
            self.add("test_lax_xfail", node, ast.unparse(node)[:60])
        if (
            not self.is_test
            and name in ("importlib.import_module", "import_module", "__import__")
            and self.fn_depth
            and not self.allowed(self.config.lazy_seams)
        ):
            self.add("late_import", node, f"in {'.'.join(self.functions)}: {ast.unparse(node)[:50]}")
        if not self.is_test and last in _MUTATORS and isinstance(node.func, ast.Attribute) and self.fn_depth:
            target = node.func.value
            if isinstance(target, ast.Name) and target.id in self.module_names:
                self.add("module_state", node, f"{target.id}.{last}(...) in {'.'.join(self.functions)}")
        self.generic_visit(node)

    def _is_sleep(self, node: ast.Call, name: str) -> bool:
        if name == "time.sleep" or name in self.from_time_sleep:
            return True
        if name == "asyncio.sleep":
            arg = node.args[0] if node.args else None
            return not (isinstance(arg, ast.Constant) and arg.value in (0, 0.0))
        return False

    def _background(self, node: ast.Call, name: str, last: str) -> None:
        if self.allowed(self.config.background_owners):
            return
        if name in ("threading.Thread", "asyncio.create_task", "asyncio.ensure_future") or (
            name in self.from_threading
        ):
            self.add("background", node, name)
        elif last in ("create_task", "run_in_executor") and isinstance(node.func, ast.Attribute):
            receiver = _dotted(node.func.value)
            if receiver.rpartition(".")[2] not in set().union(*self.task_groups) and receiver != "asyncio":
                self.add("background", node, name)

    def _config_read(self, node: ast.Call, name: str, last: str) -> None:
        if last != "get" or not isinstance(node.func, ast.Attribute) or not node.args:
            return
        receiver = name.rpartition(".")[0].rpartition(".")[2]
        if receiver == "model_config" or not (receiver in ("config", "cfg") or receiver.endswith("_config")):
            return
        key = node.args[0]
        if (isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value.split(".")[0] in SECTIONS
                and not self.allowed(self.config.config_readers)):
            self.add("config_read", node, ast.unparse(node)[:60])

    def _environ_call(self, node: ast.Call, name: str) -> None:
        if self.allowed(self.config.environ_readers):
            return
        if name in ("os.getenv", "os.putenv", "os.unsetenv") or name in self.from_os:
            self.add("environ", node, name)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if not self.is_test and _dotted(node) == "os.environ" and not self.allowed(self.config.environ_readers):
            self.add("environ", node, "os.environ")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if (
            not self.is_test
            and node.id in self.from_os
            and node.id == "environ"
            and not self.allowed(self.config.environ_readers)
        ):
            self.add("environ", node, "environ (from os)")

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if (
            not self.is_test
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id in self.module_names
            and self.fn_depth
        ):
            self.add("module_state", node, f"{node.value.id}[...] = in {'.'.join(self.functions)}")
        self.generic_visit(node)

    def _argv(self, node: ast.List | ast.Tuple) -> None:
        for flag, target in itertools.pairwise(node.elts):
            if (isinstance(flag, ast.Constant) and flag.value == "-m" and isinstance(target, ast.Constant)
                    and target.value in self.config.detached_entries):
                self.spawned.add(id(target))
        self.generic_visit(node)

    def visit_List(self, node: ast.List) -> None:
        self._argv(node)

    def visit_Tuple(self, node: ast.Tuple) -> None:
        self._argv(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if (
            not self.is_test
            and isinstance(node.value, str)
            and id(node) not in self.docstrings
            and id(node) not in self.spawned
            and _MODULE_STRING.match(node.value)
            and _names_a_module(node.value, self.roots)
            and not self.allowed(self.config.module_tables)
        ):
            self.add("module_string", node, repr(node.value))


def _empty_or_mutable(value: ast.expr) -> bool:
    if isinstance(value, (ast.Dict, ast.List, ast.Set)):
        return not (value.keys if isinstance(value, ast.Dict) else value.elts)
    if isinstance(value, ast.Call):
        return _dotted(value.func).rpartition(".")[2] in _MUTABLE_CALLS
    return False


def _is_broad(node: ast.expr | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Tuple):
        return any(_is_broad(e) for e in node.elts)
    return _dotted(node).rpartition(".")[2] in _BROAD


def _reraises(body: list[ast.stmt]) -> bool:
    return any(isinstance(n, ast.Raise) for stmt in body for n in ast.walk(stmt))


def scan_file(path: Path, module: str, config: Config, *, is_test: bool = False, root: Path = REPO) -> list[Site]:
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    scan = _Scan(module, path, config, is_test, tuple(root / source for source in SOURCE_ROOTS))
    scan.visit(tree)
    return scan.sites


def files(root: Path = REPO) -> Iterator[tuple[Path, str, bool]]:
    for source in SOURCE_ROOTS:
        for path in sorted((root / source).rglob("*.py")):
            if "__pycache__" not in path.parts and ".egg-info" not in str(path):
                yield path, module_name(path, root), False
    for tests in TEST_ROOTS:
        for path in sorted((root / tests).rglob("*.py")):
            if "__pycache__" in path.parts or "node_modules" in path.parts:
                continue
            if tests == "plugins" and not path.name.startswith("test_"):
                continue
            yield path, module_name(path, root), True


def ruff_sites(root: Path = REPO) -> list[Site]:
    """`ruff check` under the project's configuration, on the source roots (tests are linted too, and counted
    under their own kind's package)."""
    ruff = shutil.which("ruff", path=str(Path(sys.executable).parent)) or shutil.which("ruff")
    if ruff is None:
        raise SystemExit("slop.py: ruff is not installed (uv sync --group dev)")
    roots = [r for r in (*SOURCE_ROOTS, *TEST_ROOTS) if (root / r).exists()]
    run = subprocess.run(
        [ruff, "check", "--output-format", "json", "--exit-zero", "--quiet", *roots],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return [
        Site("ruff", Path(f["filename"]), f["location"]["row"], f"{f['code']} {f['message'][:60]}")
        for f in json.loads(run.stdout or "[]")
    ]


def measure(
    root: Path = REPO, config: Config | None = None, *, with_ruff: bool = True
) -> tuple[dict[str, Counter[str]], list[Site]]:
    config = config or load_config()
    per_package: dict[str, Counter[str]] = {}
    sites: list[Site] = []
    for path, module, is_test in files(root):
        found = scan_file(path, module, config, is_test=is_test, root=root)
        sites += found
        counts = per_package.setdefault(package_of(module), Counter())
        counts.update(s.kind for s in found)
    for site in ruff_sites(root) if with_ruff else ():
        sites.append(site)
        per_package.setdefault(package_of(module_name(site.path, root)), Counter())["ruff"] += 1
    return per_package, sites


def load_baseline() -> dict[str, dict[str, int]]:
    if not BASELINE.exists():
        return {}
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def over_baseline(per_package: dict[str, Counter[str]], baseline: dict[str, dict[str, int]]) -> list[str]:
    return [
        f"{package}: {kind} {counts[kind]} > baseline {baseline.get(package, {}).get(kind, 0)}"
        for package, counts in sorted(per_package.items())
        for kind in KINDS
        if counts[kind] > baseline.get(package, {}).get(kind, 0)
    ]


def table(per_package: dict[str, Counter[str]]) -> str:
    short = {
        "late_import": "late_imp",
        "module_string": "mod_str",
        "broad_except": "broad_exc",
        "background": "bgnd",
        "environ": "environ",
        "config_read": "cfg_read",
        "module_state": "mod_state",
        "module_getattr": "getattr",
        "type_checking_false": "tc_false",
        "ruff": "ruff",
        "test_sleep": "sleep",
        "test_tmp_leak": "tmp_leak",
        "test_lax_xfail": "lax_xfail",
    }
    rows = [f"{'package':<22}" + "".join(f"{short[k]:>10}" for k in KINDS)]
    total: Counter[str] = Counter()
    for package, counts in sorted(per_package.items()):
        total.update(counts)
        rows.append(f"{package:<22}" + "".join(f"{counts[k]:>10}" for k in KINDS))
    rows.append(f"{'total':<22}" + "".join(f"{total[k]:>10}" for k in KINDS))
    return "\n".join(rows)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--ratchet", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--list", metavar="KIND", choices=KINDS)
    ap.add_argument("--package", metavar="PKG")
    ns = ap.parse_args()
    per_package, sites = measure()
    if ns.list:
        for site in sites:
            if site.kind == ns.list and (ns.package is None or package_of(module_name(site.path)) == ns.package):
                print(f"{site.path.relative_to(REPO)}:{site.line}: {site.what}")
        return 0
    today = {p: {k: c[k] for k in KINDS} for p, c in sorted(per_package.items())}
    if ns.reset:
        BASELINE.write_text(json.dumps(today, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return 0
    if ns.ratchet:
        old = load_baseline()
        lowered = {
            p: {k: min(v, old[p][k]) if p in old and k in old[p] else v for k, v in counts.items()}
            for p, counts in today.items()
        }
        BASELINE.write_text(json.dumps(lowered, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return 0
    if ns.check:
        problems = over_baseline(per_package, load_baseline())
        for line in problems:
            print(line)
        if problems:
            print(
                "A count rose above scripts/lint/slop_baseline.json. `--list KIND --package PKG` shows the sites;"
                " the rule for each kind is in this script's docstring."
            )
        return 1 if problems else 0
    print(table(per_package))
    return 0


if __name__ == "__main__":
    sys.exit(main())
