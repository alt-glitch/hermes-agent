"""Assemble and inspect a Termux package without installing it or running Android binaries."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(shutil.which("dpkg-deb") is None, reason="needs dpkg-deb")]
PREFIX = "/data/data/com.termux/files/usr"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo,
                          capture_output=True, text=True, timeout=10, check=True).stdout.strip()


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[2] / "packaging"
    repo = tmp_path / "source with spaces"
    for folder in ("bundle", "termux"):
        shutil.copytree(source / folder, repo / "packaging" / folder)
    shutil.copy2(source / "install.sh", repo / "packaging")
    (repo / "bin").mkdir()
    (repo / "bin/python3.14").symlink_to(sys.executable)
    (repo / "src").mkdir()
    (repo / "src/pm.py").write_text("""
import json, os, subprocess, sys
from pathlib import Path
if os.environ.get("MOVE"):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "commit", "--allow-empty", "-qm", "moved"], check=True)
ref = sys.argv[sys.argv.index("--ref") + 1]
stamp = subprocess.check_output(["git", "rev-parse", ref], text=True).strip()
out = Path(sys.argv[sys.argv.index("--out") + 1])
if os.environ.get("REPLACE_STAGE"):
    out.parent.rename(out.parent.with_name("original"))
    out.parent.mkdir()
    (out.parent / "keep").write_text("another owner")
    raise SystemExit(17)
(out / "bin").mkdir(parents=True)
(out / "bin/hermes").write_text(stamp)
(out / "bin/hermes").chmod(0o755)
(out / "manifest.json").write_text(json.dumps({
    "target": os.environ.get("TARGET", "linux-arm64-bionic"),
    "commit": os.environ.get("REVISION", stamp),
    "runtime": {"commands": {"hermes": os.environ.get("LAUNCHER", "bin/hermes")}},
}))
""")
    _git(repo, "init", "-qb", "main")
    _git(repo, "commit", "--allow-empty", "-qm", "first")
    return repo


def _build(repo: Path, *args: str, **settings: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HOME=str(repo), HERMES_HOME=str(repo / "home"), HERMES_INSTALL_SYSTEM_PYTHON="1",
               TERMUX_VERSION="test", PREFIX=PREFIX, PATH=str(repo / "bin") + os.pathsep + os.environ["PATH"])
    env.update(settings)
    return subprocess.run(["sh", "packaging/termux/build-deb.sh", "--out", "out", *args],
                          cwd=repo, env=env, text=True, capture_output=True, timeout=20)


def _extract(repo: Path, archive: Path, folder: str) -> Path:
    dest = repo / folder
    subprocess.run(["dpkg-deb", "--extract", str(archive), str(dest)], check=True, timeout=10)
    return dest / PREFIX.lstrip("/")


@pytest.mark.parametrize(("tag", "version"), [
    ("v1.2.3", "1.2.3-1"),
    ("canary.20260831T120000Z-v1.2.3", "1.2.3~canary.20260831T120000Z-1"),
])
def test_termux_pins_the_commit_before_version_and_build(checkout: Path, tag: str, version: str) -> None:
    pinned = _git(checkout, "rev-parse", "HEAD")
    _git(checkout, "tag", tag)
    result = _build(checkout, MOVE="1")
    assert result.returncode == 0, result.stderr
    assert _git(checkout, "rev-parse", "HEAD") != pinned
    archive, = (checkout / "out").glob("*.deb")
    root = _extract(checkout, archive, "first")
    payload = root / "lib/hermes-agent"
    assert (payload / "bin/hermes").read_text() == pinned
    assert (payload / ".install_method").read_text() == "apt\n"
    assert os.access(root / "bin/hermes", os.X_OK)
    assert archive.name == f"hermes-agent_{version}_aarch64.deb"


@pytest.mark.parametrize("version", ["1.2.3\nProvides: injected", "1.2.3_/../../out"])
def test_termux_rejects_version_data_before_archiving(checkout: Path, version: str) -> None:
    tool = checkout / "bin/dpkg-deb"
    tool.write_text('#!/bin/sh\ntouch "$HOME/archived"\n')
    tool.chmod(0o755)
    result = _build(checkout, "--version", version)
    assert result.returncode != 0
    assert not (checkout / "archived").exists()


def test_termux_leaves_a_replaced_staging_directory_untouched(checkout: Path) -> None:
    temp = checkout / "temporary"
    temp.mkdir()
    result = _build(checkout, TMPDIR=str(temp), REPLACE_STAGE="1")
    assert result.returncode != 0
    assert [note.read_text() for note in temp.glob("*/keep")] == ["another owner"]


@pytest.mark.parametrize("setting", [
    {"TARGET": "linux-x64"}, {"REVISION": "0" * 40}, {"LAUNCHER": "bin/other"},
    {"PREFIX": "/data/other"}, {"PREFIX": PREFIX + "/../another"},
])
def test_termux_refuses_mismatched_payload_or_root(checkout: Path, setting: dict[str, str]) -> None:
    result = _build(checkout, "--version", "1.0.0", **setting)
    assert result.returncode != 0
    assert not list((checkout / "out").glob("*.deb"))


@pytest.mark.parametrize("kind", ["file", "link", "interrupted", "truncated"])
def test_termux_keeps_existing_output(checkout: Path, kind: str) -> None:
    output = checkout / "out"
    output.mkdir()
    archive = output / "hermes-agent_1.2.3_aarch64.deb"
    args = ("--version", "1.2.3")
    if kind in ("interrupted", "truncated"):
        assert _build(checkout, *args).returncode == 0
        assert _build(checkout, *args).returncode == 0
        tool = checkout / "bin/dpkg-deb"
        real = shutil.which("dpkg-deb")
        tool.write_text(f"""#!/bin/sh
set -eu
if [ "$1" != --build ]; then exec "{real}" "$@"; fi
if [ "{kind}" = interrupted ]; then printf partial > "$4"; exit 17; fi
"{real}" "$@"
"{sys.executable}" -I - "$4" <<'CUT'
import sys
from pathlib import Path
archive = Path(sys.argv[1])
archive.write_bytes(archive.read_bytes()[:-72])
CUT
""")
        tool.chmod(0o755)
    else:
        if kind == "link":
            archive.symlink_to(checkout / "neighbor")
        archive.write_bytes(b"my data")
    previous = archive.read_bytes()
    result = _build(checkout, *args)
    assert archive.read_bytes() == previous
    assert result.returncode != 0
    assert archive.is_symlink() == (kind == "link")
