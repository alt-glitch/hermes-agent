"""HTTP endpoints of the gateway's API server (`gateway-api`): one row per route, `METHOD /path/{}/...`.

Ids write every path parameter as `{}` (the two trees name them differently); the label keeps `main`'s names.
`main` (`probes/main_gateway_api.py`): `APIServerAdapter._http_route_table`, the table its `connect()` registers,
plus one row for the `/p/{profile}/` mirrors. The web dashboard's routes (`hermes dashboard`) are not this surface:
the dashboard is out by decision (FRESH.md, "The web dashboard is out"), so they are not rows.

The rewrite routes with `match request.method, path` and `if ... request.method == "..."` in `hermes.gateway.api.openai`
and `hermes.gateway.process.host` (no table); this module reads those with `ast`: an exact path, or the
`startswith`/`endswith` literals of a guard joined by `{}`. `/api/sessions` (`hermes.gateway.api.sessions`) routes by
`match method, <path segments>`: each case's list pattern is read as segments (a literal, or `{}` for a capture), and
a case that hands the rest of the path to another method of the class (`self._one(..., rest)`) is followed into it.
Least trusted: a guard this reader does not know (a regex, a helper call) would drop a route; the ones in use
today are `==`, `in`, `startswith`, `endswith`, `count`.

Proofs: a test in `tests/e2e/` or `tests/differential/` that calls `<client>.<verb>("METHOD", "/path"...)` (an
f-string path counts its placeholders as `{}`) proves that route.
"""

import ast
import functools
import re
from collections.abc import Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, run_in_main

_PROBES = Path(__file__).resolve().parents[1] / "probes"
FILES = ("src/hermes/gateway/api/openai.py", "src/hermes/gateway/process/host.py")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
_PARAM = re.compile(r"\{[^}]*\}")


def _scratch() -> Path:
    return Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")


@functools.cache
def _main(main: Path) -> tuple[Row, ...]:
    data = run_in_main(main, _PROBES / "main_gateway_api.py", _scratch())
    assert isinstance(data, list)
    return tuple(Row("gateway-api", r["id"], r["label"], r["where"]) for r in data)


def main_rows(main: Path) -> list[Row]:
    return list(_main(main))


def _const(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _is_path(node: ast.AST) -> bool:
    return (isinstance(node, ast.Name) and node.id == "path") or (isinstance(node, ast.Attribute)
                                                                   and node.attr == "path")


def _route(test: ast.AST | None) -> tuple[str | None, list[str]]:
    """The method and paths a dispatch test accepts: `(None, [])` when it is not a route."""
    method: str | None = None
    exact: list[str] = []
    prefix = suffix = ""
    parts = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And) else [test]
    for part in parts:
        if isinstance(part, ast.Compare) and len(part.ops) == 1:
            left, op, right = part.left, part.ops[0], part.comparators[0]
            if isinstance(left, ast.Attribute) and left.attr == "method" and isinstance(op, ast.Eq):
                method = _const(right)
            elif _is_path(left) and isinstance(op, ast.Eq) and _const(right):
                exact.append(_const(right) or "")
            elif _is_path(left) and isinstance(op, ast.In) and isinstance(right, ast.Tuple):
                exact.extend(c for c in map(_const, right.elts) if c)
        elif isinstance(part, ast.Call) and isinstance(part.func, ast.Attribute) and _is_path(part.func.value):
            literal = _const(part.args[0]) if part.args else None
            if part.func.attr == "startswith" and literal:
                prefix = literal
            elif part.func.attr == "endswith" and literal:
                suffix = literal
    if exact:
        return method, exact
    if prefix:
        return method, [prefix.rstrip("/") + "/{}" + suffix]
    return method, []


def _rows_of(repo: Path, path: Path) -> list[Row]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rel = path.relative_to(repo).as_posix()
    found: list[tuple[str, str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Match) and isinstance(node.subject, ast.Tuple):
            for case in node.cases:
                pattern = case.pattern
                if not isinstance(pattern, ast.MatchSequence) or len(pattern.patterns) != 2:
                    continue
                verb, where = pattern.patterns
                method = _const(verb.value) if isinstance(verb, ast.MatchValue) else "ANY"
                if isinstance(where, ast.MatchValue) and _const(where.value):
                    paths = [_const(where.value) or ""]
                else:
                    paths = _route(case.guard)[1]
                found.extend((method or "ANY", p, case.pattern.lineno) for p in paths)
        elif isinstance(node, ast.If):
            method, paths = _route(node.test)
            if method:
                found.extend((method, p, node.lineno) for p in paths)
            elif any(isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "startswith"
                     and c.args and _const(c.args[0]) == "/p/" for c in ast.walk(node.test)):
                found.append(("ANY", "/p/{}/", node.lineno))
    return [Row("gateway-api", f"{m} {p}", f"{m} {p}", f"{rel}:{line}") for m, p, line in found]


SEGMENTED = (("src/hermes/gateway/api/sessions.py", "handle", ("api", "sessions")),)


def _segments(pattern: ast.pattern) -> tuple[list[str], bool] | None:
    """The path segments a list pattern matches, and whether it ends in a `*rest` handed on; None if not a list."""
    if not isinstance(pattern, ast.MatchSequence):
        return None
    out: list[str] = []
    for element in pattern.patterns:
        if isinstance(element, ast.MatchStar):
            return out, True
        if isinstance(element, ast.MatchValue) and _const(element.value):
            out.append(_const(element.value) or "")
        elif isinstance(element, ast.MatchAs):
            out.append("{}")
        else:
            return None
    return out, False


def _segmented(rel: str, methods: dict[str, ast.AST], name: str, prefix: tuple[str, ...],
               method: str | None) -> list[tuple[str, str, int]]:
    found: list[tuple[str, str, int]] = []
    for node in ast.walk(methods[name]):
        if not (isinstance(node, ast.Match) and isinstance(node.subject, ast.Tuple)):
            continue
        for case in node.cases:
            if not isinstance(case.pattern, ast.MatchSequence) or len(case.pattern.patterns) != 2:
                continue
            verb, where = case.pattern.patterns
            here = _const(verb.value) if isinstance(verb, ast.MatchValue) else method
            read = _segments(where)
            if read is None:
                continue
            segments, handed = read
            path = (*prefix, *segments)
            if not handed:
                found.append((here or "ANY", "/" + "/".join(path), case.pattern.lineno))
                continue
            for call in ast.walk(ast.Module(body=case.body, type_ignores=[])):
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                        and call.func.attr in methods and call.func.attr != name):
                    found.extend(_segmented(rel, methods, call.func.attr, path, here))
    return found


def _segmented_rows(repo: Path, rel: str, entry: str, prefix: tuple[str, ...]) -> list[Row]:
    tree = ast.parse((repo / rel).read_text(encoding="utf-8"))
    methods = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if entry not in methods:
        return []
    return [Row("gateway-api", f"{m} {p}", f"{m} {p}", f"{rel}:{line}")
            for m, p, line in _segmented(rel, methods, entry, prefix, None)]


@functools.cache
def _rewrite(repo: Path) -> tuple[Row, ...]:
    rows: dict[str, Row] = {}
    for name in FILES:
        if (repo / name).is_file():
            for row in _rows_of(repo, repo / name):
                rows.setdefault(row.id, row)
    for rel, entry, prefix in SEGMENTED:
        if (repo / rel).is_file():
            for row in _segmented_rows(repo, rel, entry, prefix):
                rows.setdefault(row.id, row)
    return tuple(rows.values())


def rewrite_rows(repo: Path) -> list[Row]:
    return list(_rewrite(repo))


def _calls(func: ast.AST) -> set[str]:
    """`METHOD /path` ids of the HTTP calls in a test body (`x.call("GET", f"/v1/runs/{run}")`)."""
    ids: set[str] = set()
    for node in ast.walk(func):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        method, target = _const(node.args[0]), node.args[1]
        if method not in METHODS:
            continue
        if isinstance(target, ast.JoinedStr):
            text = "".join(_const(v) or "{}" for v in target.values)
        else:
            text = _const(target) or ""
        if text.startswith("/"):
            ids.add(f"{method} {_PARAM.sub('{}', text.split('?')[0])}")
    return ids


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    wanted = {r.id for r in rows}
    by_id: dict[str, list[str]] = {}
    for folder in ("e2e", "differential"):
        for path in sorted((repo / "tests" / folder).glob("test_*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in tree.body:
                if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and func.name.startswith("test_"):
                    for route in sorted(_calls(func) & wanted):
                        by_id.setdefault(route, []).append(f"{path.relative_to(repo).as_posix()}::{func.name}")
    return Proofs({k: tuple(v) for k, v in by_id.items()})


SURFACES = (Surface("gateway-api", "gateway", main_rows, rewrite_rows, proofs),)
