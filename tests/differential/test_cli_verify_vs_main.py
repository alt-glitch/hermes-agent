"""`hermes verify` run by both executables on generated projects: recipe detection for each kind of project
(`--detect-only`, text and `--json`), a saved manifest (the versioned file, a bare recipe, grok's camelCase
names, a damaged file), `--save`, `--port`, `--phase`, `--skip-start`, a failing and a timed-out phase, an app
that answers its readiness poll and one that never does, a compose project whose `docker` is missing, and
the refusals (no project, not a directory).

Each case runs on a copy of one project per side; stdout, stderr and exit codes must be equal once the
seconds a phase took are masked (they are measured), and so must the saved manifest (its `updatedAt` stamp
masked).
"""

import json
import re
import socket
from pathlib import Path

import psutil
import pytest
from cli_pair import Ran, run
from main_tree import requires_main

pytestmark = requires_main


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = _free_port()

MAKE = {"Makefile": "install:\n\techo installing\nbuild:\n\techo built\ntest:\n\techo testing\n"
                    f"run:\n\tpython3 -m http.server {PORT} --bind 127.0.0.1 2>/dev/null\n"}
FAILING = {"Makefile": "build:\n\techo built\ntest:\n\techo testing; echo broken >&2; exit 3\n"}
FAIL_EARLY = {"Makefile": "install:\n\techo installing\nbuild:\n\texit 2\ntest:\n\techo never\nrun:\n\techo never\n"}
SLOW = {"Makefile": "test:\n\techo slow; sleep 30\n"}
NEVER_UP = {"Makefile": "run:\n\techo starting; echo gave up >&2; exit 0\n"}
PROJECTS: dict[str, dict[str, str]] = {
    "empty": {},
    "make": MAKE,
    "failing": FAILING,
    "fail-early": FAIL_EARLY,
    "slow": SLOW,
    "never-up": NEVER_UP,
    "node-pnpm": {"package.json": json.dumps({"scripts": {"dev": "vite --port 5174", "build": "vite build",
                                                          "test": "vitest", "lint": "eslint ."},
                                              "devDependencies": {"vite": "7"}}),
                  "pnpm-lock.yaml": "", "scripts/run_tests.sh": "#!/bin/sh\n"},
    "node-bare": {"package.json": json.dumps({"name": "x", "scripts": {"start": "node server.js"}})},
    "node-broken": {"package.json": "{not json", "requirements.txt": "flask\n", "app.py": ""},
    "django": {"manage.py": "", "pyproject.toml": "[project]\nname='x'\n", "uv.lock": ""},
    "fastapi": {"requirements.txt": "fastapi\nuvicorn\n", "app.py": "", "tests/test_x.py": ""},
    "python": {"pyproject.toml": "[project]\nname='x'\n[tool.pytest.ini_options]\n", "poetry.lock": ""},
    "go": {"go.mod": "module x\n", "main.go": ""},
    "rust": {"Cargo.toml": "[package]\n"},
    "gradle": {"build.gradle.kts": "", "gradlew": ""},
    "maven": {"pom.xml": ""},
    "compose": {"compose.yaml": "services: {}\n"},
    "saved": {**MAKE, ".hermes/environment.json": json.dumps({"version": 1, "recipe": {
        "name": "Mine", "kind": "custom", "test": ["echo saved test"], "start": "python3 -m http.server 1",
        "port": "8123", "readinessPath": "health"}})},
    # The app is one quiet process, so what it printed when it was stopped is the same on both sides.
    "server": {".hermes/environment.json": json.dumps({"name": "Server", "build": ["echo built"],
                                                        "start": f"exec python3 -m http.server {PORT} "
                                                                 "--bind 127.0.0.1 2>/dev/null"})},
    "saved-grok": {".hermes/environment.json": json.dumps({"appLabel": "Grok app", "appKind": "vite",
                                                            "installCommands": "echo i", "testCommands": ["echo t", ""],
                                                            "startCommand": "  ", "startPort": 99999})},
    "saved-damaged": {**FAILING, ".hermes/environment.json": "{"},
    "saved-nameless": {**FAILING, ".hermes/environment.json": json.dumps({"recipe": {"kind": "x"}})},
}

CASES: dict[str, tuple[str, list[str]]] = {
    # (project, steps: the arguments after `hermes verify`, with {p} for the project folder)
    "nothing": ("empty", ["{p}", "{p} --json", "{p}/missing", "{p} --detect-only"]),
    "detect": ("node-pnpm", ["{p} --detect-only", "{p} --detect-only --json", "{p} --detect-only --port 9000"]),
    "detect-kinds": ("node-bare", ["{p} --detect-only"]),
    "node-broken": ("node-broken", ["{p} --detect-only --json"]),
    "django": ("django", ["{p} --detect-only --json"]),
    "fastapi": ("fastapi", ["{p} --detect-only --json"]),
    "python": ("python", ["{p} --detect-only --json"]),
    "go": ("go", ["{p} --detect-only --json"]),
    "rust": ("rust", ["{p} --detect-only --json"]),
    "gradle": ("gradle", ["{p} --detect-only --json"]),
    "maven": ("maven", ["{p} --detect-only --json"]),
    "saved": ("saved", ["{p} --detect-only", "{p} --phase test", "{p} --phase test --json"]),
    "saved-grok": ("saved-grok", ["{p} --detect-only --json", "{p} --skip-start"]),
    "saved-damaged": ("saved-damaged", ["{p} --detect-only --json", "{p} --phase build"]),
    "saved-nameless": ("saved-nameless", ["{p} --detect-only --json"]),
    "save": ("make", ["{p} --save --detect-only", "{p} --detect-only --json", "{p} --save --json --detect-only"]),
    "phases": ("make", ["{p} --skip-start", "{p} --phase build --phase test", "{p} --phase bootstrap --json",
                        "{p} --phase start --skip-start"]),
    "app-up": ("server", [f"{{p}} --port {PORT} --ready-timeout 30", f"{{p}} --port {PORT} --json --phase start"]),
    "failing": ("failing", ["{p}", "{p} --json", "{p} --phase build"]),
    "fail-early": ("fail-early", ["{p}", "{p} --json"]),
    "never-up": ("never-up", ["{p} --ready-timeout 2 --port 1"]),
    "compose-no-docker": ("compose", ["{p} --skip-start", "{p} --detect-only"]),
}

_SECONDS = re.compile(r"(?<=  )\s*\d+\.\ds(?=  )")


def _masked(out: str) -> str:
    """Measured seconds read `<s>`, in the table and in the JSON."""
    out = _SECONDS.sub("<s>", out)
    return re.sub(r'"duration": [\d.]+', '"duration": "<s>"', out)


def _manifest(project: Path) -> object:
    path = project / ".hermes" / "environment.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except ValueError:
        return path.read_text()
    if isinstance(data, dict) and "updatedAt" in data:
        data["updatedAt"] = "<stamp>"
    return data


def _side(tmp_path: Path, side: str, project: str, steps: list[str],
          environ: dict[str, str] | None = None) -> tuple[list[Ran], object]:
    root = tmp_path / side
    folder = root / "project"
    folder.mkdir(parents=True)
    _write(folder, PROJECTS[project])
    ran = []
    for step in steps:
        argv = ["verify", *step.format(p=folder).split()]
        done = run(side, argv, root, environ, timeout=180)
        ran.append(Ran(_masked(done.out), _masked(done.err), done.code))
    return ran, _manifest(folder)


@pytest.mark.parametrize("case", list(CASES))
def test_verify_matches_main(tmp_path: Path, case: str) -> None:
    project, steps = CASES[case]
    main_ran, main_manifest = _side(tmp_path, "main", project, steps)
    new_ran, new_manifest = _side(tmp_path, "new", project, steps)
    for step, old, new in zip(steps, main_ran, new_ran, strict=True):
        assert new == old, f"hermes verify {step}"
    assert new_manifest == main_manifest


def _listening(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def test_the_app_is_stopped_after_the_pass(tmp_path: Path) -> None:
    """The app a pass started (and the server its `make run` started under it) is gone when `hermes verify`
    returns: nothing listens on its port any more."""
    (ran,), _ = _side(tmp_path, "new", "make", [f"{{p}} --port {PORT} --phase start"])   # make, then the server
    assert ran.code == 0 and f"Readiness: http://127.0.0.1:{PORT}/ -> ready (HTTP 200)" in ran.out
    assert not _listening(PORT)


def test_a_compose_project_with_running_containers_is_refused(tmp_path: Path) -> None:
    """A `docker` that reports a running container: both refuse before building (main #103567), and a `docker`
    whose probe fails refuses too (6ccf485f37); only a missing `docker` goes ahead (the case above)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    for script, words in (("echo web-1", "already has running container(s): web-1"),
                          ("echo daemon down >&2; exit 4", "docker compose ps failed (exit 4): daemon down")):
        docker.write_text(f"#!/bin/sh\n{script}\n")
        docker.chmod(0o755)
        environ = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
        (old,), _ = _side(tmp_path / f"m-{len(words)}", "main", "compose", ["{p}"], environ)
        (new,), _ = _side(tmp_path / f"n-{len(words)}", "new", "compose", ["{p}"], environ)
        assert new == old
        assert new.code == 1 and words in new.out and "Refusing to run: " in new.out


def _left_in(folder: Path) -> list[psutil.Process]:
    """The processes still running in *folder*."""
    found = []
    for proc in psutil.process_iter():
        try:
            if Path(proc.cwd()).is_relative_to(folder):
                found.append(proc)
        except (psutil.Error, OSError):
            continue
    return found


def test_a_timed_out_phase_stops_its_whole_tree(tmp_path: Path) -> None:
    """A phase past `--timeout`: both print the same TIMEOUT report and exit 1. This tree stops everything the
    phase started; `main` stops only its shell, so `make` and its `sleep` keep running
    (contracts/intended/REASONS.md). The test stops what main left."""
    (old,), _ = _side(tmp_path, "main", "slow", ["{p} --timeout 1"])
    left = _left_in(tmp_path / "main" / "project")
    names = sorted(proc.name() for proc in left)
    for proc in left:
        proc.kill()
    (new,), _ = _side(tmp_path, "new", "slow", ["{p} --timeout 1"])
    assert new == old and new.code == 1 and "  test  TIMEOUT  <s>  make test" in new.out
    assert "sleep" in names
    assert not _left_in(tmp_path / "new" / "project")
