"""The type ratchet: no package gains an `Any`, a `dict[str, Any]`, a `cast`, an ignore, a bare id, path,
time or size parameter, or a bag of optional fields beyond `scripts/lint/py_types_baseline.json`.

The counts only go down: a change that needs one more `Any` in a package removes one elsewhere in it, and
`python3 scripts/lint/py_types.py --ratchet` lowers the baseline after a clean-up.
"""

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


def _py_types():
    import importlib.util

    spec = importlib.util.spec_from_file_location("py_types_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


BAGS = (
    "from dataclasses import dataclass\n"
    "@dataclass\n"
    "class UpdateThing:\n"
    "    id: str\n"
    "    name: str | None = None\n"
    "    icon: str | None = None\n"
    "    color: str | None = None\n"
    "@dataclass\n"
    "class Attempt:\n"
    "    ended_at: float | None\n"
    "    error: str | None\n"
    "    outcome: str | None\n"
)


def test_only_a_declared_patch_type_is_not_counted_as_a_bag(tmp_path: Path) -> None:
    """`[patch_types]` names a class by module and name: that class is skipped, a bag beside it still counts,
    and the same class name in another module still counts."""
    py_types = _py_types()
    sample = tmp_path / "bags.py"
    sample.write_text(BAGS, encoding="utf-8")
    assert py_types.module_of(py_types.ROOTS[0] / "hermes" / "x" / "bags.py") == "hermes.x.bags"
    assert py_types.module_of(sample) == ""

    def bags(declared: set[str], module: str | None = "hermes.x.bags") -> int:
        return py_types.count_file(sample, patch_types=frozenset(declared), module=module)[0]["optional_bag"]

    assert bags(set()) == 2
    assert bags({"hermes.x.bags:UpdateThing"}) == 1  # Attempt still counts
    assert bags({"hermes.other:UpdateThing"}) == 2  # the same class name in another module
    assert bags({"hermes.x.bags:UpdateThing"}, module=None) == 2  # outside the tree: never by the bare name


def test_every_declared_patch_type_has_a_reason_and_still_exists() -> None:
    py_types = _py_types()
    assert py_types.PATCH_TYPES, "the [patch_types] table is empty or missing"
    assert py_types.patch_type_problems() == []
    stale = {**py_types.PATCH_TYPES, "hermes.rpc.methods:NoSuchRequest": "gone"}
    assert py_types.patch_type_problems(stale) == [
        "py_types.toml: patch type hermes.rpc.methods:NoSuchRequest names no dataclass with three or more optional "
        "fields"]
    first = next(iter(py_types.PATCH_TYPES))
    assert py_types.patch_type_problems({first: " "}) == [f"py_types.toml: patch type {first} has no reason"]
