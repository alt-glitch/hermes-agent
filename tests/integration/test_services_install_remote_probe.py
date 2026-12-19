"""The update check's remote probe ends with its whole process tree.

`hermes --version` (and the status the desktop and `hermes update --check` read) asks the
checkout's origin for its branch tip with `git ls-remote`, which forks `git remote-http(s)`. A
remote that accepts the connection and never answers makes the probe time out. `main` runs that
probe in its own process group and kills all of it on timeout (605037755a: a plain
`subprocess.run` timeout killed only `git`, and the helper outlived the CLI). Real processes: the
origin is a listening socket on loopback that never answers.
"""

import os
import socket
import subprocess
import sys
from pathlib import Path

import psutil

from hermes.services.install import install_id

DRIVER = """
import os, sys
from hermes.core import home
from hermes.services import version
for line in version.report(sys.argv[1], home.resolve(os.environ, None), os.environ):
    print(line)
"""


def _homed_under(home: Path) -> list[str]:
    left = []
    for process in psutil.process_iter():
        try:
            if process.environ().get("HERMES_HOME") == str(home):
                left.append(" ".join(process.cmdline()))
        except psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess:
            continue
    return left


def test_a_remote_that_never_answers_leaves_no_git_behind(tmp_path: Path) -> None:
    git_env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    root, home = tmp_path / "checkout", tmp_path / "home"
    subprocess.run(["git", "init", "-q", "-b", "main", root], check=True, env=git_env)
    subprocess.run(["git", "-C", root, "commit", "-q", "--allow-empty", "-m", "one"], check=True, env=git_env)
    (home / "installs" / install_id(str(root))).mkdir(parents=True)   # this home's own install: it is checked
    with socket.socket() as silent:
        # The kernel completes each handshake from the backlog; nothing ever reads or answers.
        silent.bind(("127.0.0.1", 0))
        silent.listen(8)
        origin = f"http://127.0.0.1:{silent.getsockname()[1]}/hermes-agent.git"
        subprocess.run(["git", "-C", root, "remote", "add", "origin", origin], check=True, env=git_env)
        env = {**os.environ, "HERMES_HOME": str(home), "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
        env.pop("HERMES_PROFILE", None)
        done = subprocess.run([sys.executable, "-c", DRIVER, str(root)], env=env, capture_output=True, text=True,
                              timeout=120, check=False)
        assert done.returncode == 0, done.stderr
        assert done.stdout.startswith("Hermes Agent v"), done.stdout
        assert _homed_under(home) == []
