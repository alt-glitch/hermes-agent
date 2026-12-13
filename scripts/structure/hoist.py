"""Move the imports inside function bodies of one package to the top of their modules.

    .venv/bin/python scripts/structure/hoist.py --package hermes.cron            # report; change nothing
    .venv/bin/python scripts/structure/hoist.py --package hermes.cron --write    # hoist, then confirm

The sites are the ones `scripts/lint/slop.py --list late_import --package P` lists. Each moves to the top of
its module unless one of these holds; then it stays and the report says why, with file:line:

  (a) seam      the function is a declared lazy seam (`slop.toml` `[lazy_seams]`), or the site is a dynamic
                `importlib.import_module(...)`, which only a seam may do.
  (b) optional  a library that may be absent: under `try`/`except ImportError`, a standard module of one
                platform only (`winreg`, `fcntl`, ...), a library outside the required dependencies of
                `pyproject.toml` (an optional extra), or one of our modules that loads such a library at its
                top when the importing module does not already.
  (c) cycle     the import, run at the module's top, would reach the module itself before it has finished:
                decided on the import-time module graph (every module's top-level imports; function bodies
                and `if TYPE_CHECKING:` left out; a package runs before its submodules; `from p import name`
                needs `p` finished, `from p import sub` does not). After `--write`, every module of the
                package is imported in a fresh interpreter; a module that stops importing has its file put
                back and its sites reported here, with the error.
  (d) startup   the module is loaded by `hermes --version`, `hermes --help` or the rpc backend's `hello`
                (measured at each run with `-X importtime`), and the import would load a module those three
                do not load today. After `--write` the three are measured again; a larger set fails the run.
  (e) name      the name it binds would clash at module scope: bound there to something else, a builtin,
                bound to two different things by two functions, bound otherwise in the same function or an
                enclosing one; or the function only imports (the import is the effect, the name unused); or
                the statement shares its line with another, or sits in a class body inside a function.

A hoisted import replaces an identical one under `if TYPE_CHECKING:`; a comment directly above a hoisted import
that explains why it was late goes with it; an import already at the top is not written twice. The touched files
then get `ruff check --select I001,F401 --fix` (order, and a `TYPE_CHECKING` import left unused).

Each run is a pure function of the files, so a second run changes nothing. A cycle is information: the report
names each one with the names taken across its last edge, which usually belong in the lower module.
"""

import argparse
import ast
import builtins
import contextlib
import importlib.machinery
import importlib.metadata
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
from collections import Counter, deque
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO = Path(__file__).resolve().parents[2]
FIRST_PARTY = frozenset({"hermes", "pm", "hermes_plugin"})
# Standard modules that exist on one family of platforms only: importing one at a module's top breaks the module
# everywhere else.
PLATFORM_ONLY = frozenset(
    {
        "winreg", "msvcrt", "winsound", "_winapi", "nt", "_overlapped",
        "fcntl", "termios", "tty", "pty", "pwd", "grp", "resource", "posix", "syslog", "readline", "curses",
        "_curses", "crypt", "spwd", "nis", "ossaudiodev", "posixpath_not", "_posixsubprocess",
    }
)
CATCHES_IMPORT_ERROR = frozenset({"ImportError", "ModuleNotFoundError", "Exception", "BaseException"})
LATE_REASON = re.compile(
    r"\b(lazy|lazily|late|deferr?ed|defer|circular|cycle|cyclic|import(?:ed|s)? here|start-?up|import cost"
    r"|on demand|first use|kept off|off the .* path|cold)\b",
    re.IGNORECASE,
)
KEPT_COMMENT = re.compile(r"#\s*(type|ty|pyright):\s*ignore\S*")
REASONS = {
    "seam": "(a) seam",
    "optional": "(b) optional",
    "cycle": "(c) cycle",
    "startup": "(d) startup",
    "name": "(e) name",
}


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


slop = _load("structure_slop", REPO / "scripts" / "lint" / "slop.py")
boundaries = _load("structure_boundaries", REPO / "scripts" / "lint" / "boundaries.py")


# ------------------------------------------------------------------------------------------------ the graph
def _ancestors(name: str) -> list[str]:
    parts = name.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts))]


def _is_type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def import_time(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Every statement a module runs when it is imported: class bodies yes, function bodies and
    `if TYPE_CHECKING:` no."""
    for stmt in body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        yield stmt
        if isinstance(stmt, ast.If) and _is_type_checking(stmt.test):
            yield from import_time(stmt.orelse)
            continue
        for name in ("body", "orelse", "finalbody"):
            yield from import_time(getattr(stmt, name, None) or [])
        for handler in getattr(stmt, "handlers", None) or []:
            yield from import_time(handler.body)
        for case in getattr(stmt, "cases", None) or []:
            yield from import_time(case.body)


@dataclass(frozen=True, slots=True)
class Targets:
    """What one import statement loads: our modules (each with the names it needs finished in them) and the
    dotted names of other libraries' modules."""

    ours: dict[str, frozenset[str]]
    others: frozenset[str]


@dataclass(slots=True)
class Reach:
    cycle: list[str] | None  # the path that comes back to the importing module, when one does
    ours: set[str] = field(default_factory=set)
    others: set[str] = field(default_factory=set)


class Graph:
    """The import-time module graph of the source roots."""

    def __init__(self, root: Path) -> None:
        self.modules = boundaries.discover(root)
        self.edges: dict[str, dict[str, set[str]]] = {}  # module -> our module -> names it takes from there
        self.others: dict[str, set[str]] = {}
        self.trees: dict[str, ast.Module] = {}
        for name, module in self.modules.items():
            tree = ast.parse(module.path.read_text(encoding="utf-8"), str(module.path))
            self.trees[name] = tree
            self.edges[name] = {}
            self.others[name] = set()
            for stmt in import_time(tree.body):
                if isinstance(stmt, ast.Import | ast.ImportFrom):
                    self.add(name, self.targets(stmt, name))

    def package_of(self, module: str) -> str:
        return module if self.modules[module].is_package else module.rpartition(".")[0]

    def targets(self, node: ast.Import | ast.ImportFrom, module: str) -> Targets:
        ours: dict[str, set[str]] = {}
        others: set[str] = set()
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FIRST_PARTY:
                    known = boundaries._known(alias.name, self.modules)
                    if known in self.modules:
                        ours.setdefault(known, set())
                else:
                    others |= {*_ancestors(alias.name), alias.name}
            return Targets({k: frozenset(v) for k, v in ours.items()}, frozenset(others))
        base = boundaries._absolute(node, self.package_of(module))
        if base.split(".")[0] in FIRST_PARTY:
            for alias in node.names:
                full = f"{base}.{alias.name}"
                if full in self.modules:
                    ours.setdefault(full, set())
                elif (known := boundaries._known(base, self.modules)) in self.modules:
                    ours.setdefault(known, set()).add(alias.name)
        else:
            others |= {*_ancestors(base), base}
            others |= {f"{base}.{a.name}" for a in node.names if _is_submodule(base, a.name)}
        return Targets({k: frozenset(v) for k, v in ours.items()}, frozenset(others))

    def add(self, module: str, targets: Targets) -> None:
        for target, names in targets.ours.items():
            self.edges[module].setdefault(target, set()).update(names)
        self.others[module] |= targets.others

    def reach(self, starts: Iterable[str], importer: str) -> Reach:
        """What importing `starts` from the top of `importer` runs. The importer and its packages are loaded
        or loading already, so reaching them as a package of something else runs nothing; reaching the
        importer by an import is a cycle."""
        loading = {importer, *_ancestors(importer)}
        found = Reach(None)
        parent: dict[str, str] = {}
        queue: deque[tuple[str, bool]] = deque((s, True) for s in starts)
        for s in starts:
            parent.setdefault(s, importer)
        seen: set[str] = set()
        while queue:
            module, by_import = queue.popleft()
            if module == importer:
                if by_import and found.cycle is None:
                    path, at = [importer], parent.get(module, importer)
                    while at != importer and at not in path:
                        path.append(at)
                        at = parent.get(at, importer)
                    path.append(importer)
                    found.cycle = path[::-1]
                continue
            if module in seen or (not by_import and module in loading) or module not in self.modules:
                continue
            seen.add(module)
            found.ours.add(module)
            found.others |= self.others[module]
            for target in self.edges[module]:
                if target == importer and found.cycle is None:
                    parent[importer] = module
                parent.setdefault(target, module)
                queue.append((target, True))
            for package in _ancestors(module):
                parent.setdefault(package, module)
                queue.append((package, False))
        return found


_SUBMODULES: dict[str, bool] = {}


def _is_submodule(base: str, name: str) -> bool:
    """Whether `from base import name` loads the module `base.name` (another library's)."""
    key = f"{base}.{name}"
    if key not in _SUBMODULES:
        try:
            _SUBMODULES[key] = importlib.util.find_spec(key) is not None
        except (ImportError, ValueError, AttributeError):
            _SUBMODULES[key] = False
    return _SUBMODULES[key]


# ------------------------------------------------------------------------------------------ the libraries
class Libraries:
    """Which other libraries every install has: the standard library of every platform, and the required
    dependencies of `pyproject.toml` with what they require in turn."""

    def __init__(self, root: Path) -> None:
        project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        required = [Requirement(r) for r in project.get("dependencies", [])]
        names = {canonicalize_name(r.name) for r in required if r.marker is None}
        queue = list(names)
        while queue:
            dist = queue.pop()
            try:
                requires = importlib.metadata.requires(dist) or []
            except importlib.metadata.PackageNotFoundError:
                continue
            for line in requires:
                req = Requirement(line)
                if req.marker is not None and not _always(req.marker):
                    continue
                name = canonicalize_name(req.name)
                if name not in names:
                    names.add(name)
                    queue.append(name)
        self.required = names
        self.dists = importlib.metadata.packages_distributions()

    def kind(self, dotted: str) -> str:
        """`ours`, `stdlib`, `platform`, `required` or `optional` for a module name."""
        top = dotted.split(".")[0]
        if top in FIRST_PARTY:
            return "ours"
        if top in PLATFORM_ONLY:
            return "platform"
        if top in sys.stdlib_module_names:
            return "stdlib"
        if any(canonicalize_name(d) in self.required for d in self.dists.get(top, ())):
            return "required"
        return "optional"


def _always(marker: Marker) -> bool:
    """A marker that holds on every platform of a plain install (no extra asked for)."""
    try:
        return all(
            marker.evaluate({"extra": "", "sys_platform": p, "platform_system": s, "os_name": o})
            for p, s, o in (("linux", "Linux", "posix"), ("darwin", "Darwin", "posix"), ("win32", "Windows", "nt"))
        )
    except Exception:  # an unusual marker: not counted as always
        return False


# ---------------------------------------------------------------------------------------------- start-up
STARTUP_ARGVS = (("--version",), ("--help",))


def _importtime(stderr: str) -> set[str]:
    names = set()
    for line in stderr.splitlines():
        if line.startswith("import time:") and "|" in line and "imported package" not in line:
            names.add(line.rsplit("|", 1)[1].strip())
    return names


def startup_modules(python: Path) -> frozenset[str]:
    """The modules `hermes --version`, `hermes --help` and the rpc backend's `hello` load."""
    hermes = python.parent / "hermes"
    loaded: set[str] = set()
    with tempfile.TemporaryDirectory(prefix="hoist-home-") as home:
        env = _env(home)
        for argv in STARTUP_ARGVS:
            run = subprocess.run(
                [str(python), "-X", "importtime", str(hermes), *argv],
                capture_output=True, text=True, env=env, timeout=120, check=False,
            )
            loaded |= _importtime(run.stderr)
        hello: set[str] | None = None
        for _ in range(3):  # what loads after the reply races the kill: keep what every run loaded
            seen = _hello(python, env)
            hello = seen if hello is None else hello & seen
        loaded |= hello or set()
    return frozenset(loaded)


def _hello(python: Path, env: dict[str, str]) -> set[str]:
    proc = subprocess.Popen(
        [str(python), "-X", "importtime", "-m", "hermes.rpc", "--stdio"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    chunks: list[bytes] = []
    reader = threading.Thread(target=lambda: chunks.append(proc.stderr.read()), daemon=True)
    reader.start()
    watchdog = threading.Timer(60, proc.kill)
    watchdog.start()
    try:
        request = {"jsonrpc": "2.0", "id": 1, "method": "hello", "params": {"protocol": 1, "client": "tui"}}
        proc.stdin.write((json.dumps(request) + "\n").encode())
        proc.stdin.flush()
        for line in proc.stdout:
            with contextlib.suppress(ValueError):
                if json.loads(line).get("id") == 1:
                    break
    finally:
        proc.kill()
        proc.wait()
        watchdog.cancel()
        reader.join(10)
    return _importtime(b"".join(chunks).decode(errors="replace"))


def _env(home: str) -> dict[str, str]:
    import os  # noqa: PLC0415 - kept beside the one use: this script reads the environment nowhere else

    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "HERMES_HOME")}
    env["HERMES_HOME"] = home
    return env


def import_failures(python: Path, modules: list[str]) -> dict[str, str]:
    """The modules that fail to import, each alone in a fresh interpreter, with the error's last line."""
    with tempfile.TemporaryDirectory(prefix="hoist-home-") as home:
        env = _env(home)

        def one(name: str) -> tuple[str, str | None]:
            run = subprocess.run(
                [str(python), "-c", f"import {name}"], capture_output=True, text=True, env=env, timeout=180,
                check=False,
            )
            return name, (run.stderr.strip() or f"exit {run.returncode}") if run.returncode else None

        with ThreadPoolExecutor(max_workers=6) as pool:
            return {name: err for name, err in pool.map(one, modules) if err is not None}


# ------------------------------------------------------------------------------------------------- sites
@dataclass(frozen=True, slots=True)
class Binding:
    name: str
    identity: tuple[str, ...]  # what the name refers to: ("module", "a.b") or ("from", "a", "x")
    statement: tuple[str, ...]  # the exact import, for "already at the top"


@dataclass(slots=True)
class Site:
    path: Path
    module: str
    function: str
    node: ast.stmt | ast.Call
    scopes: list[ast.AST]  # enclosing functions and classes, outermost first
    guarded: bool
    in_body: list[ast.stmt] | None
    bindings: tuple[Binding, ...] = ()
    reason: str = ""  # empty: hoisted
    detail: str = ""

    @property
    def line(self) -> int:
        return self.node.lineno

    def where(self, root: Path) -> str:
        return f"{self.path.relative_to(root)}:{self.line}"

    def text(self) -> str:
        return ast.unparse(self.node)


def bindings_of(node: ast.Import | ast.ImportFrom, module: str, graph: Graph) -> tuple[Binding, ...]:
    out = []
    if isinstance(node, ast.Import):
        for a in node.names:
            if a.asname:
                out.append(Binding(a.asname, ("module", a.name), ("import", a.name, a.asname)))
            else:
                top = a.name.split(".")[0]
                out.append(Binding(top, ("module", top), ("import", a.name, "")))
        return tuple(out)
    base = boundaries._absolute(node, graph.package_of(module)) if module in graph.modules else (node.module or "")
    for a in node.names:
        full = f"{base}.{a.name}"
        identity = ("module", full) if full in graph.modules else ("from", base, a.name)
        out.append(Binding(a.asname or a.name, identity, ("from", base, a.name, a.asname or "")))
    return tuple(out)


class _Finder(ast.NodeVisitor):
    """Every import statement and `import_module` call inside a function body, with its scopes."""

    def __init__(self, path: Path, module: str) -> None:
        self.path, self.module = path, module
        self.scopes: list[ast.AST] = []
        self.tries: list[bool] = []  # per enclosing try inside the current function: does it catch ImportError
        self.bodies: list[list[ast.stmt]] = []
        self.sites: list[Site] = []

    def _qualname(self) -> str:
        return ".".join(s.name for s in self.scopes if isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef |
                                                                     ast.ClassDef))

    def _in_function(self) -> bool:
        return any(isinstance(s, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) for s in self.scopes)

    def _scope(self, node: ast.AST) -> None:
        self.scopes.append(node)
        saved, self.tries = self.tries, []
        self.generic_visit(node)
        self.tries = saved
        self.scopes.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = visit_Lambda = _scope

    def generic_visit(self, node: ast.AST) -> None:
        for name, value in ast.iter_fields(node):
            if isinstance(value, list) and value and isinstance(value[0], ast.stmt):
                self.bodies.append(value)
                for item in value:
                    self.visit(item)
                self.bodies.pop()
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, ast.AST):
                        self.visit(item)
            elif isinstance(value, ast.AST):
                self.visit(value)

    def visit_Try(self, node: ast.Try | ast.TryStar) -> None:
        catches = any(_catches_import_error(h.type) for h in node.handlers)
        self.tries.append(catches)
        self.bodies.append(node.body)
        for item in node.body:
            self.visit(item)
        self.bodies.pop()
        self.tries.pop()
        for name in ("orelse", "finalbody"):
            body = getattr(node, name)
            if body:
                self.bodies.append(body)
                for item in body:
                    self.visit(item)
                self.bodies.pop()
        for handler in node.handlers:
            self.visit(handler)

    visit_TryStar = visit_Try

    def _site(self, node: ast.stmt | ast.Call) -> None:
        if self._in_function():
            self.sites.append(Site(self.path, self.module, self._qualname(), node, list(self.scopes),
                                   any(self.tries), self.bodies[-1] if self.bodies else None))

    def visit_Import(self, node: ast.Import) -> None:
        self._site(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self._site(node)

    def visit_Call(self, node: ast.Call) -> None:
        if slop._dotted(node.func) in ("importlib.import_module", "import_module", "__import__"):
            self._site(node)
        self.generic_visit(node)


def _catches_import_error(node: ast.expr | None) -> bool:
    if node is None:
        return True
    if isinstance(node, ast.Tuple):
        return any(_catches_import_error(e) for e in node.elts)
    return slop._dotted(node).rpartition(".")[2] in CATCHES_IMPORT_ERROR


# ------------------------------------------------------------------------------------------------ scopes
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _own_nodes(scope: ast.AST) -> Iterator[ast.AST]:
    """The nodes of one scope, nested functions, classes and comprehensions left out (their names are
    theirs), the names of nested definitions kept."""
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        args = scope.args
        yield from (*args.posonlyargs, *args.args, *args.kwonlyargs)
        yield from (a for a in (args.vararg, args.kwarg) if a is not None)
        roots: list[ast.AST] = list(scope.body) if isinstance(scope.body, list) else [scope.body]
    else:
        roots = list(getattr(scope, "body", []))
    stack = roots[::-1]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, _SCOPES | _COMPREHENSIONS):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def scope_bindings(scope: ast.AST, graph: Graph, module: str) -> dict[str, set[tuple[str, ...] | None]]:
    """name -> what the scope binds it to: an import's identity, or None for any other binding."""
    found: dict[str, set[tuple[str, ...] | None]] = {}
    for node in _own_nodes(scope):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.setdefault(node.id, set()).add(None)
        elif isinstance(node, ast.arg):
            found.setdefault(node.arg, set()).add(None)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            found.setdefault(node.name, set()).add(None)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            found.setdefault(node.name, set()).add(None)
        elif isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
            found.setdefault(node.name, set()).add(None)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            found.setdefault(node.rest, set()).add(None)
        elif isinstance(node, ast.Global | ast.Nonlocal):
            for name in node.names:
                found.setdefault(name, set()).add(("global",))
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for b in bindings_of(node, module, graph):
                found.setdefault(b.name, set()).add(b.identity)
    return found


def _uses(scope: ast.AST, name: str) -> bool:
    return any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load) for n in ast.walk(scope))


@dataclass(slots=True)
class ModuleScope:
    """The names a module binds when it runs, and the imports under its `if TYPE_CHECKING:`."""

    runtime: dict[str, list[tuple[tuple[str, ...] | None, tuple[str, ...] | None]]]  # name -> (identity, stmt)
    checking: dict[str, list[tuple[Binding, ast.ImportFrom | ast.Import]]]
    globals_in_functions: set[str]


def module_scope(tree: ast.Module, graph: Graph, module: str) -> ModuleScope:
    runtime: dict[str, list[tuple[tuple[str, ...] | None, tuple[str, ...] | None]]] = {}
    checking: dict[str, list[tuple[Binding, ast.ImportFrom | ast.Import]]] = {}

    def walk(body: list[ast.stmt], typing_only: bool) -> None:
        for stmt in body:
            if isinstance(stmt, ast.Import | ast.ImportFrom):
                for b in bindings_of(stmt, module, graph):
                    if typing_only:
                        checking.setdefault(b.name, []).append((b, stmt))
                    else:
                        runtime.setdefault(b.name, []).append((b.identity, b.statement))
                continue
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                runtime.setdefault(stmt.name, []).append((None, None))
                continue
            if isinstance(stmt, ast.If) and _is_type_checking(stmt.test):
                walk(stmt.body, True)
                walk(stmt.orelse, typing_only)
                continue
            for node in ast.walk(stmt):
                if isinstance(node, _SCOPES):
                    break
                if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                    runtime.setdefault(node.id, []).append((None, None))
                elif isinstance(node, ast.ExceptHandler) and node.name:
                    runtime.setdefault(node.name, []).append((None, None))
            for name in ("body", "orelse", "finalbody"):
                inner = getattr(stmt, name, None)
                if isinstance(inner, list) and inner and isinstance(inner[0], ast.stmt):
                    walk(inner, typing_only)
            for handler in getattr(stmt, "handlers", None) or []:
                walk(handler.body, typing_only)

    walk(tree.body, False)
    declared = {n for node in ast.walk(tree) if isinstance(node, ast.Global) for n in node.names}
    return ModuleScope(runtime, checking, declared)


# ------------------------------------------------------------------------------------------------ verdicts
@dataclass(slots=True)
class Context:
    root: Path
    graph: Graph
    libraries: Libraries
    startup: frozenset[str]
    seams: tuple[str, ...]


def judge_module(sites: list[Site], tree: ast.Module, ctx: Context) -> None:
    """Give each site of one module its verdict, adding the hoisted ones to the graph as it goes."""
    module = sites[0].module
    graph = ctx.graph
    scope = module_scope(tree, graph, module)
    names: dict[str, set[tuple[str, ...]]] = {}
    for site in sites:
        if isinstance(site.node, ast.Import | ast.ImportFrom):
            site.bindings = bindings_of(site.node, module, graph)
            for b in site.bindings:
                names.setdefault(b.name, set()).add(b.identity)
    own_reach: Reach | None = None
    for site in sites:
        if slop._matches(module, ctx.seams) or slop._matches(f"{module}:{site.function}", ctx.seams):
            site.reason, site.detail = "seam", "a declared lazy seam"
            continue
        if isinstance(site.node, ast.Call):
            site.reason, site.detail = "seam", "a dynamic import_module: only a declared seam loads by name"
            continue
        if site.guarded:
            site.reason, site.detail = "optional", "under try/except ImportError: absent by design"
            continue
        clash = _name_clash(site, sites, scope, names, graph)
        if clash:
            site.reason, site.detail = "name", clash
            continue
        targets = graph.targets(site.node, module)
        direct = sorted(o for o in targets.others if ctx.libraries.kind(o) in ("optional", "platform"))
        if direct:
            kind = ctx.libraries.kind(direct[0])
            site.reason = "optional"
            site.detail = f"{direct[0]} is {'one platform' + chr(39) + 's only' if kind == 'platform' else 'an optional library'}"
            continue
        reach = graph.reach(targets.ours, module)
        if reach.cycle:
            site.reason, site.detail = "cycle", " -> ".join(reach.cycle) + _taken(reach.cycle, graph)
            continue
        if own_reach is None:
            own_reach = graph.reach(graph.edges[module], module)
            own_reach.others |= graph.others[module]
        more = sorted(
            o for o in reach.others - own_reach.others if ctx.libraries.kind(o) in ("optional", "platform")
        )
        if more:
            site.reason, site.detail = "optional", f"loads {more[0]} at its top (through {_through(reach, more[0], graph)})"
            continue
        if module in ctx.startup:
            grown = sorted((reach.ours | targets.ours.keys() | targets.others | reach.others) - ctx.startup)
            if grown:
                site.reason = "startup"
                site.detail = f"would load {', '.join(grown[:4])}{f' (+{len(grown) - 4})' if len(grown) > 4 else ''}"
                continue
        graph.add(module, targets)
        own_reach.ours |= reach.ours
        own_reach.others |= reach.others | targets.others


def _name_clash(site: Site, sites: list[Site], scope: ModuleScope, names: dict[str, set[tuple[str, ...]]],
                graph: Graph) -> str:
    node = site.node
    assert isinstance(node, ast.Import | ast.ImportFrom)
    if not isinstance(site.scopes[-1], ast.FunctionDef | ast.AsyncFunctionDef):
        return "in a class body or lambda inside a function"
    source = site.path.read_text(encoding="utf-8").splitlines()
    first, last = source[node.lineno - 1], source[(node.end_lineno or node.lineno) - 1]
    if first[: node.col_offset].strip() or ";" in last[node.end_col_offset or 0 :].split("#")[0]:
        return "shares its line with another statement"
    function = site.scopes[-1]
    for b in site.bindings:
        if b.name in dir(builtins):
            return f"`{b.name}` would shadow the builtin at module scope"
        if len(names[b.name]) > 1:
            return f"`{b.name}` is bound to different things by functions of this module"
        bound = scope.runtime.get(b.name, [])
        if any(identity != b.identity for identity, _ in bound):
            return f"`{b.name}` is bound to something else at module scope"
        if any(other.identity != b.identity for other, _ in scope.checking.get(b.name, [])):
            return f"`{b.name}` is imported differently under TYPE_CHECKING"
        if b.name in scope.globals_in_functions:
            return f"`{b.name}` is assigned through `global` in this module"
        local = scope_bindings(function, graph, site.module).get(b.name, set())
        if local - {b.identity}:
            return f"`{b.name}` is bound otherwise in {site.function}"
        for outer in site.scopes[:-1]:
            if isinstance(outer, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
                if scope_bindings(outer, graph, site.module).get(b.name, set()) - {b.identity}:
                    return f"`{b.name}` is bound in an enclosing function"
        if not _uses(function, b.name):
            return f"`{b.name}` is unused in {site.function}: the import is the effect"
    return ""


def _taken(cycle: list[str], graph: Graph) -> str:
    """The names taken across the cycle's last edge: what the lower module would hold."""
    names = graph.edges.get(cycle[-2], {}).get(cycle[-1], set())
    return f" ({cycle[-2]} takes {', '.join(sorted(names))} from {cycle[-1]})" if names else ""


def _through(reach: Reach, library: str, graph: Graph) -> str:
    for module in sorted(reach.ours):
        if library in graph.others[module]:
            return module
    return "?"


# ------------------------------------------------------------------------------------------------ editing
@dataclass(slots=True)
class Edit:
    start: int  # 0-based line index
    end: int  # exclusive
    lines: list[str]


def plan_edits(path: Path, tree: ast.Module, sites: list[Site], graph: Graph, module: str) -> list[Edit]:
    source = path.read_text(encoding="utf-8").splitlines(keepends=True)
    hoisted = [s for s in sites if not s.reason]
    if not hoisted:
        return []
    scope = module_scope(tree, graph, module)
    present = {stmt for entries in scope.runtime.values() for _, stmt in entries if stmt is not None}
    edits: list[Edit] = []
    new_lines: list[str] = []
    written: set[str] = set()
    removed_per_body: Counter[int] = Counter()
    bodies: dict[int, list[ast.stmt]] = {}
    for site in hoisted:
        node = site.node
        assert isinstance(node, ast.Import | ast.ImportFrom)
        statements = {b.statement for b in site.bindings}
        line = ast.unparse(_absolute_if_needed(node))
        last = source[(node.end_lineno or node.lineno) - 1]
        kept = KEPT_COMMENT.search(last[node.end_col_offset or 0 :])
        if kept:
            line = f"{line}  {kept.group(0)}"
        if not statements <= present and line not in written:
            new_lines.append(line + "\n")
            written.add(line)
        start = node.lineno - 1
        # a comment block right above, at the same indent, that explains the lateness goes too
        top = start
        indent = " " * node.col_offset
        while top > 0 and source[top - 1].startswith(indent + "#"):
            top -= 1
        if top < start and any(LATE_REASON.search(source[i]) for i in range(top, start)):
            start = top
        edits.append(Edit(start, node.end_lineno or node.lineno, []))
        if site.in_body is not None:
            removed_per_body[id(site.in_body)] += 1
            bodies[id(site.in_body)] = site.in_body
    for key, count in removed_per_body.items():
        body = bodies[key]
        if count == len(body):
            first = body[0]
            for edit in edits:
                if edit.end == (first.end_lineno or first.lineno):
                    edit.lines = [" " * first.col_offset + "pass\n"]
                    break
    for site in hoisted:
        for b in site.bindings:
            for other, stmt in scope.checking.get(b.name, []):
                if other.identity == b.identity:
                    edits.append(_drop_alias(source, stmt, b.name))
    if new_lines:
        at, before, after = _insertion(tree, source)
        edits.append(Edit(at, at, [*before, *new_lines, *after]))
    return _merge(edits)


def _absolute_if_needed(node: ast.Import | ast.ImportFrom) -> ast.Import | ast.ImportFrom:
    return node  # relative imports stay relative: the module does not move


def _drop_alias(source: list[str], stmt: ast.Import | ast.ImportFrom, name: str) -> Edit:
    keep = [a for a in stmt.names if (a.asname or a.name.split(".")[0]) != name]
    start, end = stmt.lineno - 1, stmt.end_lineno or stmt.lineno
    if not keep:
        return Edit(start, end, [])
    clone = ast.ImportFrom(stmt.module, keep, stmt.level) if isinstance(stmt, ast.ImportFrom) else ast.Import(keep)
    return Edit(start, end, [" " * stmt.col_offset + ast.unparse(clone) + "\n"])


def _insertion(tree: ast.Module, source: list[str]) -> tuple[int, list[str], list[str]]:
    """Where the leading import block ends, and the blank lines a new block needs."""
    body = tree.body
    at, index = 0, 0
    has_doc = bool(body) and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
    if has_doc:
        at, index = body[0].end_lineno or 0, 1
    last_import = None
    while index < len(body) and isinstance(body[index], ast.Import | ast.ImportFrom):
        last_import = body[index]
        index += 1
    if last_import is not None:
        return last_import.end_lineno or 0, [], []
    if not has_doc and source and source[0].startswith("#!"):
        at = 1
    return at, (["\n"] if at else []), ["\n"]


def _merge(edits: list[Edit]) -> list[Edit]:
    """Edits sorted bottom-up; a deletion inside a TYPE_CHECKING rewrite of the same lines wins once."""
    unique: dict[tuple[int, int, bool], Edit] = {}
    for edit in edits:
        unique.setdefault((edit.start, edit.end, edit.start == edit.end), edit)
    return sorted(unique.values(), key=lambda e: (e.start, e.end), reverse=True)


def apply_edits(path: Path, edits: list[Edit]) -> str:
    source = path.read_text(encoding="utf-8").splitlines(keepends=True)
    for edit in edits:
        source[edit.start : edit.end] = edit.lines
    text = "".join(source)
    return _drop_empty_type_checking(text)


def _drop_empty_type_checking(text: str) -> str:
    """An `if TYPE_CHECKING:` block left with no statement loses its header (ruff then drops the unused
    `TYPE_CHECKING` itself)."""
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^if (typing\.)?TYPE_CHECKING:\s*$", line):
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j >= len(lines) or not lines[j].startswith((" ", "\t")):
                i = j
                continue
        out.append(line)
        i += 1
    return "".join(out)


# ------------------------------------------------------------------------------------------------- the run
def package_modules(graph: Graph, package: str) -> list[str]:
    return sorted(m for m in graph.modules if m == package or m.startswith(package + "."))


def late_count(graph: Graph, modules: list[str], config) -> int:
    return sum(
        1
        for m in modules
        for s in slop.scan_file(graph.modules[m].path, m, config)
        if s.kind == "late_import"
    )


def find_sites(graph: Graph, modules: list[str]) -> dict[str, list[Site]]:
    found: dict[str, list[Site]] = {}
    for m in modules:
        finder = _Finder(graph.modules[m].path, m)
        finder.visit(graph.trees[m])
        if finder.sites:
            found[m] = sorted(finder.sites, key=lambda s: (s.line, getattr(s.node, "col_offset", 0)))
    return found


def ruff_fix(root: Path, paths: list[Path]) -> None:
    ruff = shutil.which("ruff", path=str(Path(sys.executable).parent)) or shutil.which("ruff")
    if ruff and paths:
        subprocess.run(
            [ruff, "check", "--select", "I001,F401", "--fix", "--quiet", "--exit-zero", *map(str, paths)],
            cwd=root, check=False, capture_output=True,
        )


def run(root: Path, package: str, write: bool, confirm: bool) -> tuple[list[str], int]:
    python = Path(sys.executable)
    config = slop.load_config(root / "scripts" / "lint" / "slop.toml")
    graph = Graph(root)
    modules = package_modules(graph, package)
    if not modules:
        raise SystemExit(f"hoist: no module named {package} or under it")
    before = late_count(graph, modules, config)
    startup = startup_modules(python)
    ctx = Context(root, graph, Libraries(root), startup, config.lazy_seams)
    sites = find_sites(graph, modules)
    for m, found in sites.items():
        judge_module(found, graph.trees[m], ctx)
    every = [s for found in sites.values() for s in found]
    hoisted = [s for s in every if not s.reason]
    report: list[str] = []
    failed = False
    if write and hoisted:
        failures_before = import_failures(python, modules) if confirm else {}
        originals: dict[Path, str] = {}
        for m, found in sites.items():
            edits = plan_edits(graph.modules[m].path, graph.trees[m], found, graph, m)
            if edits:
                path = graph.modules[m].path
                originals[path] = path.read_text(encoding="utf-8")
                path.write_text(apply_edits(path, edits), encoding="utf-8")
        ruff_fix(root, list(originals))
        if confirm:
            failed = _confirm(root, python, modules, failures_before, originals, sites, graph, startup, report)
    after = late_count(Graph(root), modules, config) if write else before - sum(
        1 for s in hoisted if isinstance(s.node, ast.Import | ast.ImportFrom)
    )
    hoisted = [s for s in every if not s.reason]
    left = [s for s in every if s.reason]
    report[:0] = _summary(root, package, before, hoisted, left, after, write)
    return report, 1 if failed else 0


def _confirm(root: Path, python: Path, modules: list[str], failures_before: dict[str, str],
             originals: dict[Path, str], sites: dict[str, list[Site]], graph: Graph, startup: frozenset[str],
             report: list[str]) -> bool:
    """Import every module of the package fresh; put back the files a new failure names. Then measure the
    start-up set again."""
    by_path = {graph.modules[m].path: m for m in sites}
    for _ in range(4):
        now = import_failures(python, modules)
        new = {m: e for m, e in now.items() if m not in failures_before}
        if not new:
            break
        put_back = set()
        for m, error in new.items():
            named = {p for p in originals if str(p) in error}
            put_back |= named or ({graph.modules[m].path} & set(originals))
            if not named and graph.modules[m].path not in originals:
                put_back |= set(originals)  # nothing named: undo everything rather than guess
        for path in put_back:
            path.write_text(originals.pop(path), encoding="utf-8")
            for s in sites.get(by_path.get(path, ""), []):
                if not s.reason:
                    culprit = next(iter(new.values())).strip().splitlines()[-1]
                    s.reason, s.detail = "cycle", f"confirmed by a fresh import: {culprit}"
    else:
        report.append("FAILED: modules still fail to import after putting files back: " + ", ".join(sorted(new)))
        return True
    grown = sorted(startup_modules(python) - startup)
    if grown:
        report.append(f"FAILED: the start-up set grew by {len(grown)}: {', '.join(grown[:12])}")
        return True
    report.append(f"confirmed: {len(modules)} modules import fresh as before; the start-up set did not grow")
    return False


def _summary(root: Path, package: str, before: int, hoisted: list[Site], left: list[Site], after: int,
             write: bool) -> list[str]:
    counted = [s for s in left if not (s.reason == "seam" and s.detail == "a declared lazy seam")]
    lines = [
        f"{package}: sites before {before}, {'hoisted' if write else 'would hoist'} {len(hoisted)}, "
        f"left {len(counted)}, sites after {after}"
    ]
    by_reason: dict[str, list[Site]] = {}
    for s in left:
        by_reason.setdefault(s.reason, []).append(s)
    for reason in REASONS:
        group = by_reason.get(reason, [])
        if not group:
            continue
        lines.append(f"left, {REASONS[reason]}: {len(group)}")
        for s in group:
            lines.append(f"  {s.where(root)}: {s.text()[:70]} (in {s.function}): {s.detail}")
    cycles = sorted({s.detail for s in left if s.reason == "cycle" and "->" in s.detail})
    if cycles:
        lines.append(f"cycles ({len(cycles)}): the names across the last edge usually belong in the lower module")
        lines += [f"  {c}" for c in cycles]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--package", required=True, help="hermes.X, a subpackage, pm or hermes_plugin")
    parser.add_argument("--write", action="store_true", help="hoist; without it only report")
    parser.add_argument("--no-confirm", action="store_true", help="skip the fresh imports and start-up check")
    parser.add_argument("--root", type=Path, default=REPO, help="the checkout (default: this script's)")
    args = parser.parse_args(argv)
    report, status = run(args.root.resolve(), args.package, args.write, not args.no_confirm)
    print("\n".join(report))
    return status


if __name__ == "__main__":
    sys.exit(main())
