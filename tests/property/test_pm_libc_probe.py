"""PM-15: the installer's shell libc probe and pm's Python probe give the same answer.

`packaging/install.sh` picks the bootstrap artifacts before any Python exists; pm picks every
later one. Generated ELF-ish files (random bytes with loader names placed at generated offsets,
across the 64 KiB window's edge, uppercase and partial spellings) are judged by both:
`detect_libc_of FILE` (sourced from the installer with `HERMES_INSTALL_LIB=1`) and
`libc_of_loader_bytes`. main kept the two probes identical by hand (f090ac7cb5).
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from pm.artifacts.target import libc_of_loader_bytes

INSTALLER = Path(__file__).resolve().parents[2] / "packaging" / "install.sh"
pytestmark = pytest.mark.skipif(not INSTALLER.is_file(), reason="the installer is not in this tree")
NAMES = [b"ld-musl-", b"ld-linux", b"/lib/ld-musl-x86_64.so.1", b"/lib64/ld-linux-x86-64.so.2", b"LD-LINUX",
         b"ld-mus", b"ld-linu", b"xld-linux-y", b"ld-musl-ld-linux"]


@st.composite
def binaries(draw: st.DrawFn) -> bytes:
    size = draw(st.sampled_from([64, 4096, 65530, 65536, 70000]))
    data = bytearray(draw(st.binary(min_size=size, max_size=size)))
    for _ in range(draw(st.integers(0, 3))):
        name = draw(st.sampled_from(NAMES))
        at = draw(st.integers(0, max(0, len(data) - 1)))
        data[at:at + len(name)] = name
    return bytes(data)


def shell_verdicts(files: list[Path]) -> list[str]:
    script = f'HERMES_INSTALL_LIB=1 . "{INSTALLER}"; for f in "$@"; do printf "%s|\\n" "$(detect_libc_of "$f")"; done'
    out = subprocess.run(["sh", "-c", script, "sh", *map(str, files)], capture_output=True, text=True,
                         timeout=120, check=True).stdout
    return [line.rstrip("|") for line in out.splitlines()]


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(st.lists(binaries(), min_size=1, max_size=8))
@example([b"\x7fELF" + b"\0" * 600 + b"/lib/ld-musl-aarch64.so.1\0", b"\x00" * 65534 + b"ld-linux"])
def test_shell_and_python_probes_agree(blobs: list[bytes]) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for index, blob in enumerate(blobs):
            path = Path(tmp) / f"bin{index}"
            path.write_bytes(blob)
            files.append(path)
        expected = [libc_of_loader_bytes(blob) or "" for blob in blobs]
        assert shell_verdicts(files) == expected
