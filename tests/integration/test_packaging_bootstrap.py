"""A preseeded bootstrap Python archive exercises the installer without network access."""

import hashlib
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from pm.artifacts.target import Target

INSTALL = Path(__file__).resolve().parents[2] / "packaging/install.sh"
pytestmark = pytest.mark.platforms("posix")


@pytest.fixture
def runtime(tmp_path: Path) -> Path:
    executable = tmp_path / "python3"
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$0" >> "$HOME/calls"\nexit 0\n')
    executable.chmod(0o755)
    archive = tmp_path / "runtime.tar.gz"
    with tarfile.open(archive, "w:gz") as stream:
        stream.add(executable, arcname="python/bin/python3")
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    downloads = tmp_path / "home/tools/.downloads"
    downloads.mkdir(parents=True)
    archive.rename(downloads / sha)
    lock = tmp_path / "checkout/src/pm/lock.json"
    lock.parent.mkdir(parents=True)
    pins = {target.value: {"url": "file:///nonexistent", "sha256": sha} for target in Target}
    lock.write_text(json.dumps({"packages": {"python": {"artifacts": pins}}}))
    launcher = tmp_path / "checkout/.hermes/bin/hermes"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\nexit 0\n")
    launcher.chmod(0o755)
    return tmp_path / f"home/cache/bootstrap/python-{sha[:12]}"


def _install(path: Path, *args: str, wrapper: str = "") -> subprocess.CompletedProcess[str]:
    tmp = path.parents[3]
    env = {"HOME": str(tmp), "HERMES_HOME": str(tmp / "home"), "BOOT": str(path), "PATH": os.environ["PATH"],
           "HERMES_INSTALL_SYSTEM_PYTHON": "0"}
    return subprocess.run(["sh", "-c", wrapper + 'exec sh "$@"', "sh", str(INSTALL), "--dir", str(tmp / "checkout"),
                           *args], env=env, capture_output=True, text=True, timeout=15, cwd=tmp)


def test_unusable_old_interpreter_and_stale_pid_stage_survive(runtime: Path) -> None:
    runtime.mkdir(parents=True)
    (runtime / "note").write_text("old runtime")
    result = _install(runtime, "--print-python", wrapper="""
mkdir "$BOOT.staging-$$"
printf peer > "$BOOT.staging-$$/data"
""")
    assert result.returncode == 0, result.stderr
    assert (runtime / "note").read_text() == "old runtime"
    peer, = runtime.parent.glob("*.staging-*/data")
    assert peer.read_text() == "peer"
    exe = Path(result.stdout.strip())
    assert exe.is_file()
    repeat = _install(runtime, "--print-python")
    assert repeat.returncode == 0 and repeat.stdout == result.stdout


def test_successful_install_does_not_delete_a_shared_bootstrap(runtime: Path) -> None:
    result = _install(runtime, "--print-python")
    assert result.returncode == 0, result.stderr
    note = runtime.parent / "some other job"
    note.write_text("still in use")
    installed = _install(runtime, "--stage", "python-deps", "--json")
    assert installed.returncode == 0 and json.loads(installed.stdout.splitlines()[-1])["ok"]
    assert note.read_text() == "still in use"
    assert Path(result.stdout.strip()).is_file()


def test_successful_install_releases_its_own_temporary_python(runtime: Path, tmp_path: Path) -> None:
    installed = _install(runtime, "--stage", "python-deps")
    assert installed.returncode == 0, installed.stderr
    called = (tmp_path / "calls").read_text().splitlines()
    assert len(called) >= 2
    assert not Path(called[-1]).exists()


def test_failed_extract_cannot_delete_a_replaced_directory(runtime: Path, tmp_path: Path) -> None:
    tool = tmp_path / "tar"
    tool.write_text("""#!/bin/sh
set -eu
for stage do :; done
if [ "$stage" = . ]; then stage=$PWD; fi
printf '%s' "$stage" > "$HOME/staging"
mv "$stage" "$stage.prior"
mkdir "$stage"
printf other > "$stage/work"
exit 91
""")
    tool.chmod(0o755)
    result = _install(runtime, "--print-python", wrapper='export PATH="$HOME:$PATH"; ')
    assert result.returncode != 0
    now = Path((tmp_path / "staging").read_text())
    assert (now / "work").read_text() == "other"


def test_interrupted_export_is_not_selected(runtime: Path, tmp_path: Path) -> None:
    private = runtime.with_name(runtime.name + ".export-old")
    partial = private / "python/bin/python3"
    partial.parent.mkdir(parents=True)
    partial.write_text('#!/bin/sh\ntouch "$HOME/unexpected"\n')
    partial.chmod(0o755)
    result = _install(runtime, "--print-python")
    assert result.returncode == 0
    assert Path(result.stdout.strip()) != partial
    assert not (tmp_path / "unexpected").exists()
