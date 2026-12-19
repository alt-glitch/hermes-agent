"""The coding posture: a brief in the stable prefix, a workspace snapshot after project context
and the operator's standing instructions.

`agent.coding_context`: auto (default) adopts the posture on an interactive surface whose cwd
is a code workspace (a project marker within 6 levels, or a git repo holding code that is not
rooted at `$HOME`); on/off force it.
"""

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.prompt import texts as texts
from hermes.agent.prompt.facts import Facts

INTERACTIVE_PLATFORMS = frozenset({"cli", "tui", "acp", "desktop", ""})
_MARKERS = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json", "tsconfig.json", "deno.json",
            "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json",
            "mix.exs", "pubspec.yaml", "CMakeLists.txt", "Makefile", "Dockerfile", "AGENTS.md", "CLAUDE.md",
            ".cursorrules")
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
_MODES = {**dict.fromkeys(("focus", "strict", "lean"), "focus"),
          **dict.fromkeys(("on", "true", "yes", "1", "always"), "on"),
          **dict.fromkeys(("off", "false", "no", "0", "never"), "off")}
_WORKSPACE_HEADER = "Workspace (snapshot at session start — re-check with `git` before acting on it):"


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
    workspace = _Workspace.find(facts)
    return Posture(brief, workspace.render() if workspace else "", trailing)


def _is_coding(facts: Facts) -> bool:
    mode = _MODES.get(str(facts.agent("coding_context", "auto")).strip().lower(), "auto")
    if mode in ("on", "off"):
        return mode == "on"
    if facts.inputs.platform.strip().lower() not in INTERACTIVE_PLATFORMS:
        return False
    cwd = _resolved(facts.inputs.cwd)
    if cwd is None:
        return False
    if _project_root(cwd, facts) is not None:
        return True
    repo = _repo_root(cwd)
    return repo is not None and repo != _user_home(facts) and _holds_code(repo)


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except OSError:
        return None


def _user_home(facts: Facts) -> Path | None:
    return _resolved(Path(facts.user_home)) if facts.user_home else None


def _temp_root(facts: Facts) -> Path | None:
    """The temp dir `tempfile.gettempdir()` would pick in the given environment."""
    env = facts.inputs.environ
    name = next((env[k] for k in ("TMPDIR", "TEMP", "TMP") if env.get(k)), "/tmp" if os.name != "nt" else "")
    return _resolved(Path(name)) if name else None


def _repo_root(cwd: Path) -> Path | None:
    return next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), None)


def _project_root(cwd: Path, facts: Facts) -> Path | None:
    """The nearest of the cwd and its 6 parents holding a project marker. `$HOME` and the temp
    root never count: a Makefile in home is global config, and a stray manifest in /tmp must not
    flip every session under it."""
    ignored = (_user_home(facts), _temp_root(facts))
    for parent in (cwd, *cwd.parents)[:7]:
        if parent not in ignored and any((parent / marker).exists() for marker in _MARKERS):
            return parent
    return None


def _holds_code(root: Path) -> bool:
    """A source file in *root* or one of its plain subdirectories. A tree that shows none in its
    first `_SCAN_MAX` entries is not taken for a code workspace."""
    for seen, entry in enumerate(_shallow_entries(root), 1):
        if seen > _SCAN_MAX:
            return False
        if _is_source(entry):
            return True
    return False


def _shallow_entries(root: Path) -> Iterator[os.DirEntry[str]]:
    """The root's entries, then those of each subdirectory worth a look, the last found first."""
    subdirs: list[str] = []
    for entry in _listing(root):
        yield entry
        if _worth_entering(entry):
            subdirs.append(entry.path)
    for subdir in reversed(subdirs):
        yield from _listing(Path(subdir))


def _listing(directory: Path) -> Iterator[os.DirEntry[str]]:
    try:
        entries = os.scandir(directory)
    except OSError:
        return
    with entries:
        yield from entries


def _is_source(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_file() and os.path.splitext(entry.name)[1].lower() in _CODE_EXTENSIONS
    except OSError:
        return False


def _worth_entering(entry: os.DirEntry[str]) -> bool:
    try:
        return (not entry.is_file() and entry.is_dir() and entry.name not in _SCAN_SKIP
                and not entry.name.startswith("."))
    except OSError:
        return False


def _small_text(path: Path) -> str:
    """The text of a file up to 256 KiB, else "": a fact source, never worth a big read."""
    try:
        if not path.is_file() or path.stat().st_size > 256 * 1024:
            return ""
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


@dataclass(frozen=True, slots=True)
class _Workspace:
    """The project the session starts in, as the snapshot block describes it."""

    root: Path
    in_repo: bool
    manifests: tuple[str, ...]
    managers: tuple[str, ...]
    verify: tuple[str, ...]
    context_files: tuple[str, ...]

    @classmethod
    def find(cls, facts: Facts) -> _Workspace | None:
        cwd = _resolved(facts.inputs.cwd)
        repo = _repo_root(cwd) if cwd is not None else None
        root = repo or (_project_root(cwd, facts) if cwd is not None else None)
        if root is None:
            return None
        return cls(root=root, in_repo=repo is not None,
                   manifests=tuple(m for m in _MARKERS if m not in _CONTEXT_FILES and (root / m).is_file()),
                   managers=tuple(dict.fromkeys(pm for lock, pm in (*_PY_LOCKS, *_JS_LOCKS)
                                                if (root / lock).is_file())),
                   verify=verify_commands(root),
                   context_files=tuple(c for c in _CONTEXT_FILES if (root / c).is_file()))

    def render(self) -> str:
        """Git state needs a git runner hardened against repo config that names programs `git
        status` would run; this build has none, so a repo's status reads as unavailable."""
        lines = [_WORKSPACE_HEADER, f"- Root: {self.root}"]
        if self.in_repo:
            lines.append("- Status: unavailable")
        if self.manifests:
            managers = f" ({'/'.join(self.managers)})" if self.managers else ""
            lines.append(f"- Project: {', '.join(self.manifests[:6])}{managers}")
        if self.verify:
            lines.append(f"- Verify: {'; '.join(self.verify)}")
        if self.context_files:
            lines.append(f"- Context files: {', '.join(self.context_files)}")
        return "\n".join(lines)


def verify_commands(root: Path) -> tuple[str, ...]:
    """The first 8 commands that check a change in the project at *root* (also what `hermes verify` adds to a
    detected recipe's tests)."""
    return tuple(dict.fromkeys(_verify_commands(root)))[:8]


def _verify_commands(root: Path) -> Iterator[str]:
    """The commands that check a change, from the project's own scripts and config."""
    if (root / "scripts" / "run_tests.sh").is_file():
        yield "scripts/run_tests.sh"
    if (root / "package.json").is_file():
        try:
            scripts = json.loads(_small_text(root / "package.json") or "{}").get("scripts") or {}
        except (json.JSONDecodeError, AttributeError):
            scripts = {}
        runner = next((pm for lock, pm in _JS_LOCKS if (root / lock).is_file()), "npm")
        yield from (f"{runner} run {name}" for name in _VERIFY if name in scripts)
    if (root / "pytest.ini").is_file() or "[tool.pytest" in _small_text(root / "pyproject.toml"):
        yield "pytest"
    if makefile := _small_text(root / "Makefile"):
        yield from (f"make {name}" for name in _VERIFY if re.search(rf"^{re.escape(name)}\s*:", makefile, re.MULTILINE))
