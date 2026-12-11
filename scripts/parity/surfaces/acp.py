"""ACP methods the agent serves to an editor (`acp`): one row per JSON-RPC method (`session/new`).

`main` (`probes/main_acp.py`): the ACP SDK's own router built over the agent class `acp_adapter/entry.py` runs,
keeping the methods whose handler `main` defines (not the SDK protocol's stubs). The rewrite runs the same SDK: the
methods of its `Agent` class in `hermes.rpc.acp.verbs` (read with `ast`) named as the SDK's router names them
(`ROUTES`), leaving out a method whose whole body is a `raise` (it refuses, as an unserved method does). Both sides
are the SDK's table, so the extraction is mechanical; what it does not cover is the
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
AGENT = "src/hermes/rpc/acp/verbs.py"
# The SDK's router (`acp.agent.router.build_agent_router`, agent-client-protocol 0.9.0): agent method -> ACP method.
ROUTES = {"initialize": ("initialize", "request"), "new_session": ("session/new", "request"),
          "load_session": ("session/load", "request"), "list_sessions": ("session/list", "request"),
          "close_session": ("session/close", "request"), "set_session_mode": ("session/set_mode", "request"),
          "prompt": ("session/prompt", "request"), "set_session_model": ("session/set_model", "request"),
          "set_config_option": ("session/set_config_option", "request"),
          "authenticate": ("authenticate", "request"), "fork_session": ("session/fork", "request"),
          "resume_session": ("session/resume", "request"), "cancel": ("session/cancel", "notification")}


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
    agent = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Agent"), None)
    for node in agent.body if agent is not None else ():
        if not isinstance(node, ast.AsyncFunctionDef) or node.name not in ROUTES:
            continue
        body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
        if len(body) == 1 and isinstance(body[0], ast.Raise):
            continue
        method, kind = ROUTES[node.name]
        rows[method] = Row("acp", method, kind, f"{AGENT}:{node.lineno}")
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
