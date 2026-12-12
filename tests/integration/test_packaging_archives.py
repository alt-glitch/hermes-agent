"""Exercise build.sh with a tiny staged payload, Git and the platform's tar."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    source = Path(__file__).resolve().parents[2] / "packaging"
    repo = tmp_path / "test repo"
    shutil.copytree(source / "bundle", repo / "packaging/bundle")
    shutil.copy2(source / "install.sh", repo / "packaging")
    (repo / "bin").mkdir()
    (repo / "bin/python3.14").symlink_to(sys.executable)
    (repo / "src").mkdir()
    (repo / "src/pm.py").write_text("""
import json, os, subprocess, sys
from pathlib import Path
def git(*args):
    return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args],
                          text=True, capture_output=True, check=True).stdout.strip()
commit = git('rev-parse', '--verify', sys.argv[sys.argv.index('--ref')+1])
payload = Path(sys.argv[sys.argv.index('--out')+1])
payload.mkdir(parents=True)
(payload/'manifest.json').write_text(json.dumps({
    'commit':commit, 'target':'linux-x64', 'runtime':{'commands':{'hermes':'bin/hermes'}}}))
(payload/'data').write_text(os.environ.get('CONTENT','one'))
if os.environ.get('MOVE'):
    git('commit','--allow-empty','-qm','second')
""")
    _git(repo, "init", "-qb", "main")
    _git(repo, "commit", "--allow-empty", "-qm", "first")
    return repo


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          cwd=repo, capture_output=True, text=True, timeout=10, check=True).stdout.strip()


def _archive(repo: Path) -> Path:
    return repo / "out" / f"hermes-agent-{_git(repo, 'rev-parse', '--short', 'HEAD')}-linux-x64.tar.gz"


def _build(repo: Path, kind: str = "tar", **settings: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HOME=str(repo), HERMES_HOME=str(repo / "home"), HERMES_INSTALL_SYSTEM_PYTHON="1",
               PATH=str(repo / "bin") + os.pathsep + os.environ["PATH"])
    return subprocess.run(["sh", "packaging/bundle/build.sh", "--format", kind, "--out", "out"],
                          env={**env, **settings}, cwd=repo, text=True, capture_output=True, timeout=15)


def test_ref_moves_after_staging(checkout: Path) -> None:
    archive = _archive(checkout)
    commit = _git(checkout, "rev-parse", "HEAD")
    result = _build(checkout, MOVE="yes")
    assert result.returncode == 0, result.stderr
    assert commit != _git(checkout, "rev-parse", "HEAD")
    with tarfile.open(archive) as item:
        manifest = item.extractfile("payload/manifest.json")
        assert manifest and json.load(manifest)["commit"] == commit


def test_archive_never_follows_a_link(checkout: Path) -> None:
    archive = _archive(checkout)
    archive.parent.mkdir()
    victim = checkout / "notes"
    victim.write_text("user content")
    archive.symlink_to(victim)
    result = _build(checkout)
    assert victim.read_text() == "user content"
    assert result.returncode != 0
    assert archive.is_symlink()


@pytest.mark.parametrize("competing", [False, True])
def test_failed_or_stale_build_preserves_previous_archive(checkout: Path, competing: bool) -> None:
    archive = _archive(checkout)
    first = _build(checkout)
    assert first.returncode == 0, first.stderr
    original = archive.read_bytes()
    second = _build(checkout, CONTENT="two")
    assert second.returncode == 0, second.stderr
    updated = archive.read_bytes()
    assert original != updated
    (checkout / "peer").write_bytes(original)
    tool = checkout / "bin/tar"
    tool.write_text("""#!/bin/sh
printf partial > "$4"
if [ -n "$COMPETING" ]; then
    mv "$HOME/peer" "$TARGET"
    exec "$REAL_TAR" "$@"
fi
exit 17
""")
    tool.chmod(0o755)
    real = shutil.which("tar")
    assert real
    result = _build(checkout, REAL_TAR=real, TARGET=str(archive), COMPETING="yes" if competing else "")
    assert archive.read_bytes() == (original if competing else updated)
    assert result.returncode != 0


def test_non_package_at_output_name_is_left_in_place(checkout: Path) -> None:
    archive = _archive(checkout)
    archive.parent.mkdir()
    archive.write_bytes(b"user data")
    assert _build(checkout).returncode != 0
    assert archive.read_bytes() == b"user data"


@pytest.mark.parametrize("kind,extension", [("appimage", "AppImage"), ("dmg", "dmg")])
def test_platform_tools_get_private_output_and_replace_previous_package(
    checkout: Path, kind: str, extension: str,
) -> None:
    tool = checkout / "bin" / ("mock-appimage" if kind == "appimage" else "hdiutil")
    (checkout / "assets").mkdir()
    (checkout / "assets/dmg-volume.png").touch()
    tool.write_text(r"""#!/bin/sh
set -eu
if [ "$1" = create ]; then
    test -f "$5/Hermes Agent/manifest.json"
    for output do :; done
    { printf '%s' "$CONTENT"; printf koly; dd if=/dev/zero bs=1 count=508 2>/dev/null; } > "$output"
else
    test "$ARCH" = x86_64
    test -x "$1/AppRun"
    test -f "$1/payload/manifest.json"
    printf '\177ELF0000AI\002%s' "$CONTENT" > "$2"
    chmod +x "$2"
fi
""")
    tool.chmod(0o755)
    archive = _archive(checkout).with_suffix("").with_suffix("." + extension)
    for text in ("first", "second"):
        result = _build(checkout, kind, APPIMAGETOOL="bin/mock-appimage", CONTENT=text)
        assert result.returncode == 0, result.stderr
        assert text.encode() in archive.read_bytes()
        if kind == "appimage":
            assert os.access(archive, os.X_OK)


def test_parent_moved_before_archiver_writes(checkout: Path) -> None:
    archive = _archive(checkout)
    assert _build(checkout).returncode == 0
    original = archive.read_bytes()
    tool = checkout / "bin/tar"
    tool.write_text("""#!/bin/sh
set -eu
mv "$HOME/out" "$HOME/prior"
mkdir "$HOME/out"
for private in "$HOME/prior"/.hermes-build-*; do
    mkdir "$HOME/out/$(basename "$private")"
done
exec "$REAL_TAR" "$@"
""")
    tool.chmod(0o755)
    real = shutil.which("tar")
    assert real
    result = _build(checkout, REAL_TAR=real, CONTENT="new")
    assert result.returncode != 0
    assert not any(p.is_file() for p in archive.parent.rglob("*"))
    assert (checkout / "prior" / archive.name).read_bytes() == original
