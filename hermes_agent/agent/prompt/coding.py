"""The coding posture: a brief in the stable prefix, a workspace snapshot after project context
and the operator's standing instructions. Old source: `agent/coding_context.py`.

`agent.coding_context`: auto (default) adopts the posture on an interactive surface whose cwd
is a code workspace (a project marker within 6 levels, or a git repo holding code that is not
rooted at `$HOME`); on/off force it.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from hermes_agent.agent.prompt import texts
from hermes_agent.agent.prompt.facts import Facts

INTERACTIVE_PLATFORMS = frozenset({"cli", "tui", "acp", "desktop", ""})
_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json", "tsconfig.json", "deno.json",
            "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json", "mix.exs",
            "pubspec.yaml", "CMakeLists.txt", "Makefile", "Dockerfile", "AGENTS.md", "CLAUDE.md", ".cursorrules")
_CONTEXT_FILES = ("AGENTS.md", "CLAUDE.md", ".cursorrules")
_CODE_EXTENSIONS = frozenset({
    ".py", ".pyi", ".ipynb", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".java", ".kt", ".kts",
    ".scala", ".rb", ".php", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".m", ".mm", ".dart", ".ex", ".exs",
    ".lua", ".sh", ".bash", ".zsh", ".sql", ".vue", ".svelte", ".r", ".jl", ".hs", ".clj", ".erl", ".pl"})
_SCAN_SKIP = frozenset({".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build", "target", ".next",
                        ".turbo", "vendor"})
_SCAN_MAX = 500  # a code workspace shows itself in the first handful of entries
_PY_LOCKS = (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("Pipfile.lock", "pipenv"))
_JS_LOCKS = (("pnpm-lock.yaml", "pnpm"), ("bun.lockb", "bun"), ("bun.lock", "bun"), ("yarn.lock", "yarn"),
             ("package-lock.json", "npm"))
_VERIFY = ("test", "tests", "lint", "typecheck", "check", "build", "fmt", "format")
_MODES = {**dict.fromkeys(("focus", "strict", "lean"), "focus"), **dict.fromkeys(("on", "true", "yes", "1", "always"), "on"),
          **dict.fromkeys(("off", "false", "no", "0", "never"), "off")}
WORKSPACE_HEADER = "Workspace (snapshot at session start — re-check with `git` before acting on it):"


@dataclass(frozen=True, slots=True)
class Posture:
    brief: str = ""
    workspace: str = ""
    trailing: str = ""


def posture(facts: Facts) -> Posture:
    """Nothing without tools: the brief names tools the session would not have."""
    if not facts.names or not _is_coding(facts):
        return Posture()
    brief = texts.CODING_BRIEF
    if "todo_list" not in facts.names:
        brief = brief.replace(texts.TODO_SENTENCE, texts.NO_TODO_SENTENCE)
    model = facts.inputs.model.lower()
    family = next((line for needles, line in texts.EDIT_FORMAT_GUIDANCE.values()
                   if model and any(n in model for n in needles)), None)
    if family is not None:
        brief = f"{brief}\n{family}"
    raw = facts.agent("coding_instructions", "")
    items = raw if isinstance(raw, (list, tuple)) else [raw or ""]
    instructions = "\n".join(str(item).strip() for item in items if str(item).strip())
    trailing = f"Operator instructions (from config):\n{instructions}" if instructions else ""
    return Posture(brief, workspace_block(facts), trailing)


def _is_coding(facts: Facts) -> bool:
    mode = _MODES.get(str(facts.agent("coding_context", "auto")).strip().lower(), "auto")
    if mode in ("on", "off"):
        return mode == "on"
    if facts.inputs.platform.strip().lower() not in INTERACTIVE_PLATFORMS:
        return False
    cwd = _resolved(facts.inputs.cwd)
    if cwd is None:
        return False
    if _marker_root(cwd, facts) is not None:
        return True
    git_root = _git_root(cwd)
    return git_root is not None and git_root != _home(facts) and _has_code(git_root)


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except OSError:
        return None


def _home(facts: Facts) -> Path | None:
    return _resolved(Path(facts.user_home)) if facts.user_home else None


def _temp_root(facts: Facts) -> Path | None:
    """`tempfile.gettempdir()`'s choice, read from the given environment."""
    env = facts.inputs.environ
    name = next((env[k] for k in ("TMPDIR", "TEMP", "TMP") if env.get(k)), "/tmp" if os.name != "nt" else "")
    return _resolved(Path(name)) if name else None


def _git_root(cwd: Path) -> Path | None:
    return next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), None)


def _marker_root(cwd: Path, facts: Facts) -> Path | None:
    """`$HOME` and the temp root are skipped: a Makefile in home is global config, and a stray
    manifest in /tmp must not flip every session under it."""
    skip = (_home(facts), _temp_root(facts))
    for parent in (cwd, *cwd.parents)[:7]:
        if parent not in skip and any((parent / marker).exists() for marker in _MARKERS):
            return parent
    return None


def _has_code(root: Path) -> bool:
    seen, stack = 0, [(root, True)]
    while stack:
        directory, is_root = stack.pop()
        try:
            entries = os.scandir(directory)
        except OSError:
            continue
        with entries:
            for entry in entries:
                seen += 1
                if seen > _SCAN_MAX:
                    return False
                try:
                    if entry.is_file():
                        if os.path.splitext(entry.name)[1].lower() in _CODE_EXTENSIONS:
                            return True
                    elif is_root and entry.is_dir() and entry.name not in _SCAN_SKIP and not entry.name.startswith("."):
                        stack.append((Path(entry.path), False))
                except OSError:
                    continue
    return False


def _read_small(path: Path) -> str:
    try:
        if not path.is_file() or path.stat().st_size > 256 * 1024:
            return ""
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _verify_commands(root: Path) -> list[str]:
    verify = ["scripts/run_tests.sh"] if (root / "scripts" / "run_tests.sh").is_file() else []
    if (root / "package.json").is_file():
        try:
            scripts = json.loads(_read_small(root / "package.json") or "{}").get("scripts") or {}
        except (json.JSONDecodeError, AttributeError):
            scripts = {}
        manager = next((pm for lock, pm in _JS_LOCKS if (root / lock).is_file()), "npm")
        verify += [f"{manager} run {name}" for name in _VERIFY if name in scripts]
    if (root / "pytest.ini").is_file() or "[tool.pytest" in _read_small(root / "pyproject.toml"):
        verify.append("pytest")
    makefile = _read_small(root / "Makefile")
    verify += [f"make {name}" for name in _VERIFY
               if makefile and re.search(rf"^{re.escape(name)}\s*:", makefile, re.MULTILINE)]
    return list(dict.fromkeys(verify))[:8]


def workspace_block(facts: Facts) -> str:
    """Root and project facts. Git state needs the hardened git runner (repo config can name
    programs `git status` would run), which is not ported: the block takes the old code's shape
    for a repo whose git it refuses to run (`- Status: unavailable`)."""
    cwd = _resolved(facts.inputs.cwd)
    if cwd is None:
        return ""
    git_root = _git_root(cwd)
    root = git_root or _marker_root(cwd, facts)
    if root is None:
        return ""
    lines = [WORKSPACE_HEADER, f"- Root: {root}"]
    if git_root is not None:
        lines.append("- Status: unavailable")
    manifests = [m for m in _MARKERS if m not in _CONTEXT_FILES and (root / m).is_file()]
    managers = list(dict.fromkeys(pm for lock, pm in (*_PY_LOCKS, *_JS_LOCKS) if (root / lock).is_file()))
    if manifests:
        lines.append(f"- Project: {', '.join(manifests[:6])}" + (f" ({'/'.join(managers)})" if managers else ""))
    if verify := _verify_commands(root):
        lines.append(f"- Verify: {'; '.join(verify)}")
    if context := [c for c in _CONTEXT_FILES if (root / c).is_file()]:
        lines.append(f"- Context files: {', '.join(context)}")
    return "\n".join(lines)
