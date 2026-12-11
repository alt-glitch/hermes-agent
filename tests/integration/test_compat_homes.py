"""Shapes found in long-lived real homes, rebuilt synthetically, each run through the real `hermes`.

Every case here is a home shape that made a display command refuse or misbehave on a copy of a real
home (`scripts/compat/homes.py`). The homes themselves are private, so each test builds the same
shape with invented values: the same stale file, the same legacy key, the same machine state.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERMES = Path(sys.executable).parent / "hermes"
HOLD = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)
fcntl.flock(fd, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.read()
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def hermes(tmp_path: Path, *argv: str, home: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(home or tmp_path / "h"), "PATH": "/usr/bin:/bin",
           "NO_COLOR": "1"}
    return subprocess.run([str(HERMES), *argv], env=env, capture_output=True, text=True, timeout=60, check=False)


def two_profiles(tmp_path: Path) -> Path:
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\n")
    write(root / "profiles" / "work" / "config.yaml", "model: m-work\n")
    return root


def test_profile_list_ignores_a_live_host_gateway_launched_from_another_root(tmp_path: Path) -> None:
    """A machine runs a gateway for another Hermes root (a test home, a second tenant): its host record
    is per OS user, so every root sees it. It names no owner of this root's profiles (main 304cf75bbd),
    so the list is printed, with both gateways stopped."""
    two_profiles(tmp_path)
    locks = tmp_path / "u" / ".local" / "state" / "hermes" / "gateway-locks"
    locks.mkdir(parents=True)
    holder = subprocess.Popen([sys.executable, "-c", HOLD, str(locks / "host-gateway.lock")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline() == "held\n"
        record = {"role": "gateway", "home": str(tmp_path / "elsewhere"), "pid": holder.pid,
                  "createTime": time.time(), "startTime": 1, "bootEpoch": "", "protocolVersion": 1,
                  "profiles": ["default"]}
        write(locks / "host-gateway.json", json.dumps(record))
        os.chmod(locks / "host-gateway.json", 0o600)
        done = hermes(tmp_path, "profile", "list")
    finally:
        holder.communicate("")
    assert done.returncode == 0, done.stderr
    rows = [line.split() for line in done.stdout.splitlines() if "m-" in line]
    assert [row[-4:-2] for row in rows] == [["m-default", "stopped"], ["m-work", "stopped"]]


def test_profile_list_warns_of_a_shared_bot_beside_old_plugins(tmp_path: Path) -> None:
    """Both profiles hold the same bot token and both have a `plugins/` written for main's old plugin
    contract. This build does not load those, and plugin API 1 declares no platforms, so no plugin can
    make the token shareable: the collision warning is printed, and nothing is written."""
    root = two_profiles(tmp_path)
    for home in (root, root / "profiles" / "work"):
        write(home / ".env", "DISCORD_BOT_TOKEN=invented-token\n")
        write(home / "plugins" / "old-style" / "plugin.yaml", "name: old-style\n")
        write(home / "plugins" / "old-style" / "__init__.py", "def register(ctx):\n    pass\n")
    before = files(tmp_path)
    done = hermes(tmp_path, "profile", "list")
    assert done.returncode == 0, done.stderr
    assert "⚠ Profile 'work' shares its discord credential with default" in done.stdout
    assert files(tmp_path) == before
