#!/usr/bin/env python3
"""Build the `main` install the upgrade-bridge tests update (`tests/differential/main_install.py`).

    python3 scripts/compat/bridge_fixture.py DIR [--main CHECKOUT]

Needs network once (pinned tools, plugins and wheels not in this machine's caches); the tests then run offline.
DIR must not exist yet. It receives:

- `upstream.git`: a bare repository borrowing this repository's objects (git alternates; a ref of this
  repository must hold 770108ef16, checked), its `main` at that commit (the user's `origin`, as a clone of
  GitHub would be);
- `s1-pristine/`: `main` installed by `main`'s own `scripts/install.sh` (taken from `--main`, the frozen
  checkout, default `$HERMES_MAIN`) from that `origin`, non-interactive, as a user whose `HOME` is
  `s1/user`, `HERMES_HOME` `s1/home` and runtime store `s1/store`. The install is made in `s1/` and moved:
  its launchers name `s1/` by absolute path, where each test mounts its own copy;
- `s1/`: left empty, the mount point.

uv's cache is this machine's (`UV_CACHE_DIR`), as the tests' is: the wheels `main` locks are mostly there.
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

MAIN_COMMIT = "770108ef16"
REPO = Path(__file__).resolve().parents[2]


def _git(*args: str, cwd: Path | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    return done.stdout.strip()


def upstream(directory: Path) -> None:
    common = Path(_git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=REPO))
    commit = _git("rev-parse", f"{MAIN_COMMIT}^{{commit}}", cwd=REPO)
    # Borrowed objects survive a `git gc` of this repository only while a ref of it holds them.
    if not _git("for-each-ref", "--count=1", "--contains", commit, "--format=%(refname)", cwd=REPO):
        sys.exit(f"no ref of this repository holds {MAIN_COMMIT}: fetch main's history first")
    _git("init", "-q", "--bare", "--initial-branch=main", str(directory))
    (directory / "objects/info/alternates").write_text(f"{common / 'objects'}\n", encoding="utf-8")
    _git("update-ref", "refs/heads/main", commit, cwd=directory)


def install(directory: Path, main: Path) -> None:
    live = directory / "s1"
    home, user, store = live / "home", live / "user", live / "store"
    for part in (home, user, store):
        part.mkdir(parents=True)
    script = directory / "install.sh"
    script.write_text(_git("show", f"{MAIN_COMMIT}:scripts/install.sh", cwd=main) + "\n", encoding="utf-8")
    env = {
        "HOME": str(user), "HERMES_HOME": str(home), "HERMES_RUNTIME_DIR": str(store),
        "PLAYWRIGHT_BROWSERS_PATH": str(store), "HERMES_REPO_URL": str(directory / "upstream.git"),
        "UV_LINK_MODE": "copy", "UV_NO_CONFIG": "1", "XDG_CACHE_HOME": str(user / ".cache"),
        "XDG_CONFIG_HOME": str(user / ".config"), "XDG_DATA_HOME": str(user / ".local/share"),
        "LANG": "C.UTF-8", "TERM": "xterm-256color", "COLUMNS": "100", "USER": os.environ.get("USER", "user"),
        "LOGNAME": os.environ.get("USER", "user"), "SHELL": "/bin/bash",
        "PATH": f"{user}/.local/bin:/usr/local/bin:/usr/bin:/bin",
    }
    if os.environ.get("UV_CACHE_DIR"):
        env["UV_CACHE_DIR"] = os.environ["UV_CACHE_DIR"]
    args = ["bash", str(script), "--commit", MAIN_COMMIT, "--dir", str(home / "hermes-agent"),
            "--hermes-home", str(home), "--non-interactive", "--no-gateway-service"]
    done = subprocess.run(args, env=env, cwd=user, stdin=subprocess.DEVNULL)
    script.unlink()
    if done.returncode:
        sys.exit(f"main's installer exited {done.returncode}; {live} is kept for reading")
    launcher = user / ".local/bin/hermes"
    answered = subprocess.run([str(launcher), "--version"], env=env, capture_output=True, text=True)
    if answered.returncode or MAIN_COMMIT[:7] not in answered.stdout:
        sys.exit(f"`hermes --version` did not name {MAIN_COMMIT[:7]}:\n{answered.stdout}{answered.stderr}")
    live.rename(directory / "s1-pristine")
    live.mkdir()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--main", type=Path, default=os.environ.get("HERMES_MAIN"),
                        help="main's frozen checkout (default: $HERMES_MAIN)")
    args = parser.parse_args()
    if args.main is None:
        parser.error("name main's checkout with --main or HERMES_MAIN")
    directory = args.directory.resolve()
    if directory.exists():
        parser.error(f"{directory} exists: remove it first (one directory per command) or name another")
    directory.mkdir(parents=True)
    try:
        upstream(directory / "upstream.git")
    except subprocess.CalledProcessError as error:
        shutil.rmtree(directory)
        sys.exit(f"could not make upstream.git: {error.stderr}")
    install(directory, args.main.resolve())
    print(f"main install ready: {directory}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
