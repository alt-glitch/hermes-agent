"""The syntax verdict write_file and patch attach: in-process parsers for Python, JSON, YAML and
TOML, and `node --check` for JavaScript. tsc and rustfmt resolve their toolchain from the
workspace, which no `lsp.trusted_workspaces` entry vouches for here, and go vet is not run: those
answer the old skipped verdicts.

JSON, YAML and TOML are fail-closed: a candidate that does not parse is never written."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import tomllib
from collections.abc import Callable
from typing import Any

from hermes_core import platform

from hermes_agent.tools.types import ToolContext

_SKIP = "__SKIP__"
_UNTRUSTED = {".ts": "npx", ".rs": "rustfmt"}


def _json(content: str) -> tuple[bool, str]:
    try:
        json.loads(content)
        return True, ""
    except json.JSONDecodeError as e:
        return False, f"JSONDecodeError: {e.msg} (line {e.lineno}, column {e.colno})"
    except Exception as e:  # the parser's own failure is the verdict, whatever it is
        return False, f"{type(e).__name__}: {e}"


def _yaml(content: str) -> tuple[bool, str]:
    """Syntax only (`parse`, not `load`): multi-document streams and application tags are valid."""
    try:
        from ruamel.yaml import YAML
        from ruamel.yaml.error import YAMLError
    except ImportError:
        return True, _SKIP
    try:
        for _event in YAML(typ="safe").parse(content):
            pass
        return True, ""
    except YAMLError as e:
        return False, f"YAMLError: {e}"
    except Exception as e:  # the parser's own failure is the verdict, whatever it is
        return False, f"{type(e).__name__}: {e}"


def _toml(content: str) -> tuple[bool, str]:
    try:
        tomllib.loads(content)
        return True, ""
    except Exception as e:  # TOMLDecodeError and the parser's own failures alike
        return False, f"{type(e).__name__}: {e}"


def _python(content: str) -> tuple[bool, str]:
    """Parses the bytes, as py_compile does, so a legacy coding cookie is honoured."""
    try:
        ast.parse(content.encode("utf-8", "surrogateescape"))
        return True, ""
    except SyntaxError as e:
        return False, f"{type(e).__name__}: {e.msg}" + (f" (line {e.lineno}, column {e.offset})" if e.lineno else "")
    except Exception as e:  # ValueError for NUL bytes and the like
        return False, f"{type(e).__name__}: {e}"


INPROC: dict[str, Callable[[str], tuple[bool, str]]] = {
    ".py": _python, ".json": _json, ".yaml": _yaml, ".yml": _yaml, ".toml": _toml}
FAIL_CLOSED = frozenset({".json", ".yaml", ".yml", ".toml"})


def refusal(path: str, content: str) -> str | None:
    """Why a structured-format candidate must not be written, else None."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in FAIL_CLOSED:
        return None
    ok, err = INPROC[ext](content)
    if ok or err == _SKIP:
        return None
    return (f"Refusing to write '{path}': candidate content fails {ext} syntax validation ({err}). "
            "The file was NOT created or modified. Fix the content and retry.")


def _node_check(path: str, ctx: ToolContext) -> dict[str, Any]:
    node = platform.which("node", platform.Search.for_child(ctx.environ, parent=ctx.environ), cwd=ctx.cwd)
    if node is None:
        return {"status": "skipped", "message": "node not available (Hermes-managed Node not installed)"}
    try:
        proc = subprocess.run([node, "--check", path], cwd=ctx.cwd, env=dict(ctx.environ), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30, check=False)
        code, out = proc.returncode, proc.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        code, out = 124, "node timed out after 30s"
    return {"status": "ok" if code == 0 else "error", "output": out.strip()}


def _external(ext: str, path: str, ctx: ToolContext) -> dict[str, Any]:
    if ext == ".js":
        return _node_check(path, ctx)
    if ext == ".ts" and any(os.path.isfile(os.path.join(d, "tsconfig.json")) for d in _ancestors(path)):
        return {"status": "skipped", "message": (
            "Project tsconfig.json detected — per-file tsc skipped (single-file tsc can't resolve project "
            "aliases/globals; use the LSP tier or `tsc -p tsconfig.json` for real diagnostics).")}
    if ext in _UNTRUSTED:
        return {"status": "skipped", "message": (f"{_UNTRUSTED[ext]} skipped: untrusted workspace (add it to "
                                                 f"lsp.trusted_workspaces to lint {ext} here)")}
    if ext == ".go":
        return {"status": "skipped", "message": "go not available"}
    return {"status": "skipped", "message": f"No linter for {ext} files"}


def _ancestors(path: str) -> list[str]:
    out, d = [], os.path.dirname(os.path.abspath(path))
    while not out or out[-1] != d:
        out.append(d)
        d = os.path.dirname(d)
    return out


def _check(ext: str, content: str, path: str, ctx: ToolContext) -> dict[str, Any]:
    linter = INPROC.get(ext)
    if linter is None:
        return _external(ext, path, ctx)
    ok, err = linter(content)
    if err == _SKIP:
        return {"status": "skipped", "message": f"No linter available for {ext} (missing dependency)"}
    return {"status": "ok" if ok else "error", "output": "" if ok else err}


def verdict(path: str, before: str | None, after: str, ctx: ToolContext) -> dict[str, Any]:
    """The post-write verdict; when the file was already broken, only errors this edit added."""
    ext = os.path.splitext(path)[1].lower()
    post = _check(ext, after, path, ctx)
    if post["status"] != "error" or before is None:
        return post
    pre = _check(ext, before, path, ctx)
    if pre["status"] != "error" or not pre["output"]:
        return post
    known = {ln.strip() for ln in pre["output"].splitlines() if ln.strip()}
    new = [ln for ln in post["output"].splitlines() if ln.strip() and ln.strip() not in known]
    if not new:
        return {"status": "error", "output": post["output"], "message": (
            "Pre-existing lint errors — this edit didn't introduce new ones but the file is still broken.")}
    return {"status": "error",
            "output": "New lint errors introduced by this edit (pre-existing errors filtered out):\n" + "\n".join(new)}
