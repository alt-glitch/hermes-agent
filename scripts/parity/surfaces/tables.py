"""Surfaces read from `main`'s own tables (one probe, `probes/main_tables.py`) and the rewrite's tables.

- `slash`: `/name@surface` for each command and alias on each surface it is offered on. The rewrite offers
  it when its registry row runs on that surface and a handler table answers it: the terminal's
  (`hermes.cli.slash.HANDLERS`), the gateway's (the shared table plus the commands `gateway/_commands.py`
  matches itself), the desktop's (the shared table, through `rpc`).
- `tools`: tool names; the label carries the toolset and the schema's hash on each side.
- `toolsets`: toolset names (`toolsets.TOOLSETS`; the rewrite's `toolsets/table.json`).
- `providers`: provider ids, the rewrite's canonical ids and every alias `hermes.core.endpoint` accepts.
- `signin`: `<provider>:<auth>` for each provider not signed in by a plain key, plus the sign-in flows that
  have no auth type of their own (`flow:*`, from the files that implement them on each side).
- `config`: dotted leaf keys of the defaults. The rewrite has a key when its schema lists it AND its leaf
  name appears as a string literal in code outside the schema (a key nothing reads is not built).
- `plugin-hooks`: hook names and `PluginContext.register_*` methods. The plugin API is designed fresh
  (FRESH rule 2), so a rewrite row counts only through `contracts/parity/renames.toml`.
"""

import ast
import functools
import hashlib
import json
import re
import tomllib
from collections.abc import Callable
from pathlib import Path

from mentions import backticked, comparison_files, mentioned, summary
from rows import Proofs, Row, Surface, run_in_main

_PROBES = Path(__file__).resolve().parents[1] / "probes"
_SCRATCH = Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")
_SRC = "src/hermes"


@functools.cache
def _probe(main: Path) -> dict[str, list[dict[str, str]]]:
    data = run_in_main(main, _PROBES / "main_tables.py", _SCRATCH)
    assert isinstance(data, dict)
    return data


def _main(surface: str) -> Callable[[Path], list[Row]]:
    def rows(main: Path) -> list[Row]:
        return [Row(surface, r["id"], r["label"], r["where"]) for r in _probe(main)[surface]]

    return rows


# Sign-in flows `main` implements outside an auth type: id -> file that holds it in `main`.
MAIN_FLOWS = {
    "flow:openrouter-pkce": "hermes_cli/auth_openrouter.py",
    "flow:codex-browser": "hermes_cli/auth_codex_browser.py",
    "flow:anthropic-pkce": "hermes_cli/auth_oauth_pkce_plugin.py",
    "flow:nous-anonymous": "hermes_cli/anon_sign_in.py",
}
# The same flows in the rewrite: id -> (file, a string the flow's code must contain).
REWRITE_FLOWS = {
    "flow:openrouter-pkce": ("src/hermes/model/credentials/login/openrouter.py", "code_challenge"),
    "flow:codex-browser": ("src/hermes/model/credentials/login/codex.py", "browser"),
    "flow:anthropic-pkce": ("src/hermes/model/credentials/login/anthropic.py", "code_challenge"),
    "flow:nous-anonymous": ("src/hermes/model/credentials/login/nous.py", "anonymous"),
}


def main_signin(main: Path) -> list[Row]:
    rows = [Row("signin", r["id"], r["label"], r["where"]) for r in _probe(main)["signin"]]
    rows += [Row("signin", fid, fid.removeprefix("flow:"), path) for fid, path in MAIN_FLOWS.items()
             if (main / path).is_file()]
    return rows


# --- the rewrite -------------------------------------------------------------------------------------


def rewrite_slash(repo: Path) -> list[Row]:
    """The commands each surface answers: its slash table's handlers (`hermes.slash.table`), and what the
    surface answers before the table (the terminal UI's client-drawn and server-owned commands, a chat's
    own lifecycle commands). A command a table refuses ("not in this build") is not answered."""
    from hermes.gateway.inbound.slash_host import TABLE as CHAT
    from hermes.rpc.handlers.slash import TABLE as APP
    from hermes.slash.registry import Surface as Where
    from hermes.slash.registry import registry

    gateway_own = {name for path in (repo / _SRC / "gateway").rglob("*.py")
                   if 'case "sethome"' in path.read_text(encoding="utf-8") for name in _match_cases(path)}

    def where(table: object, name: str, fallback: str) -> str:
        handler = getattr(table, "handlers", {}).get(name)
        return f"{handler.__module__}:{handler.__qualname__}" if handler is not None else fallback

    answered = {
        "cli": (APP, set(APP.handlers) | APP.elsewhere, "hermes.rpc.handlers.slash:{name}"),
        "gateway": (CHAT, set(CHAT.handlers) | CHAT.elsewhere | gateway_own, "gateway._commands:{name}"),
        "desktop": (APP, set(APP.handlers) | APP.elsewhere, "hermes.rpc.handlers.slash:{name}"),
    }
    rows = []
    for cmd in registry().commands:
        offered = {"cli": cmd.runs_on(Where.CLI), "gateway": cmd.runs_on(Where.GATEWAY),
                   "desktop": (cmd.extra or {}).get("desktop") in (None, "hidden")}
        for surface, (table, names, fallback) in answered.items():
            if cmd.name not in names or not offered[surface]:
                continue
            at = where(table, cmd.name, fallback.format(name=cmd.name))
            rows.append(Row("slash", f"/{cmd.name}@{surface}", cmd.description, at))
            rows += [Row("slash", f"/{a}@{surface}", f"alias of /{cmd.name}", at) for a in cmd.aliases]
    return rows


def _match_cases(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.match_case):
            for sub in ast.walk(node.pattern):
                if isinstance(sub, ast.MatchValue) and isinstance(sub.value, ast.Constant):
                    names.add(str(sub.value.value))
    return names


def _hash(schema: object) -> str:
    return hashlib.sha256(json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]


def rewrite_tools(repo: Path) -> list[Row]:
    from hermes.tools.registry import load

    rows = []
    for name, spec in sorted(load().items()):
        rows.append(Row("tools", name, f"[{spec.toolset}] schema {_hash(spec.schema)}", f"hermes.tools:{name}"))
    return rows


def rewrite_toolsets(repo: Path) -> list[Row]:
    table = json.loads((repo / _SRC / "tools/toolsets/table.json").read_text(encoding="utf-8"))
    return [Row("toolsets", name, str(spec.get("description", "")), "src/hermes/tools/toolsets/table.json")
            for name, spec in table["toolsets"].items()]


def rewrite_providers(repo: Path) -> list[Row]:
    from hermes.core.endpoint import ALIASES

    path = repo / _SRC / "model/providers.toml"
    table = tomllib.loads(path.read_text(encoding="utf-8"))
    rows = [Row("providers", pid, str(spec.get("display", pid)), f"src/hermes/model/providers.toml [{pid}]")
            for pid, spec in table.items()]
    aliases = ALIASES.entries
    rows += [Row("providers", str(alias), f"alias of {target}", "hermes.core.endpoint.ALIASES")
             for alias, target in dict(aliases).items() if str(target) in table and alias not in table]
    return rows


def rewrite_signin(repo: Path) -> list[Row]:
    table = tomllib.loads((repo / _SRC / "model/providers.toml").read_text(encoding="utf-8"))
    rows = [Row("signin", f"{pid}:{spec['auth']}", str(spec.get("display", pid)), f"providers.toml [{pid}]")
            for pid, spec in table.items() if spec.get("auth", "api_key") not in ("api_key", "none")]
    for fid, (path, needle) in REWRITE_FLOWS.items():
        file = repo / path
        if file.is_file() and needle in file.read_text(encoding="utf-8"):
            rows.append(Row("signin", fid, fid.removeprefix("flow:"), path))
    return rows


_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_\-]*")


@functools.cache
def _literal_files(repo: Path) -> dict[str, frozenset[int]]:
    """Each word (identifier or string) of the rewrite's code outside the config package -> the files holding it.
    The config package (schema, typed views, migrations) names every key; a key is read where code uses it."""
    where: dict[str, set[int]] = {}
    config = repo / "src/hermes/core/config"
    paths = [p for p in (repo / "src").rglob("*.py") if config not in p.parents]
    for index, path in enumerate(paths):
        for word in set(_WORD.findall(path.read_text(encoding="utf-8", errors="replace"))):
            where.setdefault(word, set()).add(index)
    return {k: frozenset(v) for k, v in where.items()}


def rewrite_config(repo: Path) -> list[Row]:
    """A key is read when one file of the rewrite's code outside the config package holds its leaf name and its
    parent section's name (`journal_mode` beside `database`); a top-level key needs its own name only."""
    from hermes.core.config.schema import fields

    files = _literal_files(repo)

    def read(path: tuple[str, ...]) -> bool:
        leaf = files.get(path[-1], frozenset())
        return bool(leaf if len(path) == 1 else leaf & files.get(path[-2], frozenset()))

    return [Row("config", ".".join(f.path), f"default {json.dumps(f.default, default=str)[:80]}",
                "src/hermes/core/config/table.py") for f in fields() if read(f.path)]


def no_rows(repo: Path) -> list[Row]:
    return []


# --- proofs ------------------------------------------------------------------------------------------

_PROMPT_SURFACE = "contracts/fixtures/prompt_surface/reachable/all.json"
_PROVIDER_WIRE = "contracts/fixtures/provider_wire_snapshot.json"


def tool_proofs(repo: Path, rows: list[Row]) -> Proofs:
    """A tool whose schema `main` put in the prompt-surface snapshot is compared by the tool-surface tests (what
    the model is given); a comparison test whose summary names the tool compares what it does."""
    reachable = {d["function"]["name"] for d in json.loads((repo / _PROMPT_SURFACE).read_text(encoding="utf-8"))}
    schema = ("tests/integration/test_tools_prompt_surface.py::test_reachable_tools_equal_main",)
    behaviour = mentioned(repo, {r.id for r in rows})
    out = {r.id: (*(schema if r.id in reachable else ()), *behaviour.get(r.id, ())) for r in rows}
    return Proofs({k: v for k, v in out.items() if v})


_WIRE_TEST = "tests/integration/test_model_wire_snapshot.py"


def provider_proofs(repo: Path, rows: list[Row]) -> Proofs:
    """A provider in `main`'s wire snapshot is compared request for request by the wire snapshot test, one
    parametrization per provider; a provider on that test's `PENDING` list is known to differ."""
    names = set(json.loads((repo / _PROVIDER_WIRE).read_text(encoding="utf-8")))
    pending = _frozenset_literal(repo / _WIRE_TEST, "PENDING")
    proofs: dict[str, tuple[str, ...]] = {}
    failing: dict[str, tuple[str, ...]] = {}
    for row in rows:
        if row.id not in names:
            continue
        test = (f"{_WIRE_TEST}::test_wire_matches_main[{row.id}]",)
        (failing if row.id in pending else proofs)[row.id] = test
    return Proofs(proofs, failing)


def _frozenset_literal(path: Path, name: str) -> frozenset[str]:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        target = node.target if isinstance(node, ast.AnnAssign) else (
            node.targets[0] if isinstance(node, ast.Assign) else None)
        if isinstance(target, ast.Name) and target.id == name and node.value is not None:
            return frozenset(c.value for c in ast.walk(node.value)
                             if isinstance(c, ast.Constant) and isinstance(c.value, str))
    return frozenset()


def slash_proofs(repo: Path, rows: list[Row]) -> Proofs:
    """A comparison test of the terminal (`test_cli_*`) or of messaging (`test_gateway_*`, `test_platform_*`)
    proves the commands its summary names in backticks, on that surface."""
    files = {"cli": ("test_cli_",), "gateway": ("test_gateway_", "test_platform_")}
    out: dict[str, list[str]] = {}
    for path in comparison_files(repo):
        for surface, prefixes in files.items():
            if path.name.startswith(prefixes):
                for span in backticked(summary(path)):
                    if span.startswith("/"):
                        out.setdefault(f"{span.split()[0]}@{surface}", []).append(path.relative_to(repo).as_posix())
    ids = {r.id for r in rows}
    return Proofs({k: tuple(v) for k, v in out.items() if k in ids})


def owner_slash(row: Row) -> str:
    return "gateway" if row.id.endswith("@gateway") else "cli"


SURFACES = (
    Surface("slash", "cli", _main("slash"), rewrite_slash, slash_proofs, owner_slash),
    Surface("tools", "tools", _main("tools"), rewrite_tools, tool_proofs),
    Surface("toolsets", "tools", _main("toolsets"), rewrite_toolsets),
    Surface("providers", "model", _main("providers"), rewrite_providers, provider_proofs),
    Surface("signin", "model", main_signin, rewrite_signin),
    Surface("config", "core", _main("config"), rewrite_config),
    Surface("plugin-hooks", "plugins", _main("plugin-hooks"), no_rows),
)
