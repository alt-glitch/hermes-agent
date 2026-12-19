"""How a project is installed, built, tested and started: read from its manifests, or from the person's own
recipe at `<project>/.hermes/environment.json` (`main`'s `agent/verify/recipes.py` and `environment.py`, a port
of grok-cli's `src/verify/recipes.ts`; same detection order and commands).

The prompt's workspace facts (`hermes.agent.prompt.coding.verify_commands`) stay the cheap, byte-stable
list; this is the deep recipe that lets `hermes verify` boot the app.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

MANIFEST_VERSION = 1
_MANIFEST = Path(".hermes") / "environment.json"

type Phase = Literal["bootstrap", "build", "test"]
PHASES: tuple[Phase, ...] = ("bootstrap", "build", "test")


@dataclass(frozen=True, slots=True)
class Recipe:
    """A runnable recipe (grok's `VerifyRecipe`): `name` the label people read (`appLabel`), `kind` the
    detector (`appKind`); each command is a shell line run in the project root."""

    name: str
    kind: str = "unknown"
    bootstrap: tuple[str, ...] = ()
    build: tuple[str, ...] = ()
    test: tuple[str, ...] = ()
    start: str | None = None
    port: int | None = None
    readiness_path: str = "/"
    evidence: tuple[str, ...] = ()

    def commands(self, phase: Phase) -> tuple[str, ...]:
        return {"bootstrap": self.bootstrap, "build": self.build, "test": self.test}[phase]

    def json(self) -> dict[str, object]:
        return {"name": self.name, "kind": self.kind, "bootstrap": list(self.bootstrap), "build": list(self.build),
                "test": list(self.test), "start": self.start, "port": self.port,
                "readinessPath": self.readiness_path, "evidence": list(self.evidence)}

    def with_tests(self, commands: tuple[str, ...]) -> Recipe:
        """The recipe with *commands* added to its tests, each command once across every phase."""
        seen = {c.strip() for c in (*self.bootstrap, *self.build, *self.test) if c}
        added = []
        for command in (c.strip() for c in commands):
            if command and command not in seen:
                added.append(command)
                seen.add(command)
        return replace(self, test=(*self.test, *added))


def _strings(value: object) -> tuple[str, ...]:
    values = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    return tuple(v.strip() for v in values if isinstance(v, str) and v.strip())


def parse(raw: object) -> Recipe | None:
    """A saved recipe (grok's `normalizeVerifyRecipe`): this module's names or grok's camelCase ones; a
    recipe with no name is none, any other field that is not usable takes its default."""
    if not isinstance(raw, Mapping):
        return None
    name = raw.get("name") or raw.get("appLabel")
    if not isinstance(name, str) or not name.strip():
        return None
    kind = raw.get("kind") or raw.get("appKind")
    start = raw.get("start") or raw.get("startCommand")
    port = raw.get("port") or raw.get("startPort")
    if isinstance(port, str) and port.strip().isdigit():
        port = int(port.strip())
    readiness = raw.get("readinessPath") or raw.get("readiness_path") or "/"
    return Recipe(
        name=name.strip(), kind=kind.strip() if isinstance(kind, str) and kind.strip() else "unknown",
        start=start.strip() if isinstance(start, str) and start.strip() else None,
        port=port if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536 else None,
        readiness_path=readiness if isinstance(readiness, str) and readiness.startswith("/") else "/",
        bootstrap=_strings(raw.get("bootstrap") or raw.get("installCommands")),
        build=_strings(raw.get("build") or raw.get("buildCommands")),
        test=_strings(raw.get("test") or raw.get("testCommands")),
        evidence=_strings(raw.get("evidence")))


def manifest_path(root: Path) -> Path:
    return root / _MANIFEST


def load_manifest(root: Path) -> Recipe | None:
    """The saved recipe; a missing, unreadable or malformed manifest is none (detection runs instead). The
    file is `{version, recipe, updatedAt}` or a bare recipe."""
    try:
        data = json.loads(manifest_path(root).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return parse(data.get("recipe", data)) if isinstance(data, dict) else None


def save_manifest(root: Path, recipe: Recipe) -> Path:
    path = manifest_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": MANIFEST_VERSION, "recipe": recipe.json(), "updatedAt": datetime.now(UTC).isoformat()}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _read(root: Path, name: str) -> str | None:
    try:
        return (root / name).read_text(encoding="utf-8-sig")
    except OSError:
        return None


def _package_json(root: Path) -> dict[str, object] | None:
    try:
        parsed = json.loads(_read(root, "package.json") or "")
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


# The first lockfile present names the package manager (grok's detectPackageManager).
_LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("bun.lock", "bun"), ("bun.lockb", "bun"), ("yarn.lock", "yarn"),
              ("package-lock.json", "npm"), ("uv.lock", "uv"), ("poetry.lock", "poetry"), ("Pipfile.lock", "pipenv"))


def package_manager(root: Path) -> str | None:
    return next((manager for lockfile, manager in _LOCKFILES if (root / lockfile).exists()), None)


def _first(root: Path, names: tuple[str, ...]) -> str | None:
    return next((n for n in names if (root / n).exists()), None)


def _port_in(command: str | None) -> int | None:
    """The port a start command names (`--port N`, `-p N`, `PORT=N`)."""
    if not command:
        return None
    match = re.search(r"(?:--port|-p)\s+(\d{2,5})", command) or re.search(r"\bPORT=(\d{2,5})\b", command)
    return int(match.group(1)) if match else None


def _unique(values: list[str | None]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v.strip() for v in values if v and v.strip()))


_SCRIPT_RUNNERS = {"pnpm": "pnpm {}", "bun": "bun run {}", "yarn": "yarn {}"}
_NODE_INSTALL = {"pnpm": "pnpm install", "bun": "bun install", "yarn": "yarn install"}
# The first dependency present names the framework: (packages, kind, label, default port).
_NODE_FRAMEWORKS = (
    (("next",), "nextjs", "Next.js", 3000), (("@sveltejs/kit",), "sveltekit", "SvelteKit", 5173),
    (("astro",), "astro", "Astro", 4321), (("@remix-run/dev", "@remix-run/react"), "remix", "Remix", 3000),
    (("react-scripts",), "cra", "Create React App", 3000), (("vite",), "vite", "Vite", 5173),
)


def _node(root: Path, pkg: Mapping[str, object]) -> Recipe:
    raw = pkg.get("scripts")
    scripts: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    deps: dict[str, object] = {}
    for section in (pkg.get("dependencies"), pkg.get("devDependencies")):
        if isinstance(section, dict):
            deps.update(section)
    manager = package_manager(root)
    kind, label, default_port = next(((k, lbl, p) for names, k, lbl, p in _NODE_FRAMEWORKS
                                      if any(n in deps for n in names)), ("node", "Node.js app", None))

    def runners(*names: str) -> tuple[str, ...]:
        return _unique([_SCRIPT_RUNNERS.get(manager or "", "npm run {}").format(s) for s in names if scripts.get(s)])

    start = next((s for s in ("dev", "start") if scripts.get(s)), None)
    start_script = scripts.get(start) if start else None
    return Recipe(
        name=label, kind=kind, start=runners(start)[0] if start else None,
        port=(_port_in(start_script if isinstance(start_script, str) else None) or default_port) if start else None,
        bootstrap=(_NODE_INSTALL.get(manager or "", "npm install"),),
        build=runners("build", "typecheck"), test=runners("test", "check", "lint"),
        evidence=_unique(["Detected package.json", f"Package manager: {manager}" if manager else None,
                          f"Scripts: {', '.join(scripts) or '(none)'}"]))


_PYTHON_INSTALL = {"uv": "uv sync", "poetry": "poetry install", "pipenv": "pipenv install"}


def _python(root: Path) -> Recipe | None:
    pyproject, requirements = _read(root, "pyproject.toml"), _read(root, "requirements.txt")
    manage_py = (root / "manage.py").exists()
    if not (pyproject or requirements or manage_py or (root / "setup.py").exists()):
        return None
    lower = f"{pyproject or ''}\n{requirements or ''}".lower()
    install = _PYTHON_INSTALL.get(package_manager(root) or "") or (
        "pip install -e ." if pyproject and not requirements else "pip install -r requirements.txt")
    pytest = ("pytest",) if (root / "tests").exists() else ()
    # Django, then FastAPI/uvicorn, then Flask, then any Python project.
    if manage_py or "django" in lower:
        return Recipe(name="Django app", kind="django", bootstrap=(install,), test=("python manage.py test",),
                      start="python manage.py runserver 0.0.0.0:8000", port=8000,
                      evidence=("Detected manage.py" if manage_py else "Detected Django dependency",
                                *(("Detected pyproject.toml",) if pyproject else ())))
    if "fastapi" in lower or "uvicorn" in lower:
        module = (_first(root, ("main.py", "app.py")) or "main.py").removesuffix(".py") + ":app"
        return Recipe(name="FastAPI app", kind="fastapi", bootstrap=(install,), test=pytest,
                      start=f"uvicorn {module} --host 0.0.0.0 --port 8000", port=8000,
                      evidence=("Detected Python project", "Detected FastAPI/Uvicorn dependency"))
    if "flask" in lower:
        app = _first(root, ("app.py", "main.py")) or "app.py"
        return Recipe(name="Flask app", kind="flask", bootstrap=(install,), test=pytest,
                      start=f"flask --app {app} run --host 0.0.0.0 --port 5000", port=5000,
                      evidence=("Detected Python project", "Detected Flask dependency"))
    return Recipe(name="Python project", kind="python", bootstrap=(install,),
                  test=pytest or ("python -m unittest discover",), evidence=("Detected Python project",))


# Toolchains with one manifest: (manifest, label, kind, build, test, start, the entry file start needs).
_SIMPLE = (("go.mod", "Go project", "go", "go build ./...", "go test ./...", "go run .", Path("main.go")),
           ("Cargo.toml", "Rust project", "rust", "cargo build", "cargo test", "cargo run",
            Path("src") / "main.rs"))


def _simple(root: Path) -> Recipe | None:
    for manifest, label, kind, build, test, start, entry in _SIMPLE:
        if (root / manifest).exists():
            return Recipe(name=label, kind=kind, build=(build,), test=(test,),
                          start=start if (root / entry).exists() else None, evidence=(f"Detected {manifest}",))
    return None


def _java(root: Path) -> Recipe | None:
    if (root / "pom.xml").exists():
        return Recipe(name="Maven project", kind="maven", build=("mvn package",), test=("mvn test",),
                      evidence=("Detected pom.xml",))
    if _first(root, ("build.gradle", "build.gradle.kts")):
        gradle = "./gradlew" if (root / "gradlew").exists() else "gradle"
        return Recipe(name="Gradle project", kind="gradle", build=(f"{gradle} build",), test=(f"{gradle} test",),
                      evidence=("Detected Gradle build file",))
    return None


_MAKE_TARGET = re.compile(r"^([A-Za-z0-9_.-]+):(?:\s|$)")
# A phase's candidate Makefile targets, the first present wins.
_MAKE_PHASES = {"bootstrap": ("install", "setup", "bootstrap"), "build": ("build", "compile"),
                "test": ("test", "check"), "start": ("run", "start", "serve", "dev")}


def _make(root: Path) -> Recipe | None:
    makefile = _read(root, "Makefile")
    if makefile is None:
        return None
    targets = [m.group(1) for m in map(_MAKE_TARGET.match, makefile.splitlines()) if m]
    picked = {phase: tuple(f"make {n}" for n in names if n in targets)[:1] for phase, names in _MAKE_PHASES.items()}
    return Recipe(name="Makefile-driven project", kind="make", start=(picked["start"] or (None,))[0],
                  bootstrap=picked["bootstrap"], build=picked["build"], test=picked["test"],
                  evidence=("Detected Makefile", f"Targets: {', '.join(targets) or '(none)'}"))


_COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")


def _compose(root: Path) -> Recipe | None:
    found = _first(root, _COMPOSE_FILES)
    return None if found is None else Recipe(name="docker-compose project", kind="compose",
                                             build=("docker compose build",), start="docker compose up",
                                             evidence=(f"Detected {found}",))


def detect(root: Path) -> Recipe | None:
    """grok's `inferFallbackRecipe` order: package.json, then Python, Go, Rust, Java, Makefile, compose."""
    pkg = _package_json(root)
    if pkg is not None:
        return _node(root, pkg)
    return _python(root) or _simple(root) or _java(root) or _make(root) or _compose(root)


def load_or_detect(root: Path) -> tuple[Recipe | None, Literal["manifest", "detected"]]:
    """The saved recipe ("manifest") when there is one, else the detected one."""
    saved = load_manifest(root)
    return (saved, "manifest") if saved is not None else (detect(root), "detected")
