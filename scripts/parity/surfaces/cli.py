"""`hermes` command paths (`cli`) and their arguments (`cli-flags`).

`main`: its argparse tree, built by importing `hermes_cli.main._build_cli_parser` in `main`'s Python
(`probes/main_cli.py`). The rewrite: its static command table (`hermes.cli.table`), where a path whose
`handler` is None is not built (it answers "not in this build"). A flag exists when its path is built and
the table lists it; whether the handler honours it is what a comparison test proves.
"""

import ast
import functools
import importlib
from pathlib import Path

from mentions import backticked, comparison_files, summary
from rows import Proofs, Row, Surface, run_in_main

_PROBES = Path(__file__).resolve().parents[1] / "probes"

# Top-level command -> the lead whose plan owns it (services.md "The map", cli.md, the overall lead's queue).
# A command not listed is the cli lead's.
OWNERS = {
    **dict.fromkeys(
        ("setup", "model", "update", "backup", "import", "kanban", "project", "memory", "insights", "webhook",
         "pause", "resume", "debug", "security", "worktree", "migrate", "secrets", "vault", "egress", "console",
         "cloud", "journey", "pets", "verify", "monitoring", "prompt-size", "moa", "fallback", "portal", "proxy",
         "usage", "codex-runtime"),
        "services"),
    **dict.fromkeys(("uninstall",), "pm"),
    **dict.fromkeys(("login", "logout", "auth"), "model"),
    **dict.fromkeys(("cron",), "cron"),
    **dict.fromkeys(("gateway", "whatsapp", "whatsapp-cloud", "slack", "send", "peer"), "gateway"),
    **dict.fromkeys(("lsp", "mcp", "computer-use", "browser", "hooks", "approvals", "bundles", "curator", "skills",
                     "connectors"), "tools"),
    **dict.fromkeys(("checkpoints",), "agent"),
    **dict.fromkeys(("plugins",), "plugins"),
    **dict.fromkeys(("acp", "serve"), "rpc"),
    **dict.fromkeys(("desktop",), "desktop-main"),
}


@functools.cache
def _main_probe(main: Path, scratch: Path) -> dict[str, list[dict[str, str]]]:
    data = run_in_main(main, _PROBES / "main_cli.py", scratch)
    assert isinstance(data, dict)
    return data


def _scratch() -> Path:
    return Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")


def main_rows(main: Path) -> list[Row]:
    return [Row("cli", r["id"], r["label"], r["where"]) for r in _main_probe(main, _scratch())["cli"]]


def main_flag_rows(main: Path) -> list[Row]:
    return [Row("cli-flags", r["id"], r["label"], r["where"]) for r in _main_probe(main, _scratch())["cli-flags"]]


def _arg_id(flags: tuple[str, ...], options: dict[str, object]) -> str:
    if flags and flags[0].startswith("-"):
        longs = [f for f in flags if f.startswith("--")]
        return (longs or list(flags))[0]
    return f"<{options.get('dest') or flags[0]}>"


@functools.cache
def _table() -> tuple[tuple[Row, ...], tuple[Row, ...]]:
    from hermes.cli.spec import Arg
    from hermes.cli.table import COMMANDS, ROOT

    specs = [ROOT]
    for module in dict.fromkeys(top.module for top in COMMANDS):
        specs.extend(importlib.import_module(f"hermes.cli.table.{module}").NODES)
    paths: list[Row] = []
    flags: list[Row] = []
    for spec in specs:
        if spec.handler is None and spec.path:
            continue
        name = " ".join(("hermes", *spec.path))
        where = spec.handler or "hermes.cli.commands.chat:main"
        paths.append(Row("cli", name, str(spec.help or ""), where))
        for arg in spec.arguments:
            if isinstance(arg, Arg):
                options = dict(arg.options)
                label = options.get("help")
                flags.append(Row("cli-flags", f"{name} {_arg_id(arg.flags, options)}",
                                 label if isinstance(label, str) else "", where))
    return tuple(paths), tuple(flags)


def rewrite_rows(repo: Path) -> list[Row]:
    return list(_table()[0])


def rewrite_flag_rows(repo: Path) -> list[Row]:
    return list(_table()[1])


def owner_of(row: Row) -> str:
    words = row.id.split()
    if len(words) < 2 or words[1].startswith(("-", "<")):
        return "cli"
    return OWNERS.get(words[1], "cli")


# --- proofs: which comparison tests run which command path ---------------------------------------------

def _literals(node: ast.AST) -> list[list[str]]:
    """String literals under `node`, as word lists: each string split on spaces, and each list or tuple of
    strings as one sequence (`["cron", "list"]`)."""
    found: list[list[str]] = []
    for sub in ast.walk(node):
        if isinstance(sub, ast.List | ast.Tuple):
            words = [e.value for e in sub.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            if len(words) >= 2:
                found.append(words)
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str) and " " in sub.value.strip():
            found.extend([line.split() for line in sub.value.splitlines() if line.strip()])
    return found


def _paths_in(words: list[str], paths: frozenset[tuple[str, ...]]) -> set[tuple[str, ...]]:
    """The command path a word list runs: `hermes a b ...`, or `a b ...` (two words at least), from its start.
    A sentence that mentions a command (`run hermes mcp add`) is not a run of it."""
    start = 1 if words and (words[0] == "hermes" or words[0].endswith("/hermes")) else 0
    rest = tuple(words[start:start + 4])
    for cut in range(len(rest), 0, -1):
        if rest[:cut] in paths and (cut >= 2 or start == 1):
            return {rest[:cut]}
    return set()


def _named_paths(repo: Path, file: Path, paths: frozenset[tuple[str, ...]]) -> set[tuple[str, ...]]:
    """Command paths the file's docstring summary names in backticks (`hermes config show`, `doctor`)."""
    hits = set()
    text = summary(file)
    for span in backticked(text):
        words = span.split()
        if len(words) == 1 and "hermes" not in text:
            continue  # a lone `memory` in a sentence about tools names the tool, not the command
        words = words[1:] if words[:1] == ["hermes"] else words
        for cut in range(min(len(words), 4), 0, -1):
            if tuple(words[:cut]) in paths:
                hits.add(tuple(words[:cut]))
                break
    return hits


def _run_paths(file: Path, paths: frozenset[tuple[str, ...]]) -> dict[str, set[tuple[str, ...]]]:
    """test function -> command paths whose argv is a literal in its body or the module constants it names."""
    tree = ast.parse(file.read_text(encoding="utf-8", errors="replace"))
    constants = {t.id: node.value for node in tree.body if isinstance(node, ast.Assign | ast.AnnAssign)
                 for t in (node.targets if isinstance(node, ast.Assign) else [node.target])
                 if isinstance(t, ast.Name) and node.value is not None}
    out: dict[str, set[tuple[str, ...]]] = {}
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef) and fn.name.startswith("test"):
            sources = [fn, *[constants[n.id] for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id in constants]]
            out[fn.name] = {p for src in sources for words in _literals(src) for p in _paths_in(words, paths)}
    return out


def cli_proofs(repo: Path, rows: list[Row]) -> Proofs:
    """A comparison test proves the command paths its docstring summary names (the whole file), and those
    whose argv appears as literals in a test function's body or the module constants it names (that test).
    A path on a comparison test's `PENDING_CLI` list is failing, whatever else passes."""
    paths = frozenset(tuple(r.id.split()[1:]) for r in rows if r.id != "hermes")
    by_id: dict[str, list[str]] = {}
    for file in comparison_files(repo):
        rel = file.relative_to(repo).as_posix()
        for path in _named_paths(repo, file, paths):
            by_id.setdefault(" ".join(("hermes", *path)), []).append(rel)
        for name, hits in _run_paths(file, paths).items():
            for path in hits:
                by_id.setdefault(" ".join(("hermes", *path)), []).append(f"{rel}::{name}")
    pending = _pending(repo)
    return Proofs({k: tuple(dict.fromkeys(v)) for k, v in by_id.items()},
                  {r.id: pending[r.id] for r in rows if r.id in pending})


def cli_flag_proofs(repo: Path, rows: list[Row]) -> Proofs:
    """A flag of a command path on a `PENDING_CLI` list is failing with its path (the flags are proven by
    `proofs.toml`, so only the failing side is mechanical here)."""
    pending = _pending(repo)
    failing = {}
    for row in rows:
        words = row.id.split()
        path = " ".join(words[:next((i for i, w in enumerate(words) if w.startswith(("-", "<"))), len(words))])
        if path in pending:
            failing[row.id] = pending[path]
    return Proofs({}, failing)


def _pending(repo: Path) -> dict[str, tuple[str, ...]]:
    """Command path -> the comparison file that lists it in `PENDING_CLI`: paths built and compared with a
    stand-in, but which a real home cannot use yet. The file asserts each still differs from `main`, so the
    list cannot outlive the gap."""
    out: dict[str, list[str]] = {}
    for file in comparison_files(repo):
        for node in ast.parse(file.read_text(encoding="utf-8", errors="replace")).body:
            target = node.target if isinstance(node, ast.AnnAssign) else (
                node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None)
            if isinstance(target, ast.Name) and target.id == "PENDING_CLI" and node.value is not None:
                for c in ast.walk(node.value):
                    if isinstance(c, ast.Constant) and isinstance(c.value, str):
                        out.setdefault(c.value, []).append(file.relative_to(repo).as_posix())
    return {k: tuple(v) for k, v in out.items()}


SURFACES = (
    Surface("cli", "cli", main_rows, rewrite_rows, cli_proofs, owner_of),
    Surface("cli-flags", "cli", main_flag_rows, rewrite_flag_rows, cli_flag_proofs, owner_of),
)
