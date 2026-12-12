"""Exercise Windows packaging with the real distlib stubs, without executing PE files on POSIX."""

import json
import os
import shlex
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from pm import Layout, Target
from pm.environments import bundle
from pm.layout import validate_payload

pytestmark = pytest.mark.platforms("posix")

# Simulate only the target Python platform selection in pip's bundled script maker.
# distlib itself assembles the chosen console launcher and its embedded zip.
_DRIVER = """
import runpy, sys
from pathlib import Path
from pip._vendor.distlib import scripts
stem = sys.argv.pop(1)
original = scripts.ScriptMaker.__init__
def windows(self, *a, **kw):
    original(self,*a,**kw)
    self._is_nt = True
    self.set_mode = False
scripts.ScriptMaker.__init__ = windows
scripts.ScriptMaker._get_launcher = lambda self, kind: Path(scripts.__file__).with_name(stem).read_bytes()
while sys.argv[1] in ('-I','-B'):
    del sys.argv[1]
sys.argv.pop(0)
if sys.argv[0] == '-c':
    source = sys.argv.pop(1)
    exec(source)
else:
    runpy.run_path(sys.argv[0], run_name='__main__')
"""


@pytest.mark.parametrize("target,stub,machine", [
    (Target.WIN32_X64, "t64.exe", 0x8664),
    (Target.WIN32_ARM64, "t64-arm.exe", 0xAA64),
])
def test_msix_uses_a_relocatable_native_console_alias(
    tmp_path: Path, target: Target, stub: str, machine: int,
) -> None:
    root = tmp_path / "original"
    entry = f"python-3.14-{target.value}"
    python = root / "store" / entry / "python.exe"
    python.parent.mkdir(parents=True)
    # sys._base_executable runs the pinned CPython which carries pip.
    base = getattr(sys, "_base_executable", sys.executable)
    command = shlex.join([base, "-I", "-B", "-c", _DRIVER, stub])
    python.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    python.chmod(0o755)
    site = root / "venv/Lib/site-packages/hermes/cli"
    site.mkdir(parents=True)
    for path in (site, site.parent):
        (path / "__init__.py").touch()
    (site / "entry.py").write_text(
        "import json, os, sys\n"
        "def main():\n"
        "    print(json.dumps([sys.argv[1:], os.environ['PATH'], os.environ['PLAYWRIGHT_BROWSERS_PATH']]))\n"
    )
    (root / "repo").mkdir()
    (root / "store/store.json").write_text("{}")
    layout = Layout.resolve({"HERMES_HOME": str(tmp_path / "home")}, target=target)
    launcher = bundle._launcher(root, layout, entry, {"PATH": ["store/rg"], "PLAYWRIGHT_BROWSERS_PATH": "store"})
    assert launcher == "bin/hermes.exe"
    assert (root / "bin/hermes.cmd").is_file()
    (root / "manifest.json").write_text(json.dumps({
        "schema": 1, "repo": "repo", "store": "store", "venv": "venv", "target": target.value,
        "runtime": {"commands": {"hermes": launcher}},
    }))
    moved = root.rename(tmp_path / "moved package")
    validate_payload(moved, target)
    exe = moved / launcher
    data = exe.read_bytes()
    pe = struct.unpack_from("<I", data, 60)[0]
    assert data[:2] == b"MZ" and data[pe:pe + 4] == b"PE\x00\x00"
    assert struct.unpack_from("<H", data, pe + 4)[0] == machine
    assert f"#!<launcher_dir>\\..\\store\\{entry}\\python.exe -I -B\n".encode() in data
    with zipfile.ZipFile(exe) as archive:
        assert archive.namelist() == ["__main__.py"]
        assert str(root).encode() not in archive.read("__main__.py")
    # Exercise the exact embedded Python script, preserving argv and local paths after a move.
    argv = ["one two", "q&z", "中文"]
    result = subprocess.run([sys.executable, "-I", "-B", str(exe), *argv], cwd=tmp_path,
                            env={"PATH": os.defpath}, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    args, search, browser = json.loads(result.stdout)
    assert args == argv
    assert search.split(os.pathsep)[0] == str(moved / "store/rg")
    assert browser == str(moved / "store")
