"""The package boundaries hold: no import past another package's `__all__`, none up the layers.

Drives `scripts/lint/boundaries.py` on the real tree (its baseline only shrinks) and on small trees made
here, where a reach-in and an upward import are added on purpose and must be reported.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


boundaries = _load("structure_boundaries", ROOT / "scripts/lint/boundaries.py")


def test_the_tree_has_no_violation_outside_the_baseline_and_no_stale_line() -> None:
    new, stale = boundaries.check(ROOT)
    assert [v.key for v in new] == [], "a new reach-in or upward import: import through the package's __all__"
    assert stale == [], "fixed violations: delete these lines from scripts/lint/boundaries-baseline.txt"


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _config():
    return boundaries.Config(
        layers={"hermes.core": 0, "hermes.agent": 3, "hermes.tools": 2},
        sideways=frozenset(),
        owners={},
        standalone=frozenset(),
    )


BASE = {
    "src/hermes/__init__.py": '"""Hermes."""\n',
    "src/hermes/core/__init__.py": '"""Kernel."""\n\n__all__ = ["home", "Home"]\n\nclass Home: ...\n',
    "src/hermes/core/home.py": "WHERE = 1\n_SECRET = 2\n",
    "src/hermes/core/locks.py": "HELD = 1\n",
    "src/hermes/tools/__init__.py": '"""Tools."""\n\n__all__ = ["registry"]\n',
    "src/hermes/tools/registry/__init__.py": "TABLE = {}\n",
    "src/hermes/tools/runner.py": "RUN = 1\n",
    "src/hermes/agent/__init__.py": '"""Agent."""\n',
}


def test_imports_through_the_surface_pass(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "src/hermes/agent/turn.py": (
                "from hermes.core import Home, home\nfrom hermes.core.home import WHERE\n"
                "import hermes.tools.registry\nHANDLER = 'hermes.tools.registry:TABLE'\n"
            ),
        },
    )
    assert boundaries.violations(root, _config()) == []


def test_a_reach_in_is_reported(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "src/hermes/agent/turn.py": (
                "from hermes.core.locks import HELD\nfrom hermes.core.home import _SECRET\n"
                "HANDLER = 'hermes.tools.runner:RUN'\n"
            ),
        },
    )
    found = {v.key for v in boundaries.violations(root, _config())}
    assert found == {
        "private hermes.agent.turn -> hermes.core.locks",
        "private hermes.agent.turn -> hermes.core.home",
        "private hermes.agent.turn -> hermes.tools.runner",
    }


def test_an_upward_import_is_reported_and_a_launch_is_not(tmp_path: Path) -> None:
    root = _tree(
        tmp_path,
        {
            **BASE,
            "src/hermes/core/clock.py": (
                "def later():\n    from hermes.tools import registry\n    return registry\n\n"
                "ARGV = ['python', '-m', 'hermes.agent']\n"
            ),
        },
    )
    assert {v.key for v in boundaries.violations(root, _config())} == {
        "layer hermes.core.clock -> hermes.tools.registry"
    }


def test_the_baseline_only_shrinks(tmp_path: Path) -> None:
    root = _tree(tmp_path, {**BASE, "src/hermes/agent/turn.py": "from hermes.core.locks import HELD\n"})
    baseline = tmp_path / "baseline.txt"
    baseline.write_text(
        "private hermes.agent.turn -> hermes.core.locks  # agent\n"
        "private hermes.agent.gone -> hermes.core.locks  # agent\n"
    )
    new, stale = (
        lambda found, allowed: (
            [v for v in found if v.key not in allowed],
            [k for k in allowed if k not in {v.key for v in found}],
        )
    )(boundaries.violations(root, _config()), boundaries.read_baseline(baseline))
    assert new == [] and stale == ["private hermes.agent.gone -> hermes.core.locks"]


def test_a_package_beside_several_layers_imports_up_to_its_reach(tmp_path: Path) -> None:
    files = {
        **BASE,
        "src/hermes/plugins/__init__.py": '"""Plugins."""\n\n__all__ = ["host"]\n',
        "src/hermes/plugins/host.py": "from hermes.agent import turn\nfrom hermes.gateway import serve\n",
        "src/hermes/agent/turn.py": "from hermes.plugins import host\n",
        "src/hermes/gateway/__init__.py": '"""Gateway."""\n\n__all__ = ["serve"]\n',
        "src/hermes/gateway/serve.py": "RUN = 1\n",
    }
    root = _tree(tmp_path, files)
    config = boundaries.Config(
        layers={"hermes.core": 0, "hermes.tools": 2, "hermes.plugins": 2, "hermes.agent": 3, "hermes.gateway": 4},
        sideways=frozenset(),
        owners={},
        standalone=frozenset(),
        reaches={"hermes.plugins": 3},
    )
    assert {v.key for v in boundaries.violations(root, config)} == {
        "layer hermes.plugins.host -> hermes.gateway.serve",
        "private hermes.plugins.host -> hermes.agent.turn",
    }
