"""The type ratchet: no package gains an `Any`, a `dict[str, Any]`, a `cast`, an ignore, a bare id, path,
time or size parameter, or a bag of optional fields beyond `scripts/lint/py_types_baseline.json`.

The counts only go down: a change that needs one more `Any` in a package removes one elsewhere in it, and
`python3 scripts/lint/py_types.py --ratchet` lowers the baseline after a clean-up.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "lint" / "py_types.py"


def test_no_package_goes_above_its_baseline() -> None:
    run = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stdout + run.stderr


def test_the_script_counts_what_it_says(tmp_path: Path) -> None:
    """The counter itself, on a file written for it (a broken counter would let the ratchet pass anything)."""
    sample = tmp_path / "sample.py"
    sample.write_text(
        "from typing import Any, Mapping, NewType, cast\n"
        "from hermes.core.ids import SessionId\n"
        "s = SessionId('x')\n"
        "from dataclasses import dataclass\n"
        "Id = NewType('Id', str)\n"
        "def f(session_id: str, cwd: str, timeout: float, max_bytes: int, x: Any) -> dict[str, Any]:\n"
        "    y: Mapping[str, Any] = cast(dict, x)  # type: ignore[assignment]\n"
        "    return {'a': y}\n"
        "@dataclass\n"
        "class Bag:\n"
        "    a: int | None\n"
        "    b: str | None\n"
        "    c: float | None = None\n",
        encoding="utf-8",
    )
    probe = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); import py_types; from pathlib import Path;"
        " c, _ = py_types.count_file(Path(sys.argv[2])); print(json.dumps(dict(c)))"
    )
    out = subprocess.run([sys.executable, "-c", probe, str(SCRIPT.parent), str(sample)], capture_output=True,
                         text=True, check=True)
    counts = json.loads(out.stdout)
    assert counts == {"newtype": 1, "bare_id": 1, "bare_path": 1, "bare_time": 1, "bare_size": 1, "any": 3,
                      "any_map": 2, "cast": 1, "ignore": 1, "optional_bag": 1, "brand_call": 1}
