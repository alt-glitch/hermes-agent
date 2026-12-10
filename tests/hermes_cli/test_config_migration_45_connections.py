"""Migration 44→45 through ``migrate_config``: a saved ``platform_toolsets`` list gains the
``connections`` toolset, and the pass ends at the current schema version."""

import os
from unittest.mock import patch

import hermes_yaml as yaml


def test_full_migration_stamps_the_current_version(tmp_path):
    """A pre-45 config that takes this step ends at DEFAULT_CONFIG's version, never one short."""
    from hermes_cli.config import migrate_config
    from hermes_cli.config_defaults import DEFAULT_CONFIG

    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump({"_config_version": 42, "platform_toolsets": {"cli": ["file", "terminal"]}}),
        encoding="utf-8")
    with patch.dict(os.environ, {"HERMES_HOME": str(tmp_path)}):
        migrate_config(interactive=False, quiet=True)
    raw = yaml.safe_load((tmp_path / "config.yaml").read_text(encoding="utf-8"))

    assert "connections" in raw["platform_toolsets"]["cli"]
    assert raw["_config_version"] == DEFAULT_CONFIG["_config_version"]
