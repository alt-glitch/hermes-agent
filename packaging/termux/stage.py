"""Stage the Android package under its fixed on-device prefix, without installing it."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

PREFIX = Path("/data/data/com.termux/files/usr")
TAG = re.compile(r"(?:(canary|commit)\.(20[0-9]{6}T[0-9]{6}Z)-)?v((?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]*)){2})")


def version(repo: Path, commit: str, explicit: str) -> str:
    if explicit:
        if not re.fullmatch(r"[0-9][0-9a-zA-Z:.+~-]*", explicit):
            raise ValueError("invalid package version")
        return explicit

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              check=True, timeout=30).stdout.strip()

    for tag in git("tag", "--points-at", commit, "--sort=-version:refname").splitlines():
        if match := TAG.fullmatch(tag):
            kind, timestamp, release = match.groups()
            # In Debian version order the canary sorts below the corresponding stable release.
            return f"{release}~{kind}.{timestamp}-1" if kind else f"{release}-1"
    day = git("log", "-1", "--format=%cd", "--date=format:%Y%m%d", commit)
    return f"0~git{day}.{git('rev-parse', '--short', commit)}"


def stage(work: Path, repo: Path, commit: str, explicit: str) -> str:
    payload = work / "payload"
    manifest = json.loads((payload / "manifest.json").read_bytes())
    launcher = payload / "bin/hermes"
    if (manifest["commit"] != commit or manifest["target"] != "linux-arm64-bionic"
            or manifest["runtime"]["commands"]["hermes"] != "bin/hermes" or not launcher.is_file()
            or launcher.resolve() != payload.resolve() / "bin/hermes" or not os.access(launcher, os.X_OK)):
        raise ValueError("unexpected payload revision, target or launcher")
    release = version(repo, commit, explicit)
    root = work / "root"
    prefix = root / PREFIX.relative_to("/")
    for folder in (prefix / "bin", prefix / "lib", root / "DEBIAN"):
        folder.mkdir(parents=True)
    with (payload / ".install_method").open("x") as marker:
        marker.write("apt\n")
    payload.rename(prefix / "lib/hermes-agent")
    # The ordinary POSIX launcher uses /bin/sh. Android supplies sh inside the Termux prefix.
    script = prefix / "bin/hermes"
    script.write_text(f'#!{PREFIX}/bin/sh\nexec {PREFIX}/bin/sh {PREFIX}/lib/hermes-agent/bin/hermes "$@"\n')
    script.chmod(0o755)
    (root / "DEBIAN/control").write_text(f"""Package: hermes-agent
Version: {release}
Architecture: aarch64
Maintainer: Nous Research <noreply@nousresearch.com>
Homepage: https://hermes-agent.nousresearch.com
Description: Hermes Agent, the self-improving AI agent (self-contained: Python, Node and venv inside)
""")
    return release


if __name__ == "__main__":
    try:
        print(stage(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        sys.exit(f"build-deb.sh: {error}")
