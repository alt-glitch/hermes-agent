"""`hermes memory status` on homes shaped like long-lived real ones: built-in memory only (with its
switches and the CLI's toolsets), or an external provider this build does not load. Run through the
real `hermes`; nothing is written.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERMES = Path(sys.executable).parent / "hermes"


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def status(tmp_path: Path, config: str) -> tuple[subprocess.CompletedProcess[str], Path]:
    root = tmp_path / "h"
    root.mkdir(exist_ok=True)
    (root / "config.yaml").write_text("_config_version: 57\n" + config)
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(root), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
    done = subprocess.run([str(HERMES), "memory", "status"], env=env, capture_output=True, text=True, timeout=60,
                          check=False)
    return done, root


def marks(stdout: str) -> list[str]:
    return [line.split(":", 1)[1].strip() for line in stdout.splitlines() if line.startswith("    ")]


def test_memory_status_built_in_only_reads_as_main_and_writes_nothing(tmp_path: Path) -> None:
    root = tmp_path / "h"
    root.mkdir()
    (root / "memories").mkdir()
    (root / "memories" / "MEMORY.md").write_text("an invented note\n")
    (root / "config.yaml").write_text("_config_version: 57\n")
    before = files(root)
    done, _ = status(tmp_path, "")
    assert done.returncode == 0, done.stderr
    assert done.stdout == ("\nMemory status\n" + "─" * 40 + "\n  Built-in (MEMORY.md / USER.md):\n"
                           "    Memory injection:   enabled ✓\n    User profile:       enabled ✓\n"
                           "    Memory tool:        enabled ✓\n  Provider:  (none — built-in only)\n\n")
    assert files(root) == before


def test_memory_tool_follows_the_cli_toolsets_and_the_store_switches(tmp_path: Path) -> None:
    done, _ = status(tmp_path, "platform_toolsets:\n  cli: [terminal, web]\n")
    assert marks(done.stdout) == ["enabled ✓", "enabled ✓", "disabled ✗"]
    done, _ = status(tmp_path, "memory:\n  memory_enabled: false\n")
    assert marks(done.stdout) == ["disabled ✗", "enabled ✓", "enabled ✓"]
    done, _ = status(tmp_path, "memory:\n  memory_enabled: false\n  user_profile_enabled: false\n")
    assert marks(done.stdout) == ["disabled ✗", "disabled ✗", "disabled ✗"]


def test_a_switch_written_as_a_word_reads_as_the_runtime_reads_it(tmp_path: Path) -> None:
    """`user_profile_enabled: "no"` turns the user store off at runtime; main's status line printed
    it as enabled (a truthy string) while its own memory-tool line counted it off."""
    done, _ = status(tmp_path, "memory:\n  memory_enabled: false\n  user_profile_enabled: 'no'\n")
    assert marks(done.stdout) == ["disabled ✗", "disabled ✗", "disabled ✗"]


def test_an_external_provider_is_refused_before_any_output(tmp_path: Path) -> None:
    done, root = status(tmp_path, "memory:\n  provider: invented-provider\n")
    assert (done.returncode, done.stdout) == (69, "")
    assert "external memory provider" in done.stderr
    (root / "config.yaml").write_text("_config_version: 57\n")
    plugin = root / "plugins" / "invented-memory"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text("def register(ctx):\n    ctx.register_memory_provider(object())\n")
    done, _ = status(tmp_path, "")
    assert (done.returncode, done.stdout) == (69, "")
