"""A release must carry every shipped port, including the executable Tern module and schema files."""

import tomllib
from pathlib import Path

import pytest

from hermes.agent import SessionOptions
from hermes.agent.setup import limits
from hermes.core.config.store import Config
from hermes.plugins.resources import release_root


def test_wheel_data_preserves_port_paths() -> None:
    checkout = Path(__file__).resolve().parents[2]
    data = tomllib.loads((checkout / "pyproject.toml").read_text())["tool"]["setuptools"]["data-files"]
    files = {Path(folder) / file.name: file for folder, patterns in data.items()
             for pattern in patterns for file in checkout.glob(pattern) if file.is_file()}
    assert release_root() == checkout
    manifests = [*(checkout / "plugins").glob("*/plugin.toml"), *(checkout / "plugins").glob("bundled/*/plugin.toml")]
    assert {m.parent.name for m in manifests} >= {"spotify", "disk-cleanup", "security-guidance"}
    for manifest in manifests:
        for entry in manifest.parent.rglob("*"):
            if not entry.is_file() or entry.suffix not in {".py", ".js", ".json", ".toml", ".md"}:
                continue
            if "__pycache__" in entry.parts or ".ruff_cache" in entry.parts:
                continue
            assert files[Path("share/hermes-agent") / entry.relative_to(checkout)] == entry
    assert Path("share/hermes-agent/plugins/hermes-tern/frontend/dist/entry.js") in files
    assert Path("share/hermes-agent/plugin-catalog/removed.yaml") in files


@pytest.mark.parametrize("lib", ["", "Lib/site-packages", "lib/python3.14/site-packages"])
def test_wheel_uses_data_from_the_installed_environment(tmp_path: Path, lib: str) -> None:
    root = tmp_path / "share" / "hermes-agent"
    (root / "plugins").mkdir(parents=True)
    assert release_root(tmp_path / lib / "hermes/plugins/resources.py") == root


def test_launch_limit_takes_precedence_for_this_session_only() -> None:
    profile = Config({"agent": {"max_turns": 30}})
    assert limits(profile, SessionOptions(max_turns=3)).max_iterations == 3
    assert limits(profile, SessionOptions(max_turns=0)).max_iterations is None
    assert limits(profile, SessionOptions()).max_iterations == 30
