"""The source installer uses the checkout's own build-only command, even on a repair."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.integration.test_cli_desktop import BINARY, LAUNCHER, environment, script, setup

INSTALL = Path(__file__).resolve().parents[2] / "packaging/install.sh"
pytestmark = [pytest.mark.platforms("posix"), pytest.mark.skipif(sys.platform != "linux", reason="Linux app layout")]


def _stage(root: Path, name: str, *options: str, **kwargs: str) -> subprocess.CompletedProcess[str]:
    env = environment(root)
    env["PATH"] += os.pathsep + os.environ["PATH"]
    result = subprocess.run(["sh", str(INSTALL), "--dir", env["CHECKOUT"], "--stage", name, "--json", *options],
                            env={**env, **kwargs}, cwd=root, capture_output=True, text=True, timeout=45)
    frame = json.loads(result.stdout.splitlines()[-1])
    assert frame["stage"] == name and frame["ok"] == (result.returncode == 0)
    return result


@pytest.mark.parametrize(("stage", "options"), [
    ("command", ["--include-desktop"]), ("command", ["-IncludeDesktop"]),
    ("products", ["--include-desktop"]), ("desktop", []),
])
def test_explicit_build_uses_checkout_cli_without_launching(tmp_path: Path, stage: str, options: list[str]) -> None:
    workspace = setup(tmp_path)
    launcher = workspace.root / ".hermes/bin/hermes"
    script(launcher, LAUNCHER)
    result = _stage(tmp_path, stage, *options)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (workspace.release / BINARY).read_text() == "first"
    assert (workspace.app / "invocations.log").read_text().count("scripts/package.ts") == 1
    assert (tmp_path / "user/.local/bin/hermes").resolve() == launcher
    assert not (tmp_path / "child.json").exists()


def test_repair_refreshes_a_stale_app_retaining_the_previous_build_on_failure(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    script(workspace.root / ".hermes/bin/hermes", LAUNCHER)
    assert _stage(tmp_path, "command").returncode == 0
    log = workspace.app / "invocations.log"
    assert not log.exists() and not workspace.release.exists()
    workspace.prepare(source=False, force=True, env=environment(tmp_path))
    before = log.read_bytes()
    assert _stage(tmp_path, "command").returncode == 0
    assert log.read_bytes() == before
    (workspace.app / "package.json").write_text('{"name":"updated"}')
    failed = _stage(tmp_path, "command", TORN="1")
    assert failed.returncode == 1
    assert "desktop" in json.loads(failed.stdout.splitlines()[-1])["reason"].lower()
    assert (workspace.release / BINARY).read_text() == "first"
    assert _stage(tmp_path, "command", GENERATION="second").returncode == 0
    assert (workspace.release / BINARY).read_text() == "second"
    assert not (tmp_path / "child.json").exists()


@pytest.mark.parametrize("existing", ["mac-arm64", "linux-arm64-unpacked", "win-arm64-unpacked"])
def test_arm64_build_directories_trigger_a_repair(tmp_path: Path, existing: str) -> None:
    workspace = setup(tmp_path)
    script(workspace.root / ".hermes/bin/hermes", "import sys\nassert sys.argv[1:] == ['desktop', '--build-only']\n"
           "sys.exit(23)")
    (workspace.release / existing).mkdir(parents=True)
    failed = _stage(tmp_path, "command")
    assert failed.returncode == 1
    assert "desktop" in json.loads(failed.stdout.splitlines()[-1])["reason"].lower()
    assert not (tmp_path / "user/.local/bin/hermes").is_symlink()


def test_repair_after_the_desktop_was_parked_for_replacement(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    script(workspace.root / ".hermes/bin/hermes", LAUNCHER)
    binary = workspace.prepare(source=False, force=True, env=environment(tmp_path))
    previous = workspace.release / ".previous"
    previous.mkdir()
    binary.parent.rename(previous / binary.parent.name)
    result = _stage(tmp_path, "command")
    assert result.returncode == 0 and binary.is_file()
    assert binary.read_text() == "first"
