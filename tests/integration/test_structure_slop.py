"""The slop ratchet holds: no package gains an import inside a function, a module path in a string, a broad
`except` that swallows, an unowned thread or task, an environment read above the kernel, module-level mutable
state, a module `__getattr__`, a `TYPE_CHECKING = False`, a ruff finding, or (in tests) a wall-clock sleep, a
temporary directory nobody removes or a non-strict xfail, beyond `scripts/lint/slop_baseline.json`.

Drives `scripts/lint/slop.py` on the real tree, and on a small tree made here where each kind is planted once
and must be counted (a counter that missed one would let the ratchet pass anything), and where each declared
exception in a `slop.toml` is honoured.
"""

import importlib.util
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "lint" / "slop.py"


def _load():
    spec = importlib.util.spec_from_file_location("structure_slop", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["structure_slop"] = module
    spec.loader.exec_module(module)
    return module


slop = _load()

PLANTED = """\
import asyncio
import os
import threading
import time

TYPE_CHECKING = False
_CACHE = {}
HANDLER = "hermes.x.commands:main"
LAUNCHER, EVENT = "hermes.exe", "hermes.session.deleted"  # a file name and a wire event name: not modules


def __getattr__(name):
    raise AttributeError(name)


def late():
    import json
    import importlib
    return importlib.import_module("hermes.x.other"), json


def swallow():
    try:
        return 1
    except Exception:
        return None


def owned():
    try:
        return 1
    except Exception as error:
        raise RuntimeError("typed") from error


def spawn():
    threading.Thread(target=late).start()


async def tasks():
    asyncio.create_task(tasks())
    async with asyncio.TaskGroup() as group:
        group.create_task(tasks())


def env():
    return os.environ.get("HOME")


def remember(key, value):
    _CACHE[key] = value


def display(config, row):
    return config.get("display"), config.model_config.get("display"), row.get("display"), config.get("x_unknown")
"""

PLANTED_TEST = """\
import asyncio
import tempfile
import time

import pytest


@pytest.mark.xfail(reason="x", strict=False)
def test_x():
    time.sleep(0.1)
    tempfile.mkdtemp()


async def test_y():
    await asyncio.sleep(0)
    await asyncio.sleep(0.5)
"""


def _tree(root: Path) -> Path:
    for rel, text in {
        "src/hermes/x/__init__.py": "",
        "src/hermes/x/mod.py": PLANTED,
        "tests/property/test_x.py": PLANTED_TEST,
    }.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _config(**allow: tuple[str, ...]):
    return slop.Config(
        allow.get("lazy_seams", ()),
        allow.get("module_tables", ()),
        allow.get("broad_except", ()),
        allow.get("background", ()),
        allow.get("environ", ()),
        allow.get("config_reads", ()),
        allow.get("detached_entries", ()),
    )


def test_report_includes_every_measurement_in_its_own_column() -> None:
    sample = Counter({kind: i for i, kind in enumerate(slop.KINDS, start=1)})
    header, first, second, total = [line.split() for line in slop.table(
        {"alpha": sample, "beta": Counter(config_read=3)}
    ).splitlines()]
    assert len(set(header)) == len(header) == len(slop.KINDS) + 1
    index = header.index("cfg_read")
    assert first[index] == str(sample["config_read"])
    assert second[index] == "3"
    assert total[index] == str(sample["config_read"] + 3)
    assert [int(value) for value in first[1:]] == list(sample.values())


def test_the_tree_is_at_or_below_its_baseline() -> None:
    run = subprocess.run([sys.executable, str(SCRIPT), "--check"], capture_output=True, text=True, check=False)
    assert run.returncode == 0, run.stdout + run.stderr


def test_each_planted_kind_is_counted(tmp_path: Path) -> None:
    per_package, _ = slop.measure(_tree(tmp_path), _config(), with_ruff=False)
    assert per_package["hermes.x"] == Counter(
        {
            "late_import": 3,  # import json, import importlib, importlib.import_module(...)
            "module_string": 2,  # HANDLER and the import_module argument; not LAUNCHER or EVENT
            "broad_except": 1,  # swallow(); owned() re-raises
            "background": 2,  # the Thread and the bare create_task; the TaskGroup's task is owned
            "environ": 1,
            "config_read": 1,  # config.get("display"): a schema section; a column, a row, an unknown key are not
            "module_state": 2,  # _CACHE = {} and _CACHE[key] = value
            "module_getattr": 1,
            "type_checking_false": 1,
        }
    )
    assert per_package["tests.property"] == Counter({"test_sleep": 2, "test_tmp_leak": 1, "test_lax_xfail": 1})


def test_a_count_above_the_baseline_fails_and_one_at_it_passes(tmp_path: Path) -> None:
    per_package, _ = slop.measure(_tree(tmp_path), _config(), with_ruff=False)
    at = {p: dict(c) for p, c in per_package.items()}
    assert slop.over_baseline(per_package, at) == []
    below = {p: dict(c) for p, c in per_package.items()}
    below["hermes.x"]["broad_except"] = 0
    assert slop.over_baseline(per_package, below) == ["hermes.x: broad_except 1 > baseline 0"]


def test_declared_exceptions_are_honoured(tmp_path: Path) -> None:
    config = _config(
        lazy_seams=("hermes.x.mod:late",),
        module_tables=("hermes.x.*",),
        broad_except=("hermes.x.mod:swallow",),
        background=("hermes.x.mod",),
        environ=("hermes.x.mod:env",),
        config_reads=("hermes.x.mod:display",),
    )
    per_package, _ = slop.measure(_tree(tmp_path), config, with_ruff=False)
    counts = per_package["hermes.x"]
    assert (
        counts["late_import"],
        counts["module_string"],
        counts["broad_except"],
        counts["background"],
        counts["environ"],
        counts["config_read"],
    ) == (0, 0, 0, 0, 0, 0)


def test_ruff_findings_are_counted_per_package(tmp_path: Path) -> None:
    """The `ruff` kind runs the project's own ruff configuration (copied here) on the planted tree."""
    root = _tree(tmp_path)
    (root / "pyproject.toml").write_text((ROOT / "pyproject.toml").read_text(encoding="utf-8"), encoding="utf-8")
    (root / "src/hermes/x/unused.py").write_text("import os\n", encoding="utf-8")  # F401
    sites = [s for s in slop.ruff_sites(root) if s.path.name == "unused.py"]
    assert [s.what.split()[0] for s in sites] == ["F401"]


SPAWNS = """\
import sys

DECLARED = [sys.executable, "-I", "-m", "hermes.x.worker", "tick"]
UNDECLARED = (sys.executable, "-u", "-m", "hermes.x.other")
ELSEWHERE = "hermes.x.worker"
"""


def test_only_a_declared_detached_entry_after_dash_m_is_exempt(tmp_path: Path) -> None:
    """A spawned module is exempt only where it follows "-m" and `[detached_entries]` names it: an undeclared
    `-m` target and the declared name used anywhere else still count."""
    for rel, text in {"src/hermes/x/__init__.py": "", "src/hermes/x/worker.py": "", "src/hermes/x/other.py": "",
                      "src/hermes/x/spawn.py": SPAWNS}.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    undeclared, _ = slop.measure(tmp_path, _config(), with_ruff=False)
    declared, _ = slop.measure(tmp_path, _config(detached_entries=("hermes.x.worker",)), with_ruff=False)
    assert undeclared["hermes.x"]["module_string"] == 3
    assert declared["hermes.x"]["module_string"] == 2  # UNDECLARED's target and ELSEWHERE


def test_every_declared_detached_entry_runs_as_a_script() -> None:
    """`python -m <entry>` must run something: a package with `__main__.py` or a module with a `__main__` guard
    (a module without one imports, does nothing and exits 0, as the systemd fallback `-m hermes.cli.entry` did)."""
    entries = slop.load_config().detached_entries
    assert entries
    for entry in entries:
        base = ROOT / "src" / Path(*entry.split("."))
        if base.is_dir():
            assert (base / "__main__.py").is_file(), entry
        else:
            assert 'if __name__ == "__main__":' in base.with_suffix(".py").read_text(encoding="utf-8"), entry
