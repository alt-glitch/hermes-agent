"""Ordinary filesystem work must not require CPython's optional native bindings."""

import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(("block", "probe"), [
    (False, "assert 'ctypes' not in sys.modules, 'an ordinary state read loaded ctypes'"),
    (True, "assert not fs.supports_exclusive_rename() or sys.platform == 'win32'"),
    (True, "assert platform.sysctl(b'hw.memsize') is None"),
])
def test_optional_native_operations_are_loaded_only_on_demand(block: bool, probe: str, tmp_path: Path) -> None:
    source = f"""
import sys
sys.path.insert(0, {str(Path(__file__).resolve().parents[2] / "src")!r})
if {block}:
    sys.modules['ctypes'] = None
from hermes.core import fs, platform
assert fs.read_json('missing.json') is fs.MISSING
{probe}
"""
    subprocess.run([sys.executable, "-I", "-c", source], check=True, cwd=tmp_path)
