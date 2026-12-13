"""A chat's `/update` (`hermes.services.update.chat`): `hermes update --gateway` runs in its own session so
it outlives the gateway it restarts, and leaves its output and exit status where `main`'s gateway watcher
reads them (`.update_output.txt`, `.update_exit_code`), whatever happened to the update."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core.home import Home, ProfileId
from hermes.services import install
from hermes.services.update import chat

pytestmark = pytest.mark.platforms("posix")


def _checkout(tmp_path: Path, body: str) -> tuple[Path, Path]:
    root, home = tmp_path / "hermes-agent", tmp_path / "home"
    home.mkdir()
    if body:
        launcher = root / ".hermes" / "bin" / "hermes"
        launcher.parent.mkdir(parents=True)
        launcher.write_text(f"#!/bin/sh\n{body}\n")
        launcher.chmod(0o755)
    else:
        root.mkdir()
    return root, home


def test_the_update_runs_in_its_own_session_and_reports_how_it_ended(tmp_path: Path) -> None:
    root, home = _checkout(tmp_path, f'echo "$@ for $HERMES_HOME"\n'
                                     f'[ -e "$HERMES_HOME/{chat.EXIT_CODE}" ] && echo stale\n'
                                     f'{sys.executable} -c "import os; print(os.getsid(0))"\nexit 3')
    (home / chat.EXIT_CODE).write_text("0")  # the previous update's: never taken for this one's while it runs
    chat.start(root, home, {"PATH": "/usr/bin:/bin"}).wait(timeout=60)
    assert chat.finished(home) == 3
    said = chat.output(home).splitlines()
    assert said[0] == f"update --gateway for {home}"
    assert int(said[1]) not in (os.getsid(0), 0)  # a new session: the gateway's restart does not end it


def test_an_update_that_cannot_start_still_reports(tmp_path: Path) -> None:
    root, home = _checkout(tmp_path, "")
    chat.start(root, home, {"PATH": "/usr/bin:/bin"}).wait(timeout=60)
    assert chat.finished(home) == 127
    assert "hermes" in chat.output(home)


def test_nothing_ran_yet(tmp_path: Path) -> None:
    assert chat.finished(tmp_path) is None and chat.output(tmp_path) == ""


@pytest.mark.parametrize(("kind", "expected"), [
    ("git", None),
    ("nix", "does not apply to this install (nix). Update it with:\n  Update Hermes through the Nix source"),
    ("docker", "doesn't apply inside the Docker container"),
    ("managed", "Cannot update Hermes Agent: this Hermes installation is managed by homebrew-tap.\n"
                "Use your package manager to upgrade or reinstall Hermes."),
    ("unknown", "✗ Not a git repository. Please reinstall:\n  curl -fsSL https://hermes-agent.nousresearch.com/"),
])
def test_the_refusal_a_chat_shows_names_what_updates_this_install(tmp_path: Path, kind: str,
                                                                  expected: str | None) -> None:
    """Only a git checkout is updated by `hermes update`; anything else names its own update command (`main`'s
    is_managed and detect_install_method refusals in gateway/slash_commands.py)."""
    root, home_root = tmp_path / "hermes-agent", tmp_path / "home"
    root.mkdir()
    home_root.mkdir()
    environ = {"PATH": "/usr/bin:/bin"}
    if kind == "git":
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    elif kind == "managed":
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        environ["HERMES_MANAGED"] = "homebrew-tap"
    elif kind == "docker":
        (root / "install-stamp.json").write_text('{"distribution": "docker", "payload": "bundled"}\n')
        (root / ".install_method").write_text("docker\n")
    elif kind != "unknown":
        (root / ".install_method").write_text(f"{kind}\n")
    home = Home.of(home_root, ProfileId.DEFAULT)
    facts, _stamp = install.read(str(root), home, environ)
    refusal = install.update_refusal(facts, home, environ)
    assert refusal is None if expected is None else (refusal is not None and expected in refusal), refusal
    assert refusal is None or "Update it with:\n  hermes update" not in refusal  # never points at itself
