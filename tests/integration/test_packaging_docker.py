"""Exercise the image's shell hook without a daemon, host account changes or real volumes."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the Docker image uses GNU coreutils")
DOCKER = Path(__file__).resolve().parents[2] / "packaging" / "docker"
_SHIMS = """
id() {
    case "$*" in
        -u) echo 0 ;;
        '-u hermes') cat uid ;;
        '-g hermes') echo 10000 ;;
        *) exit 2 ;;
    esac
}
usermod() {
    echo "$*" >> account
    if [ "$1" = -d ]; then
        echo "$2" > home
    else
        [ -z "${FAIL_REMAP:-}" ] || return 1
        echo "$3" > uid
    fi
}
getent() { echo "hermes:x:10000:10000::$(cat home):/bin/sh"; }
groupmod() { echo "$*" >> account; }
chown() { echo "$*" >> chowns; }
find() {
    case "$*" in
        *-xdev*) echo "$*" >> walks; [ -z "${FAIL_WALK:-}" ] ;;
    esac
}
"""


@pytest.fixture
def volume(tmp_path: Path) -> Path:
    (tmp_path / "build-uid").write_text("10000\n")
    (tmp_path / "uid").write_text("10000\n")
    (tmp_path / "home").write_text("/opt/data\n")
    (tmp_path / "walks").touch()
    commands = tmp_path / "commands"
    commands.mkdir()
    drop = commands / "s6-setuidgid"
    drop.write_text('#!/bin/sh\n[ "$1" = hermes ] || exit 2\nshift\nexec "$@"\n')
    drop.chmod(0o755)
    data = tmp_path / "data"
    data.mkdir()
    return data


def _boot(volume: Path, **env: str) -> subprocess.CompletedProcess[str]:
    root = volume.parent
    script = (DOCKER / "boot.sh").read_text()
    for path, target in (("/command", "commands"), ("/etc/hermes/build-uid", "build-uid"),
                         ("/opt/hermes/repo", "repo"), ("/var/run/docker.sock", "socket"),
                         ("/run/hermes-service", "run")):
        script = script.replace(path, str(root / target))
    return subprocess.run(["timeout", "3", "/bin/sh", "-c", _SHIMS + script], cwd=root,
                          env={"PATH": f"{root}/commands:/usr/bin:/bin", "XDG_RUNTIME_DIR": str(root / "runtime"),
                               "HERMES_HOME": str(volume), **env}, text=True, capture_output=True, timeout=6)


def test_uid_change_and_default_boot_invalidate_an_earlier_walk(volume: Path) -> None:
    root = volume.parent
    for uid in ("1234", "1234", "10000", "1234"):
        (root / "uid").write_text("10000\n")  # a fresh container sharing the volume
        _boot(volume, PUID=uid).check_returncode()
    walks = (root / "walks").read_text().splitlines()
    assert walks == [f"{volume} -xdev -user 10000 -exec chown -h 1234 {{}} +"] * 2
    assert (volume / ".hermes-uid-remap").read_text().strip() == "1234"


def test_failed_walk_retries_with_already_remapped_passwd(volume: Path) -> None:
    _boot(volume, HERMES_UID="2345", PUID="1234", FAIL_WALK="yes").check_returncode()
    assert not (volume / ".hermes-uid-remap").exists()
    for _ in range(2):
        _boot(volume, HERMES_UID="2345").check_returncode()
    assert (volume.parent / "walks").read_text().count("chown -h 2345") == 2
    assert (volume / ".hermes-uid-remap").read_text().strip() == "2345"


def test_existing_main_marker_skips_completed_walk(volume: Path) -> None:
    (volume / ".hermes-uid-remap").write_text("1234\n")
    _boot(volume, PUID="1234").check_returncode()
    assert not (volume.parent / "walks").read_text()


def test_failed_uid_change_restores_home_and_stops(volume: Path) -> None:
    result = _boot(volume, PUID="1234", FAIL_REMAP="yes")
    assert (volume.parent / "home").read_text().strip() == "/opt/data"
    assert result.returncode == 1
    assert not (volume / ".env").exists()


@pytest.mark.parametrize("kind", ["link", "fifo"])
def test_marker_cannot_redirect_or_block_boot(volume: Path, kind: str) -> None:
    outside = volume.parent / "unrelated"
    outside.write_text("keep")
    for name in (".hermes-uid-remap", ".hermes-volume-uid"):
        if kind == "link":
            (volume / name).symlink_to(outside)
        else:
            os.mkfifo(volume / name)
    _boot(volume, HERMES_UID="1234").check_returncode()
    assert outside.read_text() == "keep"
    marker = volume / ".hermes-uid-remap"
    assert marker.is_file() and not marker.is_symlink()
    assert marker.read_text().strip() == "1234"


@pytest.mark.parametrize(("script", "expected"), [
    ("main.sh", "hermes hermes --version"),
    ("hermes", "hermes /opt/hermes/bin/hermes --version"),
    ("s6-rc.d/profile-gateways/run", "hermes s6-svscan /run/hermes-service"),
])
def test_drop_privileges_before_using_volume_commands(tmp_path: Path, script: str, expected: str) -> None:
    # The image exposes ~/.local/bin for wrappers. Do not consult it while still root.
    commands = tmp_path / "commands"
    local = tmp_path / "local"
    commands.mkdir()
    local.mkdir()
    for file, body in (
        (commands / "id", "echo 0"),
        (commands / "s6-setuidgid", 'echo "$*"'),
        (local / "id", "echo id >> consulted; echo 0"),
        (local / "s6-setuidgid", "echo drop >> consulted; exit 1"),
    ):
        file.write_text(f"#!/bin/sh\n{body}\n")
        file.chmod(0o755)
    source = (DOCKER / script).read_text().replace("/command/", f"{commands}/")
    source = source.replace("/usr/bin/id", str(commands / "id"))
    result = subprocess.run(["/bin/sh", "-c", source, "image", "--version"], cwd=tmp_path, text=True,
                            env={"PATH": f"{local}:/usr/bin:/bin", "HERMES_HOME": str(tmp_path)}, capture_output=True)
    assert not (tmp_path / "consulted").exists()
    assert result.returncode == 0
    assert result.stdout.strip() == expected


@pytest.mark.parametrize("uid", ["10000", "1234"])
def test_restart_recovers_passwd_if_remap_was_killed(volume: Path, uid: str) -> None:
    root = volume.parent
    (root / "uid").write_text(uid)
    (root / "home").write_text("/tmp/hermes-uid-remap.Example1\n")
    _boot(volume, PUID="1234").check_returncode()
    assert (root / "home").read_text().strip() == "/opt/data"
    assert (root / "uid").read_text().strip() == "1234"
