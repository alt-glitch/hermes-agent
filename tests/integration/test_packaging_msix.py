"""Exercise Windows archive publication with local inputs and an interruptible SDK stand-in."""

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.platforms("windows")

_SDK = r"""
import os, sys, zipfile
from pathlib import Path
command, *args = sys.argv[1:]
assert command == 'bundle' and args[0] == '/d' and args[2] == '/p', args
assert sorted(p.read_bytes() for p in Path(args[1]).iterdir()) == [b'arm', b'x64']
out = Path(args[3])
assert not out.exists()
mode = os.environ['TEST_PACK']
if mode == 'fail':
    out.write_bytes(b'interrupted')
    raise SystemExit(7)
if mode == 'torn':
    out.write_bytes(b'wrong format')
    raise SystemExit(0)
if mode == 'race':
    Path(os.environ['TEST_TARGET']).write_bytes(b'peer archive')
identity = '<Identity Name="NousResearch.HermesAgent"/>'
root = 'Package' if mode == 'wrong-root' else 'Bundle'
if mode == 'nested':
    identity = f'<Other>{identity}</Other>'
manifest = f'<{root} xmlns="http://schemas.microsoft.com/appx/2013/bundle">{identity}</{root}>'
with zipfile.ZipFile(out, 'x') as archive:
    archive.writestr('[Content_Types].xml', '<Types/>')
    archive.writestr('AppxMetadata/AppxBundleManifest.xml', manifest[:-2] if mode == 'truncated' else manifest)
    archive.writestr('contents', mode)
"""


def test_combine_preserves_the_previous_bundle_and_peer_output(tmp_path: Path) -> None:
    output = tmp_path / "our builds"
    target = output / "test.msixbundle"
    script = Path(__file__).resolve().parents[2] / "packaging/bundle/build.ps1"
    (tmp_path / "build.ps1").write_text(script.read_text().replace(
        "$makeappx = Find-MakeAppx", "$makeappx = Join-Path $PSScriptRoot 'makeappx.cmd'"))
    (tmp_path / "makeappx.cmd").write_text(f'@"{sys.executable}" -I "%~dp0sdk.py" %*\n')
    (tmp_path / "sdk.py").write_text(_SDK)
    (tmp_path / "test-x64.msix").write_bytes(b"x64")
    (tmp_path / "test-arm64.msix").write_bytes(b"arm")

    def combine(mode: str, other: str = "test-arm64.msix") -> int:
        command = "& .\\build.ps1 -Combine 'test-x64.msix','" + other + "' -Out 'our builds'"
        env = dict(os.environ, TEST_PACK=mode, TEST_TARGET=str(target), TEMP=str(tmp_path))
        return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                              cwd=tmp_path, env=env, timeout=30).returncode

    assert combine("one") == 0
    first = target.read_bytes()
    for mode in ("fail", "torn", "nested", "wrong-root", "truncated"):
        assert combine(mode) != 0
        assert target.read_bytes() == first
    lock = target.with_suffix(".msixbundle.lock")
    lock.write_bytes(b"belongs to another build")
    assert combine("locked") != 0
    assert target.read_bytes() == first
    assert lock.read_bytes() == b"belongs to another build"
    lock.unlink()
    assert combine("missing", "missing.msix") != 0
    assert combine("duplicate", "test-x64.msix") != 0
    assert target.read_bytes() == first
    assert combine("two") == 0
    with zipfile.ZipFile(target) as archive:
        assert archive.read("contents") == b"two"
    assert combine("race") != 0
    assert target.read_bytes() == b"peer archive"
    assert combine("unknown") != 0
    assert target.read_bytes() == b"peer archive"
    assert list(output.iterdir()) == [target]
