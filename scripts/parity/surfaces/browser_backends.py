"""Where the browser tools' browser runs (`browser-backends`).

`main` (parsed, not imported):
- the `hermes tools` Browser Automation rows (`TOOL_CATEGORIES["browser"]["providers"]` in
  `hermes_cli/tools_config.py`): `nous` for the managed row, else the engine when it is not `auto`
  (`lightpanda`), else the `browser_provider` (`local`);
- the cloud providers plugins declare (`provides_browser_providers` of `plugins/browser/*/plugin.yaml`):
  `browserbase`, `browser-use`, `firecrawl`;
- the session rungs other than the cloud one (`browser/session_<rung>.py`; `session_cloud` is the providers
  above, `session_lifecycle` is teardown): `cdp`, `real-profile`, `sandbox`;
- a `LeftCoreFeature` whose `replaces_toolsets` holds `browser` (`camofox`, now an installable plugin).
The rewrite: the session kinds of `hermes.tools.browser.session.Kind` but `cloud` (`cdp`, `local`, `lightpanda`),
the cloud providers of `_settings.PROVIDERS`, `nous` when `_settings` routes a managed Browser Use, and
`real-profile` when `Settings` carries the consent field.
Proofs: `tests/differential/test_tools_browser*_vs_main.py`, a test parametrized over row ids (`vendor`)
or named for a backend (`..._on_a_local_backend`).
"""

import ast
import dataclasses
import re
from collections.abc import Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, where

SURFACE = "browser-backends"
_NOT_RUNGS = ("cloud", "lifecycle")


def _str(node: ast.AST | None) -> str:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _picker(main: Path) -> list[Row]:
    path = main / "hermes_cli/tools_config.py"
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Dict):
            continue
        entry = dict(zip((_str(k) for k in node.keys), node.values, strict=True)).get("browser")
        if not isinstance(entry, ast.Dict):
            continue
        providers = dict(zip((_str(k) for k in entry.keys), entry.values, strict=True)).get("providers")
        rows: list[Row] = []
        for call in providers.elts if isinstance(providers, ast.List) else ():
            assert isinstance(call, ast.Call)
            kws = {k.arg: _str(k.value) for k in call.keywords if k.arg}
            engine = kws.get("browser_engine", "")
            id_ = "nous" if "managed_nous_feature" in kws else (
                engine if engine not in ("", "auto") else kws.get("browser_provider", ""))
            label = " ".join(filter(None, (_str(a) for a in call.args)))
            rows.append(Row(SURFACE, id_, f"hermes tools: {label}", where(main, path, call.lineno)))
        return rows
    raise LookupError("TOOL_CATEGORIES['browser'] not found")


def _plugins(main: Path) -> list[Row]:
    rows: list[Row] = []
    for path in sorted(main.glob("plugins/browser/*/plugin.yaml")):
        lines = path.read_text(encoding="utf-8").splitlines()
        description = next((ln.split(":", 1)[1].strip().strip('"') for ln in lines if ln.startswith("description:")),
                           "")
        start = next((n for n, ln in enumerate(lines) if ln.startswith("provides_browser_providers:")), None)
        for number in range(start + 1, len(lines)) if start is not None else ():
            item = re.match(r"^\s+-\s+(\S+)", lines[number])
            if not item:
                break
            rows.append(Row(SURFACE, item.group(1), re.split(r"\.\s", description)[0], where(main, path, number + 1)))
    return rows


def _rungs(main: Path) -> list[Row]:
    rows: list[Row] = []
    for path in sorted(main.glob("browser/session_*.py")):
        rung = path.stem.removeprefix("session_")
        if rung in _NOT_RUNGS:
            continue
        doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or rung
        rows.append(Row(SURFACE, rung.replace("_", "-"), doc.splitlines()[0], where(main, path, 1)))
    return rows


def _left_core(main: Path) -> list[Row]:
    path = main / "hermes_cli/left_core_migration/rows.py"
    rows: list[Row] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        kws = {k.arg: k.value for k in node.keywords if k.arg}
        replaces = kws.get("replaces_toolsets")
        if isinstance(replaces, ast.Tuple) and "browser" in {_str(e) for e in replaces.elts}:
            label = _str(kws.get("label")) or _str(kws.get("plugin"))
            rows.append(Row(SURFACE, _str(kws.get("plugin")), f"{label} (left core: an installable plugin)",
                            where(main, path, node.lineno)))
    return rows


def main_rows(main: Path) -> list[Row]:
    rows = [*_picker(main), *_plugins(main), *_rungs(main), *_left_core(main)]
    return list({row.id: row for row in rows}.values())


def rewrite_rows(repo: Path) -> list[Row]:
    from hermes.tools.browser import session as _state
    from hermes.tools.browser import settings as _settings

    state, settings = Path(_state.__file__ or ""), Path(_settings.__file__ or "")
    state_lines = state.read_text(encoding="utf-8").splitlines()
    rows: list[Row] = []
    for kind in _state.Kind:
        if kind.value == "cloud":
            continue
        line = next((n + 1 for n, ln in enumerate(state_lines) if f"{kind.name} = " in ln), 1)
        rows.append(Row(SURFACE, kind.value, f"browser session kind {kind.name.lower()}", where(repo, state, line)))
    for provider in _settings.PROVIDERS:
        rows.append(Row(SURFACE, provider, f"cloud browser provider {provider}", where(repo, settings, 1)))
    if hasattr(_settings, "_NOUS"):
        rows.append(Row(SURFACE, _settings._NOUS, "Browser Use through the Nous gateway", where(repo, settings, 1)))
    if "real_profile" in {f.name for f in dataclasses.fields(_settings.Settings)}:
        rows.append(Row(SURFACE, "real-profile", "the user's real browser profile (browser.use_real_profile)",
                        where(repo, settings, 1)))
    return rows


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    ids = {row.id for row in rows}
    by_id: dict[str, set[str]] = {}
    for test in sorted((repo / "tests/differential").glob("test_tools_browser*_vs_main.py")):
        rel = test.relative_to(repo).as_posix()
        for node in ast.walk(ast.parse(test.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef) or not node.name.startswith("test_"):
                continue
            named = re.search(r"_on_an?_(\w+?)_backend$", node.name)
            hits = {named.group(1)} if named else set()
            for deco in node.decorator_list:
                if isinstance(deco, ast.Call) and getattr(deco.func, "attr", "") == "parametrize":
                    hits |= {_str(c) for c in ast.walk(deco) if _str(c)}
            for id_ in hits & ids:
                by_id.setdefault(id_, set()).add(f"{rel}::{node.name}")
    return Proofs({k: tuple(sorted(v)) for k, v in sorted(by_id.items())})


SURFACES = (Surface(SURFACE, "tools", main_rows, rewrite_rows, proofs),)
