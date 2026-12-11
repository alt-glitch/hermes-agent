"""What broke before, and whether it is tested here: fix commits in `main`'s history per ledger surface.

`python3 fixes.py --main PATH [--repo PATH]` reads `main`'s `git log` once (`--name-only`, no merges), keeps the
commits whose subject has a word starting with `fix` (case-insensitive: `fix`, `fixes`, `fix(gateway):`, not
`prefix` or `suffix`), and counts each against every surface whose paths (`SURFACES`, `fnmatch` globs over `main`'s
tree, `!glob` excludes) it touches. Within a surface a commit is clustered by bug class when a class file
(`notes/bugclasses/*.md`) names the commit, else when it touches a file the class "Lives in" (the class sharing
most of the commit's files in that surface wins), else by module (the first matching file's path, without its
suffix, cut to three parts). `tested_by` lists the property tests (`tests/property/test_*.py`) whose docstrings
name the class: a function's docstring gives `path::test_name`, the module's docstring the whole file.

`main`'s log is frozen, so the output `contracts/parity/fixes.tsv` is committed; `bar` and `largest_untested`
read it for the ledger.
"""

import argparse
import ast
import csv
import fnmatch
import re
import subprocess
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "contracts" / "parity" / "fixes.tsv"
BUGCLASSES = Path("/home/dev/workspaces/_refs/notes/bugclasses")
COLUMNS = ("surface", "cluster", "fix_commits", "bugclass", "tested_by")

# Surface -> globs over `main`'s tree (`!` excludes). A commit may count in several surfaces.
SURFACES: dict[str, tuple[str, ...]] = {
    "platforms": ("gateway/platforms/*", "plugins/platforms/*", "gateway/relay/*", "gateway/platform_registry.py",
                  "!gateway/platforms/api_server*"),
    "gateway-api": ("gateway/platforms/api_server*",),
    "acp": ("acp_adapter/*",),
    "installers": ("setup-hermes.sh", "setup-hermes.ps1", "Dockerfile", "docker/*", "docker-compose*", "flake.nix",
                   "flake.lock", "nix/*", "packaging/*", "apps/bootstrap-installer/*",
                   "apps/desktop/electron-builder*", "apps/desktop/packaging/*", "*/termux/*"),
    "pm": ("pm/*",),
    "terminal-backends": ("terminal_backends/*", "tools/environments/*", "tools/terminal_tool_backends.py"),
    "speech": ("speech/*", "tools/tts_*", "agent/tts_*", "agent/transcription_*",
               "gateway/run_inbound_transcription.py", "gateway/run_voice.py", "gateway/streaming_tts_consumer.py",
               "gateway/platforms/base_*tts.py"),
    "browser-backends": ("browser/*", "plugins/browser/*", "tools/browser_*", "agent/browser_*"),
    "cron": ("cron/*", "tools/cronjob_tools.py", "gateway/cron_*", "gateway/session_cron*",
             "gateway/platforms/api_server_cron_jobs.py"),
    "cli": ("hermes_cli/main*.py", "hermes_cli/_parser.py", "hermes_cli/subcommands/*", "hermes_cli/*_cmd.py",
            "hermes_cli/*_cli.py", "hermes_cli/*_commands.py"),
    "cli-flags": ("hermes_cli/main.py", "hermes_cli/_parser.py", "hermes_cli/main_*.py", "hermes_cli/subcommands/*"),
    "slash": ("hermes_cli/commands*.py", "gateway/slash_*", "agent/skill_commands.py", "hermes_cli/cli_commands_*",
              "tui_gateway/*slash*"),
    "tools": ("tools/*", "model_tools.py", "agent/tool_*", "!tools/environments/*", "!tools/browser_*", "!tools/tts_*",
              "!tools/cronjob_tools.py", "!tools/skill*"),
    "toolsets": ("toolsets.py", "toolset_distributions.py", "tools/toolsets.py"),
    "providers": ("providers/*", "plugins/model-providers/*", "agent/provider_*", "agent/*_adapter.py",
                  "hermes_cli/providers.py", "hermes_cli/runtime_provider*", "hermes_cli/model_*",
                  "hermes_cli/models*"),
    "signin": ("hermes_cli/auth*", "hermes_cli/anon_*", "hermes_cli/nous_auth*", "hermes_cli/oauth_*",
               "agent/credential_*"),
    "config": ("hermes_cli/config*", "cli-config.yaml.example", "gateway/config*.py", "hermes_yaml.py"),
    "env": ("hermes_cli/env_loader.py", "hermes_cli/dotenv_parser.py", "hermes_cli/config_defaults_env.py",
            "hermes_cli/config_env_*", "hermes_cli/config_provider_env.py", "gateway/config_env.py",
            "gateway/platform_env.py", "hermes_cli/profile_env.py"),
    "skills": ("skills/*", "tools/skill*", "agent/skill*"),
    "optional-skills": ("optional-skills/*", "tools/skills_sync_optional.py"),
    "plugins": ("plugins/*", "hermes_cli/plugin*", "plugin-catalog/*", "!plugins/platforms/*", "!plugins/browser/*",
                "!plugins/model-providers/*"),
    "plugin-hooks": ("hermes_cli/plugins.py", "hermes_cli/plugins_load_guard.py", "hermes_cli/plugins_dispatch.py",
                     "hermes_cli/hooks.py", "gateway/hooks.py", "agent/*hooks.py"),
    "desktop": ("apps/desktop/*", "apps/shared/*", "hermes_cli/main_desktop*", "hermes_cli/desktop_*"),
    "terminal": ("cli.py", "ui-tui/*", "tui_gateway/*", "hermes_cli/cli_*", "hermes_cli/cli_tui/*"),
}
_TEST = re.compile(r"(^|/)(tests?|__tests__|e2e|tests-js)/|(^|/)test_[^/]*\.py$|_test\.py$"
                   r"|\.(test|spec)\.[cm]?[jt]sx?$")
# A file more fix commits touched than this is a hub: naming it whole (no function) does not identify a class.
# 200 is about 0.5% of `main`'s 42,003 fix commits; the 12 files above it are the REPL, the agent loop, the base
# adapter, the gateway command, cron's store and the like.
HUB = 200
_FIX = re.compile(r"\bfix", re.IGNORECASE)
_HASH = re.compile(r"\b[0-9a-f]{7,40}\b")
_ID = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*$")
_LIVES = re.compile(r"`([\w./-]+\.(?:py|ts|tsx|js|mjs|sh|ps1|json|ya?ml|nix|toml))(?::[^`]*)?`")


@dataclass(frozen=True)
class BugClass:
    """A class: the commits its file names, and its "Lives in" files (a glob each), with the functions named
    for each (empty: the whole file)."""

    id: str
    commits: frozenset[str]
    files: tuple[tuple[str, frozenset[str]], ...]

    def match(self, path: str, contexts: set[str], hubs: frozenset[str]) -> bool:
        """`path` is one of the class's files, and the change is in one of its functions (`contexts`: the
        words of the changed hunks' function headers) when the class names functions. A whole-file entry on a
        hub (`HUB`) names no class: `cli.py` or `gateway/platforms/base.py` carry hundreds of unrelated fixes."""
        return any(fnmatch.fnmatch(path, pattern) and (bool(funcs & contexts) if funcs else path not in hubs)
                   for pattern, funcs in self.files)


def _lives_in(text: str) -> tuple[tuple[str, frozenset[str]], ...]:
    """`path:func` and the bare `func` tokens after it, from a "Lives in" paragraph."""
    files: dict[str, set[str]] = {}
    current = None
    for token in re.findall(r"`([^`]+)`", text):
        token = token.strip()
        path, _, func = token.partition(":")
        if _LIVES.fullmatch(f"`{path}`"):
            current = path
            files.setdefault(current, set())
            token = func
        if current and token and re.fullmatch(r"[A-Za-z_][\w./()]*", token):
            files[current] |= {w for w in re.split(r"[./()]", token) if w and not w.endswith("py")}
    return tuple((path, frozenset(funcs)) for path, funcs in files.items())


def surfaces_of(path: str) -> list[str]:
    """The surfaces a source file belongs to (a test file belongs to none: a fix is counted where the code is)."""
    if _TEST.search(path):
        return []
    found = []
    for surface, globs in SURFACES.items():
        keep = any(fnmatch.fnmatch(path, g) for g in globs if not g.startswith("!"))
        if keep and not any(fnmatch.fnmatch(path, g[1:]) for g in globs if g.startswith("!")):
            found.append(surface)
    return found


def module_of(path: str) -> str:
    """A file's module: its path without the suffix, cut to four parts (five in the TypeScript apps, whose
    `src/app` alone holds thousands of fixes)."""
    return "/".join(path.rsplit(".", 1)[0].split("/")[:5 if path.startswith(("apps/", "ui-tui/")) else 4])


def bug_classes(folder: Path = BUGCLASSES) -> list[BugClass]:
    """Each `## ID[ / ID]: title` section: the commits it names and the files its "Lives in" names."""
    classes = []
    for path in sorted(folder.glob("*.md")):
        for section in re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[1:]:
            head, _, body = section.partition("\n")
            ids = [t.strip() for t in head.split(":")[0].split("(")[0].split("/") if _ID.match(t.strip())]
            if not ids:
                continue
            lives = "\n".join(re.findall(r"^- Lives in:.*(?:\n(?!- ).*)*", body, flags=re.MULTILINE))
            files = _lives_in(lives)
            commits = frozenset(_HASH.findall(body))
            classes.extend(BugClass(i, commits, files) for i in ids)
    return classes


def fix_commits(main: Path) -> list[tuple[str, str, list[str]]]:
    """(hash, subject, files) of every non-merge commit whose subject says fix: one `git log` pass."""
    out = subprocess.run(["git", "-C", str(main), "log", "--no-merges", "-i", "--grep=fix",
                          "--format=%x1e%H%x1f%s", "--name-only"], capture_output=True, text=True, check=True).stdout
    commits = []
    for record in out.split("\x1e")[1:]:
        head, _, names = record.partition("\n")
        sha, _, subject = head.partition("\x1f")
        if _FIX.search(subject):
            commits.append((sha, subject, [n for n in names.splitlines() if n]))
    return commits


def hunk_contexts(main: Path, patterns: list[str]) -> dict[tuple[str, str], set[str]]:
    """(commit, file) -> the words of the function headers of its changed hunks, for fix commits touching
    `patterns`: one `git log -U0` pass, with git's Python function-header rule for `*.py`."""
    with tempfile.NamedTemporaryFile("w", suffix=".gitattributes") as attributes:
        attributes.write("*.py diff=python\n")
        attributes.flush()
        out = subprocess.run(["git", "-C", str(main), "-c", f"core.attributesFile={attributes.name}", "log",
                              "--no-merges", "-i", "--grep=fix", "-U0", "--format=%x1e%H", "--",
                              *(f":(glob){p}" for p in patterns)],
                             capture_output=True, text=True, check=True, errors="replace").stdout
    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    sha = path = ""
    for line in out.splitlines():
        if line.startswith("\x1e"):
            sha = line[1:]
        elif line.startswith("diff --git "):
            path = line.split(" b/", 1)[-1]
        elif line.startswith("@@"):
            found[(sha, path)] |= set(re.findall(r"\w+", line.split("@@", 2)[-1]))
    return found


def property_tests(repo: Path, ids: set[str]) -> dict[str, list[str]]:
    """Class id -> property test ids whose docstrings name it."""
    found: dict[str, list[str]] = defaultdict(list)
    patterns = {i: re.compile(rf"(?<![\w-]){re.escape(i)}(?![\w-])") for i in ids}
    for path in sorted((repo / "tests" / "property").glob("test_*.py")):
        rel = path.relative_to(repo).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docs = [(rel, ast.get_docstring(tree) or "")]
        tests = [(getattr(n, "name", ""), n) for n in tree.body]
        tests += [(f"{c.name}::{getattr(n, 'name', '')}", n)
                  for c in tree.body if isinstance(c, ast.ClassDef) for n in c.body]
        docs += [(f"{rel}::{name}", ast.get_docstring(n) or "") for name, n in tests
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")]
        for test_id, doc in docs:
            for class_id, pattern in patterns.items():
                if doc and pattern.search(doc) and test_id not in found[class_id]:
                    found[class_id].append(test_id)
    return found


def build(main: Path, repo: Path = REPO) -> list[tuple[str, str, int, str, str]]:
    classes = bug_classes()
    by_hash = {h: c.id for c in classes for h in c.commits}
    lengths = sorted({len(h) for h in by_hash})
    counts: Counter[tuple[str, str, str]] = Counter()
    contexts = hunk_contexts(main, sorted({p for c in classes for p, funcs in c.files if funcs}))
    commits = fix_commits(main)
    touches = Counter(name for _sha, _subject, files in commits for name in files)
    hubs = frozenset(name for name, n in touches.items() if n > HUB)
    for sha, _subject, files in commits:
        named = next((by_hash[sha[:n]] for n in lengths if sha[:n] in by_hash), None)
        per_surface: dict[str, list[str]] = defaultdict(list)
        for name in files:
            for surface in surfaces_of(name):
                per_surface[surface].append(name)
        for surface, touched in per_surface.items():
            if named:
                counts[(surface, named, named)] += 1
                continue
            shared = [(hits, -i, c.id) for i, c in enumerate(classes)
                      if (hits := sum(c.match(f, contexts.get((sha, f), set()), hubs) for f in touched))]
            if shared:
                class_id = max(shared)[2]
                counts[(surface, class_id, class_id)] += 1
            else:
                counts[(surface, module_of(touched[0]), "")] += 1
    tests = property_tests(repo, {c.id for c in classes})
    rows = [(s, cluster, n, cls, " ".join(tests.get(cls, [])) if cls else "")
            for (s, cluster, cls), n in counts.items()]
    return sorted(rows, key=lambda r: (r[0], -r[2], r[1]))


def write(rows: list[tuple[str, str, int, str, str]], path: Path = OUT) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def bar(path: Path = OUT) -> dict[str, tuple[int, int]]:
    """Surface -> (fix commits in clusters a property test names, all fix commits)."""
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for row in _read(path):
        count = int(row["fix_commits"])
        totals[row["surface"]][1] += count
        if row["tested_by"]:
            totals[row["surface"]][0] += count
    return {surface: (t[0], t[1]) for surface, t in sorted(totals.items())}


def largest_untested(path: Path = OUT, n: int = 10) -> list[tuple[str, str, int, str]]:
    """The `n` clusters with the most fix commits and no property test: (surface, cluster, commits, bugclass)."""
    rows = [(r["surface"], r["cluster"], int(r["fix_commits"]), r["bugclass"]) for r in _read(path)
            if not r["tested_by"]]
    return sorted(rows, key=lambda r: (-r[2], r[0], r[1]))[:n]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--main", type=Path, required=True, help="main's checkout (read-only)")
    parser.add_argument("--repo", type=Path, default=REPO, help="the rewrite's checkout (its property tests)")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    rows = build(args.main, args.repo)
    write(rows, args.out)
    for surface, (tested, total) in bar(args.out).items():
        print(f"{surface}\t{tested}/{total}")


if __name__ == "__main__":
    main()
