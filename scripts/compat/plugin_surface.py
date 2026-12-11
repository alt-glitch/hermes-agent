"""How much of `main`'s internals plugins written for `main`'s plugin API reach for: the measurement behind
"could a thin adapter load them?". Counts only.

    .venv/bin/python scripts/compat/plugin_surface.py --main DIR --fixtures DIR --official DIR

Reads (never imports) every plugin installed in any profile under --fixtures and every plugin of the official
catalog checkout (--official). For each: the members of `main`'s plugin context it uses (`ctx.<member>`), and
the names it imports from `main`'s own modules (`from agent.x import y`), tests and evals left out. Then: the
union of that surface, how often each part is used, and how many plugins a bounded adapter would load: an
adapter offering the N most-used internal names loads a plugin only when every name it imports is among them
and every context member it uses is one the new registries can back (`BACKED`).

Homes are private: a plugin is named only when it is in the official catalog.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections import Counter
from pathlib import Path

_CTX = re.compile(r"\b(?:ctx|context|plugin_ctx)\.([a-z_][a-z0-9_]*)\b")
SKIP_PARTS = {"tests", "test", "evals", "node_modules", ".git", "__pycache__"}
# Context members whose job an API 1 contribution kind does (an adapter maps them onto that kind's registry).
BACKED = frozenset({
    "register_tool", "register_hook", "register_cli_command", "register_command", "register_platform",
    "register_system_prompt_section", "register_session_env", "register_auxiliary_task", "llm", "redact_text",
    "register_memory_provider", "register_web_search_provider", "register_image_gen_provider",
    "register_tts_provider", "register_transcription_provider", "emit", "on_unload", "plugin_id",
    "profile_name", "get_config", "register_skill", "register_rpc", "has_capability", "state",
})


def main_modules(main: Path) -> frozenset[str]:
    """The top-level names `main` owns (packages and modules beside its entry point)."""
    names = {p.name for p in main.iterdir() if p.is_dir() and (p / "__init__.py").is_file()}
    names |= {p.stem for p in main.glob("*.py")}
    names |= {"providers", "plugins", "hermes_constants", "hermes_state", "hermes_time", "hermes_logging"}
    return frozenset(n for n in names if not n.startswith((".", "_")) and n not in {"setup", "conftest"})


def plugin_files(folder: Path) -> list[Path]:
    return [p for p in folder.rglob("*.py") if not (SKIP_PARTS & set(p.relative_to(folder).parts))]


def surface(folder: Path, owned: frozenset[str]) -> tuple[set[str], set[str]]:
    """(context members used, internal names imported as `module:name` or `module:*`)."""
    members: set[str] = set()
    internals: set[str] = set()
    for path in plugin_files(folder):
        text = path.read_text(errors="replace")
        members.update(m for m in _CTX.findall(text) if not m.startswith("_"))
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                if node.module.split(".")[0] in owned:
                    internals.update(f"{node.module}:{a.name}" for a in node.names)
            elif isinstance(node, ast.Import):
                internals.update(f"{a.name}:*" for a in node.names if a.name.split(".")[0] in owned)
    return members, internals


def plugin_dirs(fixtures: Path, official: Path) -> dict[str, tuple[Path, int, bool]]:
    """name -> (a folder, profiles it is installed in, in the official catalog)."""
    found: dict[str, tuple[Path, int, bool]] = {}
    official_names = {p.name for p in official.iterdir() if p.is_dir() and not p.name.startswith(".")}
    for meta in official.glob("*/plugin.yaml"):
        match = re.search(r"^name:\s*(\S+)", meta.read_text(), re.M)
        if match:
            official_names.add(match.group(1))
    for folder in sorted(p for p in official.iterdir() if p.is_dir() and not p.name.startswith((".", "assets"))):
        found[folder.name] = (folder, 0, True)
    for home in sorted(p for p in fixtures.iterdir() if p.is_dir()):
        for profile in [home, *sorted((home / "profiles").glob("*"))] if (home / "profiles").is_dir() else [home]:
            if profile.name.startswith(".") or not (profile / "plugins").is_dir():
                continue
            for folder in sorted((profile / "plugins").iterdir()):
                if not folder.is_dir() or not any((folder / m).is_file() for m in ("plugin.yaml", "plugin.json")):
                    continue
                key = _catalog_key(folder, official)
                path, count, is_official = found.get(key, (folder, 0, key in official_names))
                found[key] = (path if is_official else folder, count + 1, is_official)
    return found


def _catalog_key(folder: Path, official: Path) -> str:
    """The official folder name a home's plugin directory holds, else its own name."""
    meta = folder / "plugin.yaml"
    name = re.search(r"^name:\s*(\S+)", meta.read_text(errors="replace"), re.M) if meta.is_file() else None
    for candidate in official.glob("*/plugin.yaml"):
        theirs = re.search(r"^name:\s*(\S+)", candidate.read_text(), re.M)
        if name and theirs and theirs.group(1) == name.group(1):
            return candidate.parent.name
    return folder.name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--main", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--official", type=Path, required=True)
    args = parser.parse_args()
    owned = main_modules(args.main)
    plugins = plugin_dirs(args.fixtures, args.official)
    rows = {}
    member_use: Counter[str] = Counter()
    internal_use: Counter[str] = Counter()
    module_use: Counter[str] = Counter()
    for name, (folder, installs, is_official) in plugins.items():
        members, internals = surface(folder, owned)
        rows[name] = (members, internals, installs, is_official)
        member_use.update(members)
        internal_use.update(internals)
        module_use.update({i.split(":")[0] for i in internals})
    anon = iter(range(1, 1000))
    print(f"plugins measured: {len(rows)} ({sum(r[3] for r in rows.values())} official, "
          f"{sum(1 for r in rows.values() if r[2])} installed in a home, {sum(r[2] for r in rows.values())} installs)")
    print(f"context members used: {len(member_use)} distinct (of main's ~71); internal names imported: "
          f"{len(internal_use)} distinct from {len(module_use)} modules of main")
    print("\n| Plugin | Installs | ctx members | internal names | modules | unbacked ctx |")
    print("|---|---|---|---|---|---|")
    for name, (members, internals, installs, is_official) in sorted(rows.items(), key=lambda kv: -kv[1][2]):
        label = name if is_official else f"other #{next(anon)}"
        print(f"| {label} | {installs} | {len(members)} | {len(internals)} | "
              f"{len({i.split(':')[0] for i in internals})} | {len(members - BACKED)} |")
    print("\nInternal names by how many plugins import them: "
          + ", ".join(f"{k} plugins: {v}" for k, v in sorted(Counter(internal_use.values()).items(), reverse=True)))
    ranked = [name for name, _ in internal_use.most_common()]
    total_installs = sum(r[2] for r in rows.values())
    print("\n| Adapter offers the N most-used internal names | Plugins it loads | Installs it loads |")
    print("|---|---|---|")
    for n in (0, 10, 25, 50, 100, 200, len(ranked)):
        offered = set(ranked[:n])
        loads = [r for r in rows.values() if r[1] <= offered and r[0] <= BACKED]
        print(f"| {n} | {len(loads)} of {len(rows)} | {sum(r[2] for r in loads)} of {total_installs} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
