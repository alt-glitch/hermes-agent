"""Installing the Screen's packages on the gateway host from the pane (main's `display.install`,
bots/desktop/install.py): the plan the pane shows, sudo's password asked once and handed only to sudo, one install at a
time per profile, the output the pane reads, and main's refusals. The package manager and sudo are stand-ins on a PATH
of their own: nothing real is installed and no real sudo runs."""

import os
import shutil
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import psutil
import pytest
from tests.integration.waiting import until

from hermes.core.home import Home
from hermes.core.units import seconds
from hermes.rpc import assembly
from hermes.rpc.display_types import DisplayInstallLog, ReadDisplayInstall, StartDisplayInstall
from hermes.rpc.handlers import display
from hermes.rpc.methods import Empty
from hermes.rpc.server import Call, Connection, Fail
from hermes.tools.desktop.screen.install import LOCK, PACKAGES, Installer, InstallRefused, Plan, plan

pytestmark = pytest.mark.platforms("linux")

PASSWORD = "correct horse " + "battery"   # built at runtime: never a credential-shaped literal
SUDO = """#!/bin/sh
# sudo stand-in: -n (non-interactive) is refused, so a password is needed; -S reads it from stdin.
if [ "$1" = "-n" ]; then exit 1; fi
if [ "$1" = "-S" ]; then
  shift 3
  read -r given
  read -r expected < "${0%/*}/password"
  [ "$given" = "$expected" ] || { echo "Sorry, try again."; exit 1; }
fi
exec "$@"
"""
APT = """#!/bin/sh
# apt-get stand-in: reports what it was asked, waits on the hold pipe when the test made one.
echo "Reading package lists..."
echo "args: $*"
if [ -p "${0%/*}/hold" ]; then read -r _ < "${0%/*}/hold"; fi
echo "Setting up xvfb"
"""
COMMAND = "apt-get install -y --no-install-recommends " + " ".join(PACKAGES["apt"])


def _bin(root: Path, *, sudo: bool = True, apt: bool = True) -> Path:
    folder = root / "bin"
    folder.mkdir(parents=True)
    for name, body, wanted in (("sudo", SUDO, sudo), ("apt-get", APT, apt)):
        if wanted:
            (folder / name).write_text(body)
            (folder / name).chmod(0o755)
    (folder / "password").write_text(PASSWORD + "\n")
    return folder


def _desktop(app: assembly.App) -> Call[assembly.Services]:
    conn = Connection(send=lambda _: None, authenticated_socket=True, client="desktop", loopback=True)
    conn.advertise(("preview.open",))
    return Call(conn, app.services)


@pytest.fixture
def app(tmp_path: Path) -> Iterator[assembly.App]:
    home = tmp_path / "home"
    home.mkdir()
    with closing(assembly.start(Home.at(home))) as started:
        yield started


def _ended(call: Call[assembly.Services]) -> DisplayInstallLog:
    return until(lambda: (lambda log: log if not log.running else None)(
        display.install_log(call, ReadDisplayInstall(after=0))), timeout=60)


def test_the_pane_installs_the_screen_packages_with_sudo_s_password_once(
        app: assembly.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(_bin(tmp_path)))
    call = _desktop(app)
    plan = display.install_plan(call, Empty())
    assert (plan.command, plan.needs_password, plan.refusal, plan.running) == (f"sudo {COMMAND}", True, None, False)
    with pytest.raises(Fail, match="password sudo asks for"):
        display.install(call, StartDisplayInstall())

    # A wrong password: sudo says so in the log and the install fails with its code.
    display.install(call, StartDisplayInstall(password="wrong"))
    failed = _ended(call)
    assert failed.code == 1 and failed.lines == (f"$ sudo {COMMAND}", "Sorry, try again.")

    os.mkfifo(tmp_path / "bin" / "hold")   # the stand-in package manager waits until the test lets it finish
    started = display.install(call, StartDisplayInstall(password=PASSWORD))
    assert started.running and started.command == f"sudo {COMMAND}"
    until(lambda: "args: " + COMMAND.removeprefix("apt-get ") in display.install_log(
        call, ReadDisplayInstall()).lines)
    # One install per profile: again here, from another process of the profile (its lock file), or the plan says so.
    with pytest.raises(Fail, match=r"already running for this profile\.$"):
        display.install(call, StartDisplayInstall(password=PASSWORD))
    elsewhere = Installer(app.services.home.path, {"PATH": str(tmp_path / "bin")}, root=False)
    with pytest.raises(InstallRefused, match="another process"):
        elsewhere.start(PASSWORD)
    elsewhere.close()
    assert display.install_plan(call, Empty()).running is True
    (tmp_path / "bin" / "hold").write_text("go\n")

    done = _ended(call)
    assert done.code == 0
    assert done.lines == (f"$ sudo {COMMAND}", "Reading package lists...",
                          "args: " + COMMAND.removeprefix("apt-get "), "Setting up xvfb")
    # The pane reads only what is new; the lock is free again.
    assert display.install_log(call, ReadDisplayInstall(after=done.next)).lines == ()
    assert display.install_log(call, ReadDisplayInstall(after=2)).lines == done.lines[2:]
    assert (app.services.home.path / LOCK).exists()
    # The password went to sudo's stdin only: never into the log, an argument, the home or a repr.
    assert not any(PASSWORD in line for line in failed.lines + done.lines)
    assert PASSWORD not in repr(StartDisplayInstall(password=PASSWORD))
    for path in app.services.home.path.rglob("*"):
        assert not path.is_file() or PASSWORD.encode() not in path.read_bytes(), path


def test_a_host_without_sudo_is_handed_the_command_to_run_as_root(
        app: assembly.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """main's NO_SUDO: minimal containers ship no sudo, so the log carries the exact command for the host."""
    monkeypatch.setenv("PATH", str(_bin(tmp_path, sudo=False)))
    call = _desktop(app)
    plan = display.install_plan(call, Empty())
    assert (plan.command, plan.needs_password) == (f"sudo {COMMAND}", False)
    display.install(call, StartDisplayInstall())
    ended = _ended(call)
    assert ended.code == -2 and ended.lines == (
        f"install needs root and this host has no sudo; run on the host as root: {COMMAND}",)


def test_main_s_refusals_no_package_manager_a_sandboxed_screen_and_another_viewer(
        app: assembly.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(_bin(tmp_path, apt=False)))
    call = _desktop(app)
    plan = display.install_plan(call, Empty())
    assert (plan.command, plan.refusal) == (None, "No supported package manager (apt-get, dnf, pacman) on this host.")
    with pytest.raises(Fail, match="No supported package manager"):
        display.install(call, StartDisplayInstall(password=PASSWORD))

    # A Screen that would live in the terminal's sandbox is not built in this version: the gateway host install is
    # refused with the reason the Screen pane already shows, and nothing runs.
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + str(_bin(tmp_path / "with-apt")))
    (app.services.home.path / "config.yaml").write_text("terminal:\n  backend: docker\n")
    sandboxed = display.install_plan(call, Empty())
    assert sandboxed.refusal == ("This terminal sandbox cannot host Screen here. "
                                 "Its desktop must run inside the sandbox.")
    with pytest.raises(Fail, match="inside the sandbox"):
        display.install(call, StartDisplayInstall(password=PASSWORD))
    assert display.status(call, Empty()).blocker == sandboxed.refusal
    assert display.install_log(call, ReadDisplayInstall()).lines == ()

    remote = Call(Connection(send=lambda _: None, client="desktop", loopback=False), app.services)
    for method, params in ((display.install_plan, Empty()), (display.install, StartDisplayInstall()),
                           (display.install_log, ReadDisplayInstall())):
        with pytest.raises(Fail, match="authenticated gateway"):
            method(remote, params)


def test_the_screen_says_when_its_packages_can_be_installed(app: assembly.App) -> None:
    """The pane offers the install only for this host's missing Screen packages."""
    status = display.status(_desktop(app), Empty())
    missing = shutil.which("Xvfb", path=os.defpath) is None
    assert status.installable is missing
    assert (status.blocker == "Screen needs a Linux gateway with Xvfb, libXtst and Pillow XCB support.") is missing


def test_hermes_running_as_root_installs_without_sudo(tmp_path: Path) -> None:
    """main 5b1089a19c: as root the command carries no sudo and nothing asks for a password."""
    environ = {"PATH": str(_bin(tmp_path))}
    assert plan(environ, root=True) == Plan(command=COMMAND, needs_password=False, refusal=None)
    assert plan(environ, root=False).command == f"sudo {COMMAND}"
    assert plan(environ, root=True, platform="darwin").refusal == "Screen runs on Linux gateway hosts only."


def test_an_install_out_of_time_ends_its_whole_group_and_frees_the_profile(tmp_path: Path) -> None:
    """main 04f490c17e / 004b43f15c: past its time the package manager's whole group is ended and the profile's slot is
    free again for the next install."""
    folder = _bin(tmp_path)
    # The package manager's own child (dpkg) is what must not survive, even one that ignores TERM: it holds the
    # pipe and the dpkg lock (main 8b0774550a: the cleanup waits for the whole group, not the leader).
    child_script = '\'trap "" TERM; echo $$ > "$1/child"; read -r _ < "$1/hold"\''
    (folder / "apt-get").write_text(f'#!/bin/sh\necho started\n/bin/sh -c {child_script} child "${{0%/*}}" &\nwait\n')
    os.mkfifo(folder / "hold")
    home = tmp_path / "home"
    home.mkdir()
    installer = Installer(home, {"PATH": str(folder)}, root=False, timeout=seconds(1))
    try:
        installer.start(PASSWORD)
        ended = until(lambda: (lambda p: p if not p.running else None)(installer.progress(0)), timeout=60)
        assert ended.code == -9 and ended.lines[-1].startswith("install timed out after 1s")
        assert "started" in ended.lines
        child = int((folder / "child").read_text())
        until(lambda: not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE,
              timeout=10, why="the package manager's child outlived the install")
        (folder / "child").unlink()
        installer.start(PASSWORD)   # the slot is free again
        until(lambda: (folder / "child").exists())
        (folder / "hold").write_text("go\n")
        assert until(lambda: (lambda p: p if not p.running else None)(installer.progress(0))).code == 0
    finally:
        installer.close()
