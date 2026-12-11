"""ACP methods the agent serves to an editor (`acp`): one row per JSON-RPC method (`session/new`).

`main` (`probes/main_acp.py`): the ACP SDK's own router built over the agent class `acp_adapter/entry.py` runs,
keeping the methods whose handler `main` defines (not the SDK protocol's stubs). The rewrite: the agent's
`requests` table in `hermes.rpc.acp._agent` (its keys, read with `ast`) and the notifications `on_notification`
compares `method` with. Both sides are tables, so the extraction is mechanical; what it does not cover is the
`session/update` kinds and the requests the agent sends the editor (`session/request_permission`), which are
behaviour, not served methods.

Proofs: a test function in `tests/e2e/test_rpc_acp*.py` or `tests/differential/test_rpc_acp*.py` whose body
names a method as a string literal (it sends it).
"""

import ast
import functools
from collections.abc import Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, run_in_main

_PROBES = Path(__file__).resolve().parents[1] / "probes"
AGENT = "src/hermes/rpc/acp/_agent.py"


def _scratch() -> Path:
    return Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")


@functools.cache
def _main(main: Path) -> tuple[Row, ...]:
    data = run_in_main(main, _PROBES / "main_acp.py", _scratch())
    assert isinstance(data, list)
    return tuple(Row("acp", r["id"], r["label"], r["where"]) for r in data)


def main_rows(main: Path) -> list[Row]:
    return list(_main(main))


def rewrite_rows(repo: Path) -> list[Row]:
    path = repo / AGENT
    if not path.is_file():
        return []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rows: dict[str, Row] = {}
    for node in ast.walk(tree):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
            node, ast.AnnAssign) else []
        value = getattr(node, "value", None)
        if any(isinstance(t, ast.Attribute) and t.attr == "requests" for t in targets) and isinstance(value, ast.Dict):
            for key in value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    rows.setdefault(key.value, Row("acp", key.value, "request", f"{AGENT}:{key.lineno}"))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "on_notification":
            for compare in ast.walk(node):
                if (isinstance(compare, ast.Compare) and isinstance(compare.left, ast.Name)
                        and compare.left.id == "method" and isinstance(compare.ops[0], ast.Eq)
                        and isinstance(compare.comparators[0], ast.Constant)):
                    name = str(compare.comparators[0].value)
                    rows.setdefault(name, Row("acp", name, "notification", f"{AGENT}:{compare.lineno}"))
    return sorted(rows.values())


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    wanted = {r.id for r in rows}
    by_id: dict[str, list[str]] = {}
    tests = [*(repo / "tests" / "e2e").glob("test_rpc_acp*.py"), *(repo / "tests" / "differential").glob(
        "test_rpc_acp*.py")]
    for path in sorted(tests):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for func in tree.body:
            if not (isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and func.name.startswith("test_")):
                continue
            named = {n.value for n in ast.walk(func) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
            for method in sorted(named & wanted):
                by_id.setdefault(method, []).append(f"{path.relative_to(repo).as_posix()}::{func.name}")
    return Proofs({k: tuple(v) for k, v in by_id.items()})


SURFACES = (Surface("acp", "rpc", main_rows, rewrite_rows, proofs),)
