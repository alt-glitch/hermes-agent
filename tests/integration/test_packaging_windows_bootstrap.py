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
