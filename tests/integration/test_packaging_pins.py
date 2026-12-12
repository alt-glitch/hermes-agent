"""Every pin an installer uses comes from `src/pm/lock.json` (bug class PM-15, Python-pin drift).

`packaging/install.sh` reads the bootstrap Python's url and sha256 from the cloned checkout's
lock.json at run time, with its own small JSON reader: the reader must give exactly what
`json.load` gives for every package, target and field. `packaging/install.ps1` needs Git before
there is a checkout to read, so it embeds the git pins between generated markers: the block must
equal the lock. On a mismatch the test prints the block to paste.
"""

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LOCK = REPO / "src" / "pm" / "lock.json"
MIRROR = REPO / "src" / "pm" / "artifact-mirror.json"
INSTALL_SH = REPO / "packaging" / "install.sh"
INSTALL_PS1 = REPO / "packaging" / "install.ps1"


def _expected_ps1_block() -> str:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    mirror = json.loads(MIRROR.read_text(encoding="utf-8"))
    git = lock["packages"]["git"]
    rows = [f"    '{target}' = @{{ Version = '{git['version']}'; Url = '{a['url']}'; Sha256 = '{a['sha256']}' }}"
            for target, a in sorted(git["artifacts"].items())]
    prefix = f"{mirror['origin'].rstrip('/')}/{mirror['prefix']}"
    return "\n".join(["$script:GitPins = @{", *rows, "}", f"$script:MirrorPrefix = '{prefix}'"])


def test_install_ps1_git_pins_are_the_lock() -> None:
    text = INSTALL_PS1.read_text(encoding="utf-8").replace("\r\n", "\n")
    found = re.search(r"^# BEGIN GENERATED[^\n]*\n(.*?)\n# END GENERATED$", text, re.S | re.M)
    assert found, "install.ps1 lost its generated block"
    expected = _expected_ps1_block()
    assert found.group(1) == expected, f"regenerate install.ps1's block from lock.json:\n{expected}"


def _scalars(value: object, path: tuple[str, ...]) -> list[tuple[str, str]]:
    if isinstance(value, dict):
        return [row for key, item in value.items() for row in _scalars(item, (*path, key))]
    if isinstance(value, list):
        return [row for index, item in enumerate(value) for row in _scalars(item, (*path, str(index)))]
    return [("/".join(path), str(value))]


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_install_sh_reads_every_pin_as_json_does() -> None:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    rows = [row for name, package in lock["packages"].items()
            for row in _scalars(package["artifacts"], ("packages", name, "artifacts"))]
    rows += [("packages/python/version", lock["packages"]["python"]["version"]), ("schema", str(lock["schema"]))]
    script = 'HERMES_INSTALL_LIB=1 . "$1"; shift; for p in "$@"; do json_get "$LOCK" "$p"; done'
    result = subprocess.run(["sh", "-c", script, "sh", str(INSTALL_SH), *(path for path, _ in rows)],
                            env={"PATH": "/usr/bin:/bin", "LOCK": str(LOCK)},
                            capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == [value for _, value in rows]


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_bootstrap_rechecks_a_cached_archive_before_extracting_it(tmp_path: Path) -> None:
    source = tmp_path / "upstream"
    source.write_bytes(b"verified")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cached = tmp_path / "tools" / ".downloads" / digest
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"modified")
    script = """
        HERMES_INSTALL_LIB=1 . "$1"
        download() { cp "$1" "$2"; }
        fetch_pinned "$2" "$3" ""
    """

    def fetch() -> None:
        subprocess.run(["sh", "-c", script, "sh", str(INSTALL_SH), str(source), digest],
                       env={"PATH": "/usr/bin:/bin", "HERMES_HOME": str(tmp_path)}, check=True)

    fetch()
    assert cached.read_bytes() == b"verified"
    source.unlink()
    fetch()
    assert cached.read_bytes() == b"verified"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_bootstrap_rejects_a_non_digest_before_using_it_as_a_path(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    (tools / ".downloads").mkdir(parents=True)
    (tools / "old").write_bytes(b"old")
    script = 'HERMES_INSTALL_LIB=1 . "$1"; fetch_pinned unused ../old ""'
    result = subprocess.run(["sh", "-c", script, "sh", str(INSTALL_SH)],
                            env={"PATH": "/usr/bin:/bin", "HERMES_HOME": str(tmp_path)}, capture_output=True)
    assert result.returncode != 0
    assert b"sha256" in result.stderr
