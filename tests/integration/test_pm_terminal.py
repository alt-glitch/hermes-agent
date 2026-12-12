"""The terminal and the Python environment become active together or neither does."""

import os
import sys
from pathlib import Path

import pytest

from pm.artifacts.target import Target
from pm.environments import terminal, venv
from pm.environments.generation import Family
from pm.errors import InstallError

pytestmark = pytest.mark.platforms("posix")
TARGET = Target.LINUX_X64


@pytest.fixture
def source(tmp_path: Path) -> Path:
    root = tmp_path / "checkout with spaces"
    for path in ("pnpm-lock.yaml", "package.json", "pnpm-workspace.yaml", "src/pm/lock.json",
                 "apps/tui/scripts/package.mjs", "apps/tui/src/main.ts", "apps/tui/package.json",
                 "packages/terminal-model/package.json", "packages/wire/package.json"):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("{}")
    return root


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(0o700)
    return path


def test_generation_activation_requires_complete_terminal(source: Path, tmp_path: Path) -> None:
    family = Family(tmp_path / "active generations")
    uv = _script(tmp_path / "uv", 'mkdir -p "$UV_PROJECT_ENVIRONMENT/bin"\n'
                                  'ln -s "$INTERPRETER" "$UV_PROJECT_ENVIRONMENT/bin/python"\n')
    tools = {
        "pnpm": _script(tmp_path / "pnpm", """
test "$*" = '--filter @hermes/tui... install --frozen-lockfile --ignore-scripts --offline'
test -f apps/tui/src/main.ts
mkdir node_modules
"""),
        "node": _script(tmp_path / "node", """
if test "$1" = --experimental-ffi; then exit 0; fi
test "$1" = apps/tui/scripts/package.mjs
test -d node_modules
mkdir -p "$2/node_modules/@opentui/core" "$2/node_modules/@opentui/core-linux-x64"
echo next > "$2/hermes-terminal.js"
touch "$2/hermes-tui.js" "$2/node_modules/@opentui/core/index.node.js"
if test "$TORN" = no; then touch "$2/node_modules/@opentui/core-linux-x64/libopentui.so"; fi
"""),
    }

    def install(torn: str) -> Path:
        env = {"PATH": os.defpath, "UV_OFFLINE": "1", "TORN": torn, "INTERPRETER": sys.executable}
        with family.acquire() as lease:
            made = venv.build(family, lease, python=Path(sys.executable), uv=uv, checkout=source,
                              inputs=terminal.inputs(source, TARGET, "venv"), extras=frozenset(), groups=(),
                              env=env, prepare=lambda root: terminal.build(source, TARGET, root, env, tools))
            return made.path

    first = install("no")
    initial = family.selected()
    assert initial and initial.path == first and terminal.ready(first, TARGET)
    (source / "apps/tui/src/main.ts").write_text("changed")
    assert terminal.inputs(source, TARGET, "venv") != initial.manifest["inputs"]
    with pytest.raises(InstallError, match="incomplete terminal"):
        install("yes")
    assert family.selected() == initial and terminal.ready(first, TARGET)
    second = install("no")
    assert second != first and terminal.ready(second, TARGET)
    assert not (source / "node_modules").exists()
    native = second / "tui/dist/node_modules/@opentui/core-linux-x64/libopentui.so"
    retained = native.rename(tmp_path / "outside")
    native.symlink_to(retained)
    assert not terminal.ready(second, TARGET)


def test_redirected_build_inputs_are_not_hashed(source: Path) -> None:
    recipe = source / "apps/tui/scripts/package.mjs"
    previous = recipe.rename(source.parent / "external")
    recipe.symlink_to(previous)
    with pytest.raises(InstallError, match="build input"):
        terminal.inputs(source, TARGET, "venv")


def test_no_project_or_no_native_binding_preserves_python_only_install(source: Path, tmp_path: Path) -> None:
    assert terminal.inputs(source, Target.LINUX_ARM64_BIONIC, "base") == "base"
    assert terminal.inputs(tmp_path, TARGET, "base") == "base"


def test_source_uses_only_the_running_generation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.cli.commands.tui import _prepared

    current = tmp_path / "current"
    monkeypatch.setattr(sys, "prefix", str(current / "venv"))
    assert _prepared({"HERMES_GENERATION": str(tmp_path / "other")}) is None
    assert _prepared({"HERMES_GENERATION": str(current)}) == current / "tui"


def test_relocated_package_starts_its_own_backend_from_an_unrelated_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json
    import subprocess

    from hermes.cli.commands import tui
    from pm import layout

    payload = tmp_path / "moved package"
    site = payload / "venv/lib/python3/site-packages"
    for name in ("repo", "store", "bin"):
        (payload / name).mkdir(parents=True)
    (payload / "bin/hermes").touch()
    (payload / "store/store.json").write_text("{}")
    (payload / "manifest.json").write_text(json.dumps({
        "schema": 1, "repo": "repo", "venv": "venv", "store": "store", "target": layout.detect().value,
        "runtime": {"commands": {"hermes": "bin/hermes"}},
    }))
    for root, label in ((site, "packaged"), (tmp_path, "shadow")):
        package = root / "hermes"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "rpc.py").write_text(f"import sys; print('{label}', sys.argv[1])")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(layout, "PACKAGE_DIR", site / "pm")
    monkeypatch.setattr(tui, "__file__", str(site / "hermes/cli/commands/tui/__init__.py"))
    env = {"HERMES_INSTALL_ROOT": str(tmp_path)}
    assert tui._prepared(env) == payload / "tui"
    command = json.loads(env["HERMES_TUI_BACKEND"])
    result = subprocess.run(command, cwd=tmp_path, env={"PYTHONPATH": str(tmp_path)},
                            capture_output=True, text=True, check=True, timeout=10)
    assert result.stdout == "packaged --stdio\n"
    env["HERMES_TUI_BACKEND"] = '["custom"]'
    assert tui._prepared(env) == payload / "tui"
    assert env["HERMES_TUI_BACKEND"] == '["custom"]'
