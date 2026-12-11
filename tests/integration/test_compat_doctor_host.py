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


DOCKER_BACKEND = "terminal:\n  backend: docker\n"


def test_the_docker_backend_asks_the_runtime_and_says_it_answers(tmp_path: Path) -> None:
    _program(tmp_path / "bin" / "docker", 0)
    lines, _ = _doctor(tmp_path, DOCKER_BACKEND)
    assert "  ✓ Docker (daemon running)" in _section(lines, "External Tools")


def test_a_docker_daemon_that_does_not_answer_fails_with_its_remedy(tmp_path: Path) -> None:
    _program(tmp_path / "bin" / "docker", 1)
    lines, done = _doctor(tmp_path, DOCKER_BACKEND)
    assert "  ✗ Docker daemon not running (needed for the 'docker' terminal backend)" in (
        _section(lines, "External Tools"))
    assert "Start Docker and retry, or run `hermes setup terminal` to switch backend." in _issues(lines)
    assert done.returncode == 1


def test_podman_named_by_the_override_is_reported_as_podman(tmp_path: Path) -> None:
    podman = _program(tmp_path / "elsewhere" / "podman", 1)
    lines, _ = _doctor(tmp_path, DOCKER_BACKEND, HERMES_DOCKER_BINARY=str(podman))
    assert "  ✗ Podman not reachable (needed for the 'docker' terminal backend)" in _section(lines, "External Tools")
    assert "Run `podman machine start` and retry, or run `hermes setup terminal` to switch backend." in _issues(lines)


def test_no_runtime_for_the_docker_backend_fails(tmp_path: Path) -> None:
    lines, _ = _doctor(tmp_path, DOCKER_BACKEND)
    assert "  ✗ Docker or Podman not installed (needed for the 'docker' terminal backend)" in (
        _section(lines, "External Tools"))
    assert "Install Docker or Podman, or run `hermes setup terminal` to switch backend." in _issues(lines)


def test_the_file_backend_beats_the_variable_and_local_keeps_docker_optional(tmp_path: Path) -> None:
    _program(tmp_path / "bin" / "docker", 1)
    lines, _ = _doctor(tmp_path, "terminal:\n  backend: local\n", TERMINAL_ENV="docker")
    assert "  ✓ Docker (optional)" in _section(lines, "External Tools")


def test_a_toolset_cut_down_by_disabled_toolsets_is_named_with_its_remedy(tmp_path: Path) -> None:
    lines, _ = _doctor(tmp_path, "agent:\n  disabled_toolsets: [search]\n")
    assert ("  ⚠ web (partly disabled) (web_search removed by agent.disabled_toolsets: search)"
            in _section(lines, "Tool Availability"))
    assert "web: Run `hermes tools enable web` to restore web_search" in _issues(lines)


def test_whole_toolsets_disabled_add_no_partly_disabled_rows(tmp_path: Path) -> None:
    lines, _ = _doctor(tmp_path, "agent:\n  disabled_toolsets: [todo, memory]\n")
    rows = _section(lines, "Tool Availability")
    assert rows and not [row for row in rows if "partly disabled" in row]


def test_web_rows_name_the_vendor_the_web_tools_would_call(tmp_path: Path) -> None:
    """The managed selection serves search from Perplexity and extract from Firecrawl (the web tools'
    ladder); main's doctor named Firecrawl for both."""
    lines, _ = _doctor(tmp_path, "web:\n  backend: firecrawl\n  use_gateway: true\n")
    rows = _section(lines, "Tool Availability")
    assert [r for r in rows if " web " in r] == ["  ✓ web search (perplexity)", "  ✓ web extract (firecrawl)"]


def test_web_rows_follow_a_vendor_key(tmp_path: Path) -> None:
    lines, _ = _doctor(tmp_path, "", TAVILY_API_KEY="invented")
    rows = _section(lines, "Tool Availability")
    assert [r for r in rows if " web " in r] == ["  ✓ web search (tavily)", "  ✓ web extract (tavily)"]


def test_an_openrouter_key_not_of_its_shape_is_not_configured(tmp_path: Path) -> None:
    lines, _ = _doctor(tmp_path, "", OPENROUTER_API_KEY="REDACTED-invented-value")
    assert "  ⚠ OpenRouter API (not configured)" in "\n".join(_section(lines, "API Connectivity")).replace("\r", "\n")
