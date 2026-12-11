"""Surfaces read from files on both sides: environment variables, skills, bundled plugins.

- `env`: every environment variable `main`'s product code reads (`os.getenv("X")`, `os.environ.get("X")`,
  `os.environ["X"]`, `"X" in os.environ`, and the keys of `OPTIONAL_ENV_VARS`), over its Python outside tests.
  The rewrite reads one when its code holds the name as a string literal next to an environment read
  (same patterns, plus `environ.get("X")`/`environ["X"]` on a passed-in mapping, and `env("X")`-style
  helpers); a name the rewrite only mentions in a table counts as read when the table is consulted
  (`HERMES_*` names in `hermes.core.environ`).
- `skills`, `optional-skills`: each `SKILL.md` under `skills/` and `optional-skills/` (content carried over
  unchanged). A bundled skill exists in the rewrite when its file does and the skills tool is registered; an
  optional skill also needs `hermes skills install` built.
- `plugins`: each `plugin.yaml` under `main`'s `plugins/`. The rewrite folds most of them into core features
  (REASONS.md, "`hermes plugins list` on a fresh home"), so a row exists when the feature it provides exists
  in the surface that now holds it (rules in `contracts/parity/renames.toml`), or when a port with the same
  id is under the rewrite's `plugins/`. Dashboard-auth plugins are the web dashboard's (out by decision).
"""

import functools
import re
from pathlib import Path

from rows import Proofs, Row, Surface, main_ids

_PRODUCT_SKIP = ("tests", "tests-js", "website", "docs", "node_modules", "evals", ".git", "__pycache__", "apps", "scripts",
                 "docker", "nix", "contributors", ".github", "packaging")
_READ = re.compile(
    r"""(?:getenv|environ\.get|environ\.pop|environ\.setdefault|env\.get|environ)\s*[\(\[]\s*["']([A-Z][A-Z0-9_]{2,})["']"""
    r"""|["']([A-Z][A-Z0-9_]{2,})["']\s+(?:not\s+)?in\s+(?:os\.)?environ""")


def _product_files(root: Path, *, src_only: bool = False) -> list[Path]:
    base = root / "src" if src_only else root
    return [p for p in base.rglob("*.py")
            if not any(part in _PRODUCT_SKIP or part.startswith("test") for part in p.relative_to(root).parts[:-1])
            and not p.name.startswith("test_")]


def _reads(files: list[Path], root: Path) -> dict[str, str]:
    found: dict[str, str] = {}
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in _READ.finditer(text):
            name = match.group(1) or match.group(2)
            if name not in found:
                found[name] = f"{path.relative_to(root).as_posix()}:{text.count(chr(10), 0, match.start()) + 1}"
    return found


def main_env(main: Path) -> list[Row]:
    found = _reads(_product_files(main), main)
    table = main / "hermes_cli/config_defaults.py"
    text = table.read_text(encoding="utf-8")
    start = text.find("OPTIONAL_ENV_VARS = ")
    for match in re.finditer(r'^\s{4}"([A-Z][A-Z0-9_]{2,})":', text[start:], re.M):
        line = text.count("\n", 0, start + match.start()) + 1
        found.setdefault(match.group(1), f"hermes_cli/config_defaults.py:{line}")
    return [Row("env", name, name, where) for name, where in sorted(found.items())]


def rewrite_env(repo: Path) -> list[Row]:
    """Names the rewrite reads directly, plus each of `main`'s names that the rewrite's code or data holds as a
    whole word (a provider's `keys = [...]`, a platform's settings table): those are read through the table."""
    files = _product_files(repo, src_only=True)
    found = _reads(files, repo)
    wanted = set(main_ids(repo, "env")) - set(found)
    for path in [*files, *(repo / "src").rglob("*.toml"), *(repo / "src").rglob("*.json")]:
        if not wanted:
            break
        text = path.read_text(encoding="utf-8", errors="replace")
        for name in [n for n in wanted if n in text and re.search(rf"\b{n}\b", text)]:
            found[name] = path.relative_to(repo).as_posix()
            wanted.discard(name)
    return [Row("env", name, name, where) for name, where in sorted(found.items())]


def _skills(root: Path, folder: str, surface: str) -> list[Row]:
    rows = []
    for path in sorted((root / folder).rglob("SKILL.md")):
        name = path.parent.relative_to(root / folder).as_posix()
        first = next((line.split(":", 1)[1].strip() for line in path.read_text(encoding="utf-8").splitlines()
                      if line.startswith("description:")), "")
        rows.append(Row(surface, name, first[:160], path.relative_to(root).as_posix()))
    return rows


def main_skills(main: Path) -> list[Row]:
    return _skills(main, "skills", "skills")


def main_optional(main: Path) -> list[Row]:
    return _skills(main, "optional-skills", "optional-skills")


@functools.cache
def _skills_tool_and_install() -> tuple[bool, bool]:
    from hermes.cli.table import skills as table
    from hermes.tools.registry import load

    tools = load()
    install = any(spec.path == ("skills", "install") and spec.handler for spec in table.NODES)
    return "skill_view" in tools, install


def rewrite_skills(repo: Path) -> list[Row]:
    tool, _install = _skills_tool_and_install()
    return _skills(repo, "skills", "skills") if tool else []


def rewrite_optional(repo: Path) -> list[Row]:
    tool, install = _skills_tool_and_install()
    return _skills(repo, "optional-skills", "optional-skills") if tool and install else []


_PROMPT = "contracts/fixtures/prompt_surface/prompts/cli.claude.txt"
_PROMPT_TEST = "tests/integration/test_agent_prompt_surface.py::test_surface_prompt_equals_main"


def skill_proofs(repo: Path, rows: list[Row]) -> Proofs:
    """A bundled skill `main` lists in its system prompt is compared byte for byte by the prompt test."""
    prompt = (repo / _PROMPT).read_text(encoding="utf-8")
    named = {r.id for r in rows if re.search(rf"\b{re.escape(r.id.rsplit('/', 1)[-1])}\b", prompt)}
    return Proofs(dict.fromkeys(named, (_PROMPT_TEST,)))


# --- plugins -----------------------------------------------------------------------------------------

def main_plugins(main: Path) -> list[Row]:
    rows = []
    for manifest in sorted((main / "plugins").rglob("plugin.yaml")):
        pid = manifest.parent.relative_to(main / "plugins").as_posix()
        text = manifest.read_text(encoding="utf-8")
        desc = next((line.split(":", 1)[1].strip().strip("\"'") for line in text.splitlines()
                     if line.startswith("description:")), "")
        rows.append(Row("plugins", pid, desc[:160], manifest.relative_to(main).as_posix()))
    return rows


def rewrite_plugins(repo: Path) -> list[Row]:
    """Ports under the rewrite's `plugins/`. Plugins folded into a core feature are matched by the rules in
    `contracts/parity/renames.toml` (`platforms/*` -> `platforms:*`), applied by the ledger."""
    return [Row("plugins", d.name, "port", f"plugins/{d.name}") for d in sorted((repo / "plugins").iterdir())
            if d.is_dir() and not d.name.startswith((".", "_"))]


def owner_plugins(row: Row) -> str:
    category = row.id.partition("/")[0]
    return {"platforms": "platforms", "model-providers": "model", "browser": "tools", "web": "tools",
            "image_gen": "tools", "video_gen": "tools", "computer_use": "tools", "cron_providers": "cron",
            "delegation": "agent"}.get(category, "plugins")


_PLATFORMS = ("DISCORD", "SLACK", "MATRIX", "SIGNAL", "WHATSAPP", "EMAIL", "SMS", "TEAMS", "MATTERMOST", "IRC",
              "LINE", "BLUEBUBBLES", "GOOGLE_CHAT", "NTFY", "PHOTON", "RAFT", "SIMPLEX", "BUZZ", "A2A", "TWILIO",
              "MSGRAPH", "IMAP", "SMTP")
_TOOL_VENDORS = ("FIRECRAWL", "TAVILY", "EXA", "BRAVE", "PERPLEXITY", "SEARXNG", "PARALLEL", "KEENABLE", "ELEVENLABS",
                 "FAL", "BROWSERBASE", "BROWSER", "DEEPGRAM", "ASSEMBLYAI", "MCP", "TERMINAL", "DOCKER", "MODAL", "SSH",
                 "DAYTONA", "SINGULARITY", "CUA", "LSP", "TTS", "STT", "VOICE", "WHISPER", "IMAGE", "VIDEO")


def owner_env(row: Row) -> str:
    """The lead whose feature reads the variable, by its prefix; `core` when nothing more specific fits."""
    name = row.id.removeprefix("HERMES_")
    first = name.split("_")[0]
    if row.id.startswith("TELEGRAM") or name.startswith(("API_SERVER", "GATEWAY", "WEBHOOK")):
        return "gateway"
    if first in _PLATFORMS or name.startswith(_PLATFORMS):
        return "platforms"
    if name.startswith(("CRON",)):
        return "cron"
    if name.startswith(("KANBAN", "UPDATE", "BACKUP")):
        return "services"
    if first in _TOOL_VENDORS or name.startswith(_TOOL_VENDORS):
        return "tools"
    if row.id.endswith(("_API_KEY", "_BASE_URL", "_API_BASE")) or name.startswith(("MODEL", "PROVIDER", "INFERENCE")):
        return "model"
    return "core"


SURFACES = (
    Surface("env", "core", main_env, rewrite_env, owner_of=owner_env),
    Surface("skills", "tools", main_skills, rewrite_skills, skill_proofs),
    Surface("optional-skills", "tools", main_optional, rewrite_optional),
    Surface("plugins", "plugins", main_plugins, rewrite_plugins, owner_of=owner_plugins),
)
