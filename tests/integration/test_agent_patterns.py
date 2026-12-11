"""The agent package's text patterns stay on declared boundaries, and their count only goes down
(`scripts/lint/patterns.py`, `patterns.toml`)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_patterns_only_on_declared_boundaries() -> None:
    run = subprocess.run([sys.executable, str(ROOT / "scripts/lint/patterns.py")], capture_output=True, text=True,
                         check=False)
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_check_refuses_an_undeclared_module_and_a_grown_count() -> None:
    sys.path.insert(0, str(ROOT / "scripts/lint"))
    import patterns

    assert patterns.problems({}, {"src/hermes/agent/x.py": 1}) == [
        "src/hermes/agent/x.py: imports re (1 uses) on no declared boundary"]
    grown = patterns.problems({"m.py": {"count": 1}}, {"m.py": 2})
    shrunk = patterns.problems({"m.py": {"count": 2}}, {"m.py": 1})
    gone = patterns.problems({"m.py": {"count": 2}}, {})
    assert "a new pattern" in grown[0] and "lower the declaration" in shrunk[0] and "remove the entry" in gone[0]
