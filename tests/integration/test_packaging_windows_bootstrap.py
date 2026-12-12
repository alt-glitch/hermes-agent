"""Windows PowerShell must not replace another installer's cache or previous runtime."""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.platforms("windows")


def test_powershell_exports_an_isolated_usable_interpreter(tmp_path: Path) -> None:
    checkout = tmp_path / "source"
    lock = checkout / "src/pm/lock.json"
    lock.parent.mkdir(parents=True)
    runtime = tmp_path / "py.tar.gz"
    base = Path(getattr(sys, "_base_executable", sys.executable))
    with tarfile.open(runtime, "w:gz") as archive:
        archive.add(base.resolve(), arcname="python/python.exe")
        for dll in base.parent.glob("*.dll"):
            archive.add(dll.resolve(), arcname=f"python/{dll.name}")
    digest = hashlib.sha256(runtime.read_bytes()).hexdigest()
    home = tmp_path / "profile"
    cache = tmp_path / "store/.downloads"
    cache.mkdir(parents=True)
    runtime.rename(cache / digest)
    ranges = {f"win32-{arch}": {"url": "file:///unused", "sha256": digest} for arch in ("x64", "arm64")}
    lock.write_text(json.dumps({"packages": {"python": {"artifacts": ranges}}}))

    old = home / f"cache/bootstrap/python-{digest[:12]}"
    old.mkdir(parents=True)
    (old / "prior").write_text("old content")
    script = Path(__file__).resolve().parents[2] / "packaging/install.ps1"
    env = dict(os.environ, HERMES_HOME=str(home), HERMES_INSTALL_DIR=str(checkout),
               HERMES_RUNTIME_DIR=str(cache.parent), HERMES_INSTALL_SYSTEM_PYTHON="0",
               PYTHONHOME=sys.base_prefix, INSTALLER=str(script), PREVIOUS=str(old))
    command = """
$previous = "$env:PREVIOUS.staging-$PID"
[void][IO.Directory]::CreateDirectory($previous)
[IO.File]::WriteAllText((Join-Path $previous 'note'), 'peer')
& $env:INSTALLER -PrintPython
exit $LASTEXITCODE
"""
    outputs = []
    for _ in range(2):
        result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                                cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        exe = Path(result.stdout.strip().splitlines()[-1])
        assert exe.is_relative_to(old.parent) and exe.is_file()
        subprocess.run([str(exe), "-c", "import sys; assert sys.version_info >= (3, 12)"],
                       cwd=tmp_path, env=env, check=True, timeout=15)
        assert (old / "prior").read_text() == "old content"
        assert any(p.read_text() == "peer" for p in old.parent.glob("*.staging-*/note"))
        outputs.append(exe)
    assert outputs[0] == outputs[1]


@pytest.mark.parametrize("interrupted", [True, False])
def test_powershell_dependency_failure_preserves_later_commits(tmp_path: Path, interrupted: bool) -> None:
    source, checkout = tmp_path / "source", tmp_path / "checkout"

    clean = dict(os.environ)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES"):
        clean.pop(key, None)

    def git(repo: Path, *args: str) -> str:
        cmd = ["git.exe", "-c", "user.name=t", "-c", "user.email=t@example.com", *args]
        return subprocess.run(cmd, cwd=repo, env=clean, capture_output=True, text=True, check=True,
                              timeout=15).stdout.strip()

    lock = source / "src/pm/lock.json"
    lock.parent.mkdir(parents=True)
    # Missing Python pin fails the dependency stage locally without downloading anything.
    lock.write_text("{}")
    git(source, "init", "-q", "-b", "main")
    git(source, "add", ".")
    git(source, "commit", "-qm", "working")
    git(tmp_path, "clone", "-q", str(source), str(checkout))
    original = git(checkout, "rev-parse", "HEAD")
    git(source, "commit", "-qm", "update", "--allow-empty")
    env = dict(clean, HERMES_HOME=str(tmp_path / "profile"), HERMES_INSTALL_DIR=str(checkout),
               HERMES_RUNTIME_DIR=str(tmp_path / "store"), HERMES_INSTALL_SYSTEM_PYTHON="0",
               HERMES_REPO_URL=str(source), HERMES_INSTALL_CHANNEL="",
               GIT_DIR=str(source / ".git"), GIT_WORK_TREE=str(source))
    script = Path(__file__).resolve().parents[2] / "packaging/install.ps1"

    def stage(name: str) -> int:
        return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(script), "-Stage", name], env=env, cwd=tmp_path, timeout=60).returncode

    assert stage("repository") == 0
    assert git(checkout, "rev-parse", "HEAD") == git(source, "rev-parse", "HEAD")
    if interrupted:
        git(checkout, "commit", "-qm", "user work", "--allow-empty")
        original = git(checkout, "rev-parse", "HEAD")
    expected = git(source, "rev-parse", "HEAD")
    marker = checkout / ".hermes-bootstrap-complete"
    neighbor = marker.with_suffix(".tmp")
    neighbor.write_text("unfinished job")
    assert stage("complete") == 0
    assert json.loads(marker.read_bytes())["pinnedCommit"] == git(checkout, "rev-parse", "HEAD")
    assert neighbor.read_text() == "unfinished job"
    assert stage("python-deps") == 1
    assert git(source, "rev-parse", "HEAD") == expected
    assert git(checkout, "rev-parse", "HEAD") == original
    assert git(checkout, "branch", "--show-current") == "main"


@pytest.mark.parametrize(("stage", "options"), [
    ("command", ["-IncludeDesktop"]), ("products", ["-IncludeDesktop"]), ("desktop", []), ("command", []),
])
def test_powershell_source_desktop_selection(tmp_path: Path, stage: str, options: list[str]) -> None:
    # Replace only the registry publisher in the disposable script, never alter the user's PATH.
    original = Path(__file__).resolve().parents[2] / "packaging/install.ps1"
    source = original.read_text(encoding="ascii")
    start = source.index("function Publish-HermesCommand(")
    stop = source.index("function Get-Hermes ", start)
    stub = """function Publish-HermesCommand([string]$bin) {
    [IO.File]::WriteAllText((Join-Path $InstallDir 'published'), $bin)
}
"""
    script = tmp_path / "install.ps1"
    isolated = source[:start] + stub + source[stop:]
    assert "[Microsoft.Win32.Registry]" not in isolated
    script.write_text(isolated, encoding="ascii")
    checkout = tmp_path / "app source"
    launcher = checkout / ".hermes/bin/hermes.cmd"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("@echo off\necho %* > invoked\nexit /b %OUTCOME%\n")
    if stage == "command" and not options:
        (checkout / "apps/desktop/release/win-arm64-unpacked").mkdir(parents=True)
    for code in ("42", "0"):
        env = dict(os.environ, HERMES_HOME=str(tmp_path / "profile"), HERMES_INSTALL_DIR=str(checkout),
                   HERMES_INSTALL_CHANNEL="", OUTCOME=code)
        result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                 str(script), "-Stage", stage, "-Json", *options],
                                env=env, cwd=tmp_path, timeout=30, capture_output=True, text=True)
        assert result.returncode == (1 if code == "42" else 0), (result.stdout, result.stderr)
        frame = json.loads(result.stdout.strip().splitlines()[-1])
        assert frame["stage"] == stage and frame["ok"] == (code == "0")
        assert (checkout / "invoked").read_text().strip() == "desktop --build-only"
        assert (checkout / "published").exists() == (code == "0")
