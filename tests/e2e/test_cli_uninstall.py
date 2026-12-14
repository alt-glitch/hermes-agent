"""`hermes uninstall` as a person runs it, on an install laid out the way `install.sh` lays one out, in a
temporary account: `~/.hermes` with its data, the checkout at `~/.hermes/hermes-agent` (a git repository
holding a copy of this tree's `src/`, so the uninstaller's executing root is the copy, never this
worktree), `~/.local/bin/hermes` linked to the checkout's launcher, the desktop app's data folder and menu
entry, a named profile with its alias, and the lines `main`'s installer wrote into `~/.bashrc`.

The launcher is a stand-in that records the gateway commands the uninstaller sends it; the commands run
through the real CLI from the copy. Every destructive run is preceded by a dry run that must name the
copy as the code to remove.
"""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e.repl_pty import Terminal

pytestmark = pytest.mark.platforms("posix")
SRC = Path(__file__).resolve().parents[2] / "src"
_ENTRY = "import sys; sys.path.insert(0, sys.argv.pop(1)); from hermes.cli.entry import main; sys.exit(main())"
_LAUNCHER = """#!/bin/sh
echo "$HERMES_HOME $*" >> "{calls}"
case "$*" in *"gateway stop"*) echo "✓ Stopped gateway for this profile" ;; esac
exit 0
"""
_BASHRC = """# my own settings
alias ll='ls -l'

# Hermes Agent
export PATH="$HOME/.hermes/hermes-agent/venv/bin:$PATH"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac
"""


class Account:
    def __init__(self, base: Path) -> None:
        self.home = base / "person"
        self.root = self.home / ".hermes"
        self.code = self.root / "hermes-agent"
        self.calls = base / "launcher-calls"
        self.link = self.home / ".local" / "bin" / "hermes"
        self.userdata = self.home / ".config" / "Hermes"
        self.entry = self.home / ".local" / "share" / "applications" / "com.nousresearch.hermes.desktop"
        self.profile = self.root / "profiles" / "work"
        self.alias = self.home / ".local" / "bin" / "work"

    def env(self) -> dict[str, str]:
        return {"HOME": str(self.home), "HERMES_HOME": str(self.root), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_DATA_HOME": str(self.home / ".local" / "share"),
                "TERM": "xterm-256color"}

    def argv(self, *args: str) -> list[str]:
        return [sys.executable, "-I", "-c", _ENTRY, str(self.code / "src"), "uninstall", *args]

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(self.argv(*args), env=self.env(), cwd=self.home, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=120, check=False)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


@pytest.fixture
def account(tmp_path: Path) -> Account:
    who = Account(tmp_path)
    for package in ("hermes", "pm"):
        shutil.copytree(SRC / package, who.code / "src" / package, copy_function=os.link,
                        ignore=shutil.ignore_patterns("__pycache__"))
    (who.code / "pyproject.toml").write_text("[project]\nname = 'hermes-agent'\n")
    _git(who.code, "init", "-q", "-b", "main")
    _git(who.code, "add", "pyproject.toml")
    _git(who.code, "commit", "-qm", "install")
    launcher = who.code / ".hermes" / "bin" / "hermes"
    launcher.parent.mkdir(parents=True)
    launcher.write_text(_LAUNCHER.format(calls=who.calls))
    launcher.chmod(0o755)
    who.link.parent.mkdir(parents=True)
    who.link.symlink_to(launcher)
    (who.root / "config.yaml").write_text("_config_version: 30\nmodel:\n  default: some/model\n")
    (who.root / ".env").write_text("OPENROUTER_API_KEY=sk-test\n")
    with sqlite3.connect(who.root / "state.db") as db:
        db.executescript("CREATE TABLE schema_version (v); CREATE TABLE sessions (id); CREATE TABLE messages (id);")
    for kept in ("sessions/s1.jsonl", "memories/MEMORY.md", "tools/store.json", "installs/abc/state.json"):
        (who.root / kept).parent.mkdir(parents=True, exist_ok=True)
        (who.root / kept).write_text("x\n")
    (who.root / "node" / "bin").mkdir(parents=True)  # an old install's runtime tree in the home
    who.profile.mkdir(parents=True)
    (who.profile / "config.yaml").write_text("_config_version: 30\n")
    who.alias.write_text("#!/bin/sh\nexec hermes -p work \"$@\"\n")
    who.userdata.mkdir(parents=True)
    (who.userdata / "connections.json").write_text("{}\n")
    who.entry.parent.mkdir(parents=True)
    who.entry.write_text("[Desktop Entry]\nName=Hermes\n")
    (who.home / ".cache" / "hermes").mkdir(parents=True)
    (who.home / ".bashrc").write_text(_BASHRC)
    return who


def _dry_run_names_the_copy(who: Account, *flags: str) -> str:
    done = who.run("--dry-run", *flags)
    assert done.returncode == 0, done.stdout + done.stderr
    assert f"Code checkout: {who.code}" in done.stdout, done.stdout  # never this worktree
    return done.stdout


def test_keep_data_removes_the_code_and_what_the_installer_put_around_it(account: Account) -> None:
    who = account
    plan = _dry_run_names_the_copy(who)
    assert f"Keep Hermes config/data: {who.root}" in plan
    assert who.code.exists()  # the dry run changed nothing
    done = who.run("--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert not who.code.exists() and not who.link.is_symlink()
    assert (who.root / "config.yaml").exists() and (who.root / "sessions" / "s1.jsonl").exists()
    assert (who.root / "tools" / "store.json").exists() and (who.root / "installs" / "abc" / "state.json").exists()
    assert who.profile.exists() and who.alias.exists()
    assert who.userdata.exists()  # the desktop's own data is kept with the person's data
    assert not who.entry.exists() and not (who.home / ".cache" / "hermes").exists()
    assert not (who.root / "node").exists()
    bashrc = (who.home / ".bashrc").read_text()
    assert "hermes-agent/venv/bin" not in bashrc and "# Hermes Agent" not in bashrc
    assert "alias ll='ls -l'" in bashrc and '.local/bin:$PATH"' in bashrc  # the shared ~/.local/bin line stays
    assert who.calls.read_text().splitlines() == [f"{who.root} gateway stop", f"{who.root} gateway uninstall"]
    assert "Your configuration and data have been preserved:" in done.stdout
    assert "Uninstall Complete!" in done.stdout


def test_full_with_yes_removes_the_home_but_never_other_profiles(account: Account) -> None:
    who = account
    plan = _dry_run_names_the_copy(who, "--full")
    assert "Named profiles (interactive uninstall asks before removing):" in plan and "- work:" in plan
    done = who.run("--full", "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert not who.code.exists() and not who.userdata.exists()
    assert sorted(p.name for p in who.root.iterdir()) == ["profiles"]
    assert (who.profile / "config.yaml").exists() and who.alias.exists()


def _interactive(who: Account, *answers: tuple[str, str]) -> tuple[int, str]:
    with Terminal.spawn(who.argv(), env=who.env(), cwd=who.home) as term:
        for prompt, answer in answers:
            term.wait_text(prompt)
            term.type(answer)
            term.press("enter")
        code = term.wait_exit(120)
        return code, term.transcript()


def test_interactive_full_asks_about_profiles_and_removes_them_when_told(account: Account) -> None:
    who = account
    _dry_run_names_the_copy(who, "--full")
    code, screen = _interactive(who, ("Select option [1/2/3]:", "2"), ("profile(s)? [y/N]:", "y"),
                                ("to confirm:", "yes"))
    assert code == 0, screen
    assert "Other profiles detected:" in screen and "Plus 1 profile(s): work" in screen
    assert not who.root.exists() and not who.alias.exists() and not who.code.exists()


@pytest.mark.parametrize("answers", [[("Select option [1/2/3]:", "3")],
                                     [("Select option [1/2/3]:", "1"), ("to confirm:", "no")]])
def test_cancelling_changes_nothing(account: Account, answers: list[tuple[str, str]]) -> None:
    who = account
    _dry_run_names_the_copy(who)
    code, screen = _interactive(who, *answers)
    assert code == 0 and "Uninstall cancelled." in screen, screen
    assert who.code.exists() and who.link.is_symlink() and not who.calls.exists()


def test_without_a_terminal_or_yes_it_refuses(account: Account) -> None:
    done = account.run()
    assert done.returncode == 1
    assert "'hermes uninstall' requires an interactive terminal" in done.stderr
    assert account.code.exists()


def test_data_removes_the_homes_data_and_keeps_the_code_and_runtimes(account: Account) -> None:
    who = account
    plan = who.run("--data", "--dry-run")
    assert plan.returncode == 0, plan.stdout + plan.stderr
    assert "Dry run: no data or processes changed." in plan.stdout and (who.root / ".env").exists()
    done = who.run("--data", "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    left = sorted(p.name for p in who.root.iterdir())
    assert left == [".hermes-data-removed", "hermes-agent", "installs", "profiles", "tools"], left
    assert not who.userdata.exists()  # the default root's desktop data goes with it
    assert who.link.is_symlink() and who.code.exists()
    assert "✓ Hermes data removed." in done.stdout
    again = who.run("--yes")  # the emptied home is still recognised: the code uninstall can follow
    assert again.returncode == 0, again.stdout + again.stderr
    assert not who.code.exists()


def test_data_refuses_while_the_homes_gateway_runs(account: Account) -> None:
    who = account
    sleeper = subprocess.Popen(["sleep", "60"])
    try:
        (who.root / "gateway_state.json").write_text(f'{{"gateway_state": "running", "pid": {sleeper.pid}}}')
        done = who.run("--data", "--yes")
    finally:
        sleeper.kill()
        sleeper.wait()
    assert done.returncode == 1 and "the gateway of this home is running" in done.stdout
    assert (who.root / ".env").exists()


@pytest.mark.parametrize("make", ["project", "sqlite", "account"])
def test_a_home_that_is_not_a_hermes_home_is_refused_with_nothing_removed(
    account: Account, tmp_path: Path, make: str
) -> None:
    """`main` e0137a0276 (a project's config.yaml), 08609b4b6e (another app's state.db), 2a598648b2 (the account)."""
    who = account
    if make == "project":
        stranger = tmp_path / "project"
        stranger.mkdir()
        (stranger / "config.yaml").write_text("name: my-project\nbuild: make\n")
    elif make == "sqlite":
        stranger = tmp_path / "app"
        stranger.mkdir()
        with sqlite3.connect(stranger / "state.db") as db:
            db.execute("CREATE TABLE settings (key, value)")
    else:  # HERMES_HOME pointed at the account's home folder, which even holds a Hermes-looking config.yaml
        stranger = who.home
        (stranger / "config.yaml").write_text("_config_version: 30\n")
    env = {**who.env(), "HERMES_HOME": str(stranger)}
    for flags in (["--yes"], ["--full", "--yes"], ["--data", "--yes"]):
        done = subprocess.run(who.argv(*flags), env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=120, check=False)
        assert done.returncode == 1, done.stdout + done.stderr
        assert "refusing to remove" in done.stdout
    assert who.code.exists() and (who.root / ".env").exists()
    if make != "account":
        assert any(stranger.iterdir())


def test_gui_removes_the_desktop_app_only(account: Account) -> None:
    who = account
    done = who.run("--gui", "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert not who.userdata.exists() and not who.entry.exists()
    assert who.code.exists() and (who.root / "config.yaml").exists()
    assert "The Hermes agent is still installed." in done.stdout
    assert "sudo apt remove hermes" in done.stdout


def test_gui_summary_reports_what_the_desktop_app_gates_on(account: Account) -> None:
    done = account.run("--gui-summary")
    assert done.returncode == 0, done.stderr
    summary = json.loads(done.stdout)
    assert summary["agent_installed"] is True and summary["gui_installed"] is True
    assert summary["steward"] is None and summary["code_removal_allowed"] is True
    assert summary["userdata_dir"] == str(account.userdata) and summary["userdata_exists"] is True
    assert str(account.entry) in summary["packaged_app_paths"]


def test_code_that_is_not_a_checkout_is_the_installers_to_remove(account: Account) -> None:
    who = account
    shutil.rmtree(who.code / ".git")
    (who.code / ".install_method").write_text("nix\n")
    done = who.run("--yes")
    assert done.returncode == 1
    assert "This Hermes was installed by Nix." in done.stdout and "hermes uninstall --data" in done.stdout
    assert who.code.exists()


@pytest.mark.parametrize("flags", [["--keep-checkout"], ["--json"], ["--bundle-version", "1.0"]])
def test_migration_flags_alone_are_a_usage_error(account: Account, flags: list[str]) -> None:
    done = account.run(*flags)
    assert done.returncode == 2
    assert "can only be used with --migrate-from-source <PATH>" in done.stderr


def test_migrate_from_source_is_not_in_this_version_and_changes_nothing(account: Account) -> None:
    done = account.run("--migrate-from-source", str(account.code), "--yes")
    assert done.returncode == 1
    assert "is not available in this version" in done.stdout and "Nothing was changed." in done.stdout
    assert account.code.exists() and account.link.is_symlink()


def test_full_removes_a_stale_socket_left_in_the_home(account: Account) -> None:
    """`main` 0d6e611456: a gateway's stale control socket is neither a file nor a folder."""
    who = account
    with socket.socket(socket.AF_UNIX) as stale:
        stale.bind(str(who.root / "gateway.sock"))
    done = who.run("--full", "--yes")
    assert done.returncode == 0, done.stdout + done.stderr
    assert sorted(p.name for p in who.root.iterdir()) == ["profiles"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root removes from a read-only folder")
def test_a_home_that_survives_a_full_uninstall_is_never_called_complete(account: Account) -> None:
    """`main` 3b62a68d95, 1bc2560232: the code is gone by the last step, so a home left behind must be said."""
    who = account
    locked = who.root / "sessions"
    locked.chmod(0o555)
    try:
        done = who.run("--full", "--yes")
    finally:
        locked.chmod(0o755)
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"Uninstall did not finish: Hermes data is still present in {who.root}" in done.stdout
    assert "Uninstall Complete!" not in done.stdout
    assert not who.code.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root removes from a read-only folder")
def test_code_that_cannot_be_removed_is_never_called_complete(account: Account) -> None:
    """An uninstall that leaves the checkout behind (a file the account cannot delete) says so and exits 1;
    `main` warned and went on to "Uninstall Complete!"."""
    who = account
    stuck = who.code / "src" / "stuck"
    stuck.mkdir()
    (stuck / "file").write_text("x\n")
    stuck.chmod(0o555)
    try:
        done = who.run("--yes")
    finally:
        stuck.chmod(0o755)
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"Uninstall did not finish: the code is still present in {who.code}. Remove it with:" in done.stdout
    assert f"    rm -rf {who.code}" in done.stdout
    assert "Uninstall Complete!" not in done.stdout
    assert (who.root / "config.yaml").exists()


def test_a_desktop_app_stamp_names_the_app_as_the_steward(account: Account) -> None:
    """The build stamp's `distribution` names who owns the code (`main` steward.py), whatever the method."""
    who = account
    shutil.rmtree(who.code / ".git")
    (who.code / "install-stamp.json").write_text('{"distribution": "desktop-app", "payload": "bundled"}\n')
    done = who.run("--yes")
    assert done.returncode == 1
    assert "Hermes is managed by the desktop app." in done.stdout
    assert who.code.exists()


def _as_the_image(who: Account) -> None:
    """The image's /opt/hermes: a runtime bundle's stamp, and the method file the Dockerfile writes."""
    (who.code / "install-stamp.json").write_text('{"distribution": "runtime", "payload": "runtime"}\n')
    (who.code / ".install_method").write_text("docker\n")


@pytest.mark.parametrize("flags", [["--yes"], ["--data", "--yes"]])
def test_a_docker_image_points_at_the_volume_for_its_data(account: Account, flags: list[str]) -> None:
    """In the image the home is the mounted volume and also the account's home (HOME=/opt/data), which no
    command inside the container removes: both the code refusal and `--data` say where the data lives and
    how the host removes it, and change nothing."""
    who = account
    shutil.rmtree(who.code / ".git")
    _as_the_image(who)
    done = subprocess.run(who.argv(*flags), env={**who.env(), "HOME": str(who.root)}, cwd=who.home,
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120, check=False)
    assert done.returncode == 1, done.stdout + done.stderr
    assert f"is in {who.root}, the volume this container" in done.stdout, done.stdout
    assert "docker rm -v <container>" in done.stdout and "docker volume rm <volume>" in done.stdout
    assert "hermes uninstall --data" not in done.stdout
    assert who.code.exists() and (who.root / "config.yaml").is_file() and (who.root / "state.db").is_file()


def test_a_profiles_data_is_removed_inside_the_image_as_anywhere(account: Account) -> None:
    """A profile's home under the volume is not the volume: `--data` removes it as it does outside."""
    who = account
    shutil.rmtree(who.code / ".git")
    _as_the_image(who)
    env = {**who.env(), "HOME": str(who.root), "HERMES_HOME": str(who.profile)}
    done = subprocess.run(who.argv("--data", "--yes"), env=env, cwd=who.home, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    assert not (who.profile / "config.yaml").exists()
    assert (who.root / "config.yaml").is_file() and who.code.exists()


_HOUSEKEEPING = """
import itertools, os, pathlib, sys
pack = pathlib.Path(".git/objects/pack")
print("writing", flush=True)
for n in itertools.count():
    pack.mkdir(parents=True, exist_ok=True)
    (pack / f".tmp-{n % 50}").write_bytes(b"x")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="git's detached gc is a POSIX process group")
def test_git_housekeeping_left_running_in_the_checkout_is_stopped_before_it_is_removed(account: Account) -> None:
    """A `git gc --auto` forked detached by an earlier commit or fetch in the checkout keeps writing into
    `.git` (`.git/gc.pid` names it): the removal stopped with "Directory not empty" (the network test's
    intermittent leftover). The stand-in leads its own session in the checkout, as git's daemonized gc does."""
    who = account
    writer = subprocess.Popen([sys.executable, "-I", "-c", _HOUSEKEEPING], cwd=who.code, start_new_session=True,
                              stdout=subprocess.PIPE, text=True)
    try:
        assert writer.stdout is not None and writer.stdout.readline() == "writing\n"
        (who.code / ".git" / "gc.pid").write_text(f"{writer.pid} {socket.gethostname()}")
        done = who.run("--yes")
        assert done.returncode == 0, done.stdout + done.stderr
        assert f"Stopped git's background housekeeping in the checkout (process {writer.pid})" in done.stdout
        assert writer.wait(timeout=30) != 0
        assert not who.code.exists()
    finally:
        writer.kill()
        writer.wait()
