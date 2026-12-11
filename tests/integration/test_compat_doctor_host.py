"""`hermes doctor` on home shapes real homes have: a pinned `browser.executable_path`, the docker
terminal backend, `agent.disabled_toolsets` cutting an enabled toolset down. Synthetic homes with
invented values; the doctor runs as a process with PATH holding only stand-in programs, and leaves
the home and the user's directory exactly as they were."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

NEW = Path(sys.executable).parent / "hermes"
BASE = "model:\n  provider: custom\n  default: m\n  base_url: http://127.0.0.1:9/v1\nnetwork:\n  force_ipv4: true\n"


def _tree(root: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(root):
        found.update({os.path.join(dirpath, d): None for d in dirs})
        found.update({os.path.join(dirpath, f): Path(dirpath, f).read_bytes() for f in files})
    return found


def _program(path: Path, code: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\nexit {code}\n")
    path.chmod(0o755)
    return path


def _doctor(root: Path, config: str, **environ: str) -> tuple[list[str], subprocess.CompletedProcess[str]]:
    """The doctor's lines and the finished process. PATH is `<root>/bin` only, so no docker, git or
    browser of this machine leaks in."""
    home, user, bin_dir = root / "h", root / "u", root / "bin"
    for directory in (home, user, bin_dir):
        directory.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(BASE + config)
    keep = {k: v for k, v in os.environ.items()
            if not k.startswith(("HERMES_", "PYTHON", "TERMINAL_", "BROWSER_")) and "PROXY" not in k.upper()}
    env = {**keep, "HERMES_HOME": str(home), "HOME": str(user), "NO_COLOR": "1", "TERM": "dumb", "NO_PROXY": "*",
           "PATH": str(bin_dir), **environ}
    before = _tree(root)
    done = subprocess.run([str(NEW), "doctor"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120, check=False)
    assert done.returncode in (0, 1), done.stderr
    assert _tree(root) == before, "doctor changed the home or the user's directory"
    return done.stdout.splitlines(), done


def _section(lines: list[str], title: str) -> list[str]:
    start = lines.index(f"◆ {title}") + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("◆ ")), len(lines))
    return [line for line in lines[start:end] if line.strip()]


def _issues(lines: list[str]) -> list[str]:
    return [line.split(". ", 1)[1] for line in lines if line[:5].strip().rstrip(".").isdigit() and ". " in line]


def test_a_pinned_browser_on_this_machine_is_the_chromium_row(tmp_path: Path) -> None:
    browser = _program(tmp_path / "opt" / "Some Browser" / "browser", 0)
    lines, _ = _doctor(tmp_path, f"browser:\n  engine: auto\n  executable_path: '{browser}'\n")
    assert f"  ✓ Chromium ({browser})" in _section(lines, "External Tools")


def test_a_pinned_browser_named_on_path_is_found_there(tmp_path: Path) -> None:
    browser = _program(tmp_path / "bin" / "my-browser", 0)
    lines, _ = _doctor(tmp_path, "browser:\n  executable_path: my-browser\n")
    assert f"  ✓ Chromium ({browser})" in _section(lines, "External Tools")


def test_a_pin_missing_from_this_machine_is_named_not_shown_as_found(tmp_path: Path) -> None:
    pin = tmp_path / "Applications" / "Gone.app" / "gone"
    lines, _ = _doctor(tmp_path, f"browser:\n  executable_path: '{pin}'\n")
    tools = _section(lines, "External Tools")
    assert tools[-2:] == ["  ⚠ Chromium not installed (browser_exec cannot start a local browser)",
                          f"    → browser.executable_path is set to {pin}, which is not a browser on this machine: "
                          "fix the path, or clear it to use Hermes's Chromium."]


def test_a_missing_pin_under_a_cloud_browser_is_not_needed(tmp_path: Path) -> None:
    pin = tmp_path / "nowhere" / "browser"
    lines, _ = _doctor(tmp_path, f"browser:\n  cloud_provider: invented-cloud\n  executable_path: '{pin}'\n")
    assert _section(lines, "External Tools")[-1] == (
        "    → Chromium not installed (not needed: cloud provider invented-cloud is selected)")
