"""`hermes memory setup|off|reset` (and the bare group) through the real `hermes` on real files: `off`
changes `memory.provider` and no other byte of config.yaml; `reset` erases only after a typed `yes`;
`setup` names provider plugins this build cannot load and changes nothing.
"""

import subprocess
import sys
from pathlib import Path

HERMES = Path(sys.executable).parent / "hermes"
CONFIG = """_config_version: 57
# my comment stays
model:
  default: some/model
memory:
  memory_enabled: true
  provider: honcho   # chosen in 2026
  honcho:
    workspace: w
"""


def hermes(tmp_path: Path, *argv: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
    return subprocess.run([str(HERMES), "memory", *argv], env=env, input=stdin, capture_output=True, text=True,
                          timeout=60, check=False)


def home(tmp_path: Path) -> Path:
    root = tmp_path / "h"
    (root / "memories").mkdir(parents=True)
    (root / "config.yaml").write_text(CONFIG)
    (root / "memories" / "MEMORY.md").write_text("note\n")
    (root / "memories" / "USER.md").write_text("user facts\n")
    return root


def test_off_changes_only_the_provider(tmp_path: Path) -> None:
    root = home(tmp_path)
    done = hermes(tmp_path, "off")
    assert (done.returncode, done.stdout) == (0, "\n  ✓ Memory provider: built-in only\n  Saved to config.yaml\n\n")
    assert (root / "config.yaml").read_text() == CONFIG.replace("provider: honcho", "provider: ''")
    assert "Provider:  (none — built-in only)" in hermes(tmp_path).stdout  # the bare group is `status`


def test_reset_asks_and_erases_only_what_was_chosen(tmp_path: Path) -> None:
    root = home(tmp_path)
    asked = hermes(tmp_path, "reset", stdin="no\n")
    assert asked.stdout == ("\n  This will permanently erase the following memory files:\n"
                            "    ◆ MEMORY.md (agent notes) — 5 bytes\n    ◆ USER.md (user profile) — 11 bytes\n\n"
                            "  Type 'yes' to confirm:   Cancelled.\n\n")
    assert hermes(tmp_path, "reset").stdout.endswith("Type 'yes' to confirm: \n  Cancelled.\n\n")  # end of input
    assert (root / "memories" / "MEMORY.md").exists()
    done = hermes(tmp_path, "reset", "--target", "user", stdin="YES\n")
    assert "  ✓ Deleted USER.md (user profile)\n" in done.stdout
    assert done.stdout.endswith("  Files were in: ~/h/memories/\n\n")
    assert sorted(p.name for p in (root / "memories").iterdir()) == ["MEMORY.md"]
    assert hermes(tmp_path, "reset", "--target", "user", "-y").stdout == (
        "\n  Nothing to reset — no memory files found in ~/h/memories/\n\n")
    hermes(tmp_path, "reset", "-y")
    assert list((root / "memories").iterdir()) == []


def test_setup_reports_and_changes_nothing(tmp_path: Path) -> None:
    root = home(tmp_path)
    none = hermes(tmp_path, "setup")
    assert (none.returncode, none.stdout) == (0, "\n  No memory provider plugins detected.\n  Install one from the "
                                              "plugin catalog (e.g. `hermes plugins install byterover`; `hermes plugins "
                                              "browse` lists them) and try again.\n\n")
    missing = hermes(tmp_path, "setup", "no-such-provider")
    assert missing.stdout == ("\n  Memory provider 'no-such-provider' not found.\n"
                              "  Run 'hermes memory setup' to see available providers.\n\n")
    plugin = root / "plugins" / "acme"
    plugin.mkdir(parents=True)
    (plugin / "__init__.py").write_text("class AcmeMemoryProvider(MemoryProvider): ...\n")
    found = hermes(tmp_path, "setup", "acme")
    assert found.returncode == 1
    assert "Memory provider 'acme' is installed, but this build cannot set it up." in found.stdout
    left_out = hermes(tmp_path, "setup", "honcho")  # operator, 2026-12-13: external providers left out of v1.0
    assert left_out.returncode == 1
    assert "The Honcho memory provider is not available in this version of Hermes" in left_out.stdout
    assert hermes(tmp_path, "setup").returncode == 0  # nothing failed, nothing changed (main's closed picker)
    assert (root / "config.yaml").read_text() == CONFIG


def test_off_leaves_a_file_that_names_no_provider_alone(tmp_path: Path) -> None:
    """`main`'s save writes the default '' only at a path the file already has."""
    root = home(tmp_path)
    text = "model:\n  default: some/model\n"
    (root / "config.yaml").write_text(text)
    assert hermes(tmp_path, "off").returncode == 0
    assert (root / "config.yaml").read_text() == text
