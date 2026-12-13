"""Messaging platforms (`platforms`): one row per platform (`telegram`) and one per capability (`telegram:edit`).

`main` (`probes/main_platforms.py`, run in `main`'s Python): its adapter classes, and which `BasePlatformAdapter`
methods each overrides through its MRO (`send_voice` -> `outbound:voice`, `edit_message` -> `edit`,
`create_handoff_thread` -> `threads`, `send_draft` -> `drafts`, `play_tts` -> `voice`), `main`'s own
`supports_exec_approval_buttons()` for `buttons`, a reaction-setting method for `reactions`, and the
`MessageType` kinds its source builds events with for `inbound:<kind>`. `api_server` gets its platform row only
(its features are the `gateway-api` surface); `local` (the desktop's in-process session) is not a platform.

The rewrite: `hermes.gateway.platforms.SPECS`, and per adapter the `AdapterCaps(...)` it declares, read with `ast`
(several adapters build their caps in `__init__` from settings; a flag set from a setting counts as present):
`edit`, `delete`, `typing`, `reactions`, `threads`, `buttons`, `drafts`, and `files` -> `outbound:<kind>`
(`audio` and `voice` both answer `main`'s `send_voice`). `inbound:<kind>`: the `MediaKind` members named in the
functions that build `MediaRef`s, and in the module constants and same-module helpers those functions use.
Least trusted: `threads` (in `main` it is "opens a thread", in the rewrite "replies thread") and `inbound:*` on both
sides (source references, not behaviour).
"""

import ast
import functools
import importlib.util
import re
from collections.abc import Callable, Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, run_in_main

_PROBES = Path(__file__).resolve().parents[1] / "probes"
FLAGS = ("edit", "delete", "typing", "reactions", "threads", "buttons", "drafts")
OUTBOUND = {"IMAGE": "image", "VOICE": "voice", "AUDIO": "voice", "VIDEO": "video", "DOCUMENT": "document",
            "STICKER": "sticker"}
INBOUND = {"IMAGE": "image", "VOICE": "voice", "AUDIO": "audio", "VIDEO": "video", "DOCUMENT": "document",
           "STICKER": "sticker"}
GATEWAY_OWNED = {"telegram", "loopback", "api_server"}


def _scratch() -> Path:
    return Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")


@functools.cache
def _main_probe(main: Path) -> tuple[Row, ...]:
    data = run_in_main(main, _PROBES / "main_platforms.py", _scratch())
    assert isinstance(data, list)
    return tuple(Row("platforms", r["id"], r["label"], r["where"]) for r in data)


def main_rows(main: Path) -> list[Row]:
    return list(_main_probe(main))


def _kinds(node: ast.AST | None) -> set[str]:
    if node is None:
        return set()
    return {n.attr for n in ast.walk(node)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "MediaKind"}


def _is_call(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Call) and (
        (isinstance(node.func, ast.Name) and node.func.id == name)
        or (isinstance(node.func, ast.Attribute) and node.func.attr == name))


class _Lazy(dict):
    """Names for `eval`, each evaluated from its assignment on first use."""

    def __init__(self, scope: dict[str, ast.AST], evaluate: Callable[[ast.expr], object]) -> None:
        super().__init__()
        self.scope = scope
        self.evaluate = evaluate

    def __missing__(self, name: str) -> object:
        node = self.scope.get(name)
        if not isinstance(node, ast.expr):
            raise KeyError(name)
        self[name] = value = self.evaluate(node)
        return value


class _Module:
    """One parsed adapter module: its constants, functions, `AdapterCaps(...)` calls and `MediaRef` builders."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.tree = ast.parse(path.read_text(encoding="utf-8"))
        self.constants: dict[str, ast.AST] = {}
        self.functions: dict[str, ast.AST] = {}
        for node in self.tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        self.constants[target.id] = node.value
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions[node.name] = node

    def files(self, call: ast.Call, value: ast.expr | None) -> set[str]:
        """The `MediaKind` names a `files=` expression evaluates to, its names looked up in the module's constants
        and the assignments of the function around the call (`frozenset(MediaKind) - {MediaKind.STICKER}`)."""
        if value is None:
            return set()
        from hermes_plugin.platform import MediaKind

        scope = dict(self.constants)
        for func in ast.walk(self.tree):
            if isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)) and call in ast.walk(func):
                for node in ast.walk(func):
                    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                        scope[node.targets[0].id] = node.value
        env = {"__builtins__": {"frozenset": frozenset, "set": set}, "MediaKind": MediaKind}

        def evaluate(node: ast.expr) -> object:
            return eval(compile(ast.Expression(node), str(self.path), "eval"), env, _Lazy(scope, evaluate))

        try:
            return {kind.name for kind in evaluate(value)}  # type: ignore[attr-defined]
        except Exception:  # an expression this reader cannot evaluate: fall back to the names it mentions
            return _kinds(value)

    def caps(self) -> list[ast.Call]:
        return [n for n in ast.walk(self.tree) if _is_call(n, "AdapterCaps")]

    def inbound(self) -> dict[str, int]:
        found: dict[str, int] = {}
        builders = [f for f in ast.walk(self.tree) if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and any(_is_call(n, "MediaRef") for n in ast.walk(f))]
        for func in builders:
            kinds = _kinds(func)
            for n in ast.walk(func):
                if isinstance(n, ast.Name) and n.id in self.constants:
                    kinds |= _kinds(self.constants[n.id])
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in self.functions:
                    kinds |= _kinds(self.functions[n.func.id])
            for kind in kinds:
                found.setdefault(kind, func.lineno)
        return found


def _module_files(repo: Path, factory: str) -> list[Path]:
    module = factory.partition(":")[0]
    base = repo / "src" / Path(*module.split("."))
    return sorted(base.glob("*.py")) if base.is_dir() else [base.with_suffix(".py")]


def _rel(repo: Path, path: Path, line: int) -> str:
    return f"{path.relative_to(repo).as_posix()}:{line}"


def _platform_rows(repo: Path, name: str, label: str, factory: str) -> list[Row]:
    caps: dict[str, tuple[str, str]] = {}
    modules = [_Module(f) for f in _module_files(repo, factory)]
    home = next(m for m in modules if len(modules) == 1 or m.path.name == "__init__.py")
    create = home.functions.get(factory.partition(":")[2])
    for module in modules:
        for call in module.caps():
            keywords = {k.arg: k.value for k in call.keywords if k.arg}
            at = _rel(repo, module.path, call.lineno)
            for flag in FLAGS:
                value = keywords.get(flag)
                if value is not None and not (isinstance(value, ast.Constant) and not value.value):
                    caps.setdefault(flag, (f"declares {flag}", at))
            for kind in module.files(call, keywords.get("files")):
                if kind in OUTBOUND:
                    caps.setdefault(f"outbound:{OUTBOUND[kind]}", (f"sends {OUTBOUND[kind]} natively", at))
        for kind, line in module.inbound().items():
            if kind in INBOUND:
                caps.setdefault(f"inbound:{INBOUND[kind]}", (f"receives {INBOUND[kind]} messages",
                                                             _rel(repo, module.path, line)))
    rows = [Row("platforms", name, label, _rel(repo, home.path, getattr(create, "lineno", 1)))]
    rows.extend(Row("platforms", f"{name}:{cap}", text, at) for cap, (text, at) in sorted(caps.items()))
    return rows


@functools.cache
def _rewrite(repo: Path) -> tuple[Row, ...]:
    from hermes.gateway.platforms import SPECS

    rows: list[Row] = []
    for spec in SPECS:
        rows.extend(_platform_rows(repo, spec.name, spec.label, spec.factory))
    if importlib.util.find_spec("hermes.gateway.api.openai") is not None:
        rows.append(Row("platforms", "api_server", "OpenAI-compatible API server",
                        "src/hermes/gateway/api/openai.py:1"))
    return tuple(rows)


def rewrite_rows(repo: Path) -> list[Row]:
    return list(_rewrite(repo))


_TEST = re.compile(r"test_(?:platform|gateway)_(\w+?)_vs_main\.py$")
CAPABILITY_TEST = "tests/differential/test_platform_capabilities_vs_main.py::test_capability"
CAPABILITY_RIGS = "tests/differential/capabilities"


def _capability_cases(repo: Path) -> set[str]:
    """`<platform>:<capability>` for each key of `CASES` in a module of `capabilities/` that names its
    `PLATFORM`: the rows `test_capability[<row>]` runs (read with `ast`, nothing imported)."""
    found: set[str] = set()
    for path in sorted((repo / CAPABILITY_RIGS).glob("*.py")):
        names: dict[str, ast.expr] = {}
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                names[node.targets[0].id] = node.value
        platform, cases = names.get("PLATFORM"), names.get("CASES")
        if not (isinstance(platform, ast.Constant) and isinstance(cases, ast.Dict)):
            continue
        found |= {f"{platform.value}:{key.value}" for key in cases.keys
                  if isinstance(key, ast.Constant) and isinstance(key.value, str)}
    return found


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    """`tests/differential/test_platform_<name>[_<aspect>]_vs_main.py` (and `test_gateway_<name>_...`) prove the
    platform row `<name>` (the longest platform name that prefixes the file's stem). A capability row
    `<name>:<capability>` is proven by `test_platform_capabilities_vs_main.py::test_capability[<row>]` when
    `capabilities/<module>.py` has a case for it."""
    names = sorted({r.id for r in rows if ":" not in r.id}, key=len, reverse=True)
    by_id: dict[str, list[str]] = {}
    for path in sorted((repo / "tests" / "differential").glob("test_*_vs_main.py")):
        match = _TEST.match(path.name)
        if not match:
            continue
        stem = match.group(1)
        name = next((n for n in names if stem == n or stem.startswith(f"{n}_")), None)
        if name:
            by_id.setdefault(name, []).append(path.relative_to(repo).as_posix())
    ids = {r.id for r in rows}
    for row_id in sorted(_capability_cases(repo) & ids):
        by_id.setdefault(row_id, []).append(f"{CAPABILITY_TEST}[{row_id}]")
    return Proofs({k: tuple(v) for k, v in by_id.items()})


def owner_of(row: Row) -> str:
    return "gateway" if row.id.split(":")[0] in GATEWAY_OWNED else "platforms"


SURFACES = (Surface("platforms", "platforms", main_rows, rewrite_rows, proofs, owner_of),)
