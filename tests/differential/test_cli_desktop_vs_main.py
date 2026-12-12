"""Desktop launch comparisons use an isolated checkout and a child that records the handoff."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.test_cli_desktop import environment, invoke, setup

pytestmark = [requires_main, pytest.mark.platforms("posix"),
              pytest.mark.skipif(sys.platform != "linux", reason="Linux desktop startup")]
_BASELINE = """import os, sys
from pathlib import Path
from hermes_cli import main as cli
cli.PROJECT_ROOT = Path(os.environ["CHECKOUT"])
sys.exit(cli.main())
"""


def _main(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = environment(root)
    env["PATH"] += ":/usr/bin:/bin"
    env.update(BENCH_HOME=str(root / "profile"), BENCH_CWD=str(root))
    return subprocess.run([str(launcher()), str(venv() / "bin/python"), "-c", _BASELINE, *args],
                          input="", env=env, text=True, timeout=45, capture_output=True)


@pytest.mark.parametrize("args", [
    ["desktop", "--skip-build", "--source", "--build-only"],
    ["gui", "--setup-tcc-identity"],
    ["desktop", "--install-apparmor-profile"],
    ["desktop", "--skip-build", "--source", "--cwd", "project", "--hermes-root", "override", "--fake-boot",
     "--ignore-existing", "--local", "--close-preview"],
    ["--profile", "work", "gui", "--skip-build", "--source"],
])
def test_launch(tmp_path: Path, args: list[str]) -> None:
    setup(tmp_path)
    (tmp_path / "profile/profiles/work").mkdir(parents=True)
    # Keep the launcher comparison independent of XDG menu registration.
    entry = tmp_path / "user/share/applications/com.nousresearch.hermes.desktop"
    entry.parent.mkdir(parents=True)
    entry.write_text("[Desktop Entry]\nName=Personal launch settings\n")
    for directory in ("profile", "profile/profiles/work"):
        (tmp_path / directory / "config.yaml").write_text(
            "_config_version: 57\ndesktop:\n  manage_launcher_entry: false\n")
    (tmp_path / "profile/active_profile").write_text("work")
    child = tmp_path / "child.json"
    baseline = _main(tmp_path, *args)
    recorded = json.loads(child.read_text()) if child.exists() else None
    child.unlink(missing_ok=True)
    ours = invoke(tmp_path, *args)
    assert ours.returncode == baseline.returncode, (baseline.stdout, baseline.stderr, ours.stdout, ours.stderr)
    if "--source" in args:
        # Main reports "installed" even for a pre-existing, unmanaged XDG entry.
        # This launcher leaves that file alone and makes no installation claim.
        first, rest = ours.stdout.split("\n", 1)
        assert first.startswith("→ Skipping desktop source build")
        assert baseline.stdout == f"{first}\n✓ Desktop launcher entry installed: {entry}\n{rest}"
    else:
        assert ours.stdout == baseline.stdout
    assert entry.read_text() == "[Desktop Entry]\nName=Personal launch settings\n"
    if "--source" in args and "--build-only" not in args:
        assert recorded is not None
        assert recorded == json.loads(child.read_text())
    else:
        assert recorded is None and not child.exists()
