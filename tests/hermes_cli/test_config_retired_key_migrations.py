"""Config migrations that retire obsolete keys, whatever the stamp, and a newer build's stamp, through
``migrate_config``."""

from tools.mcp.models import get_runtime_store as _get_mcp_runtime_store
_mcp_store = _get_mcp_runtime_store()
import hermes_yaml as yaml


class TestRetiredKeysWhateverTheStamp:
    """Retired-key steps must not depend on a stamp that does not prove they ran: an unversioned
    file (seeded from an older template) and a home an unreleased branch build stamped with its
    own step numbers both still carry keys nothing reads."""

    def test_unversioned_config_drops_the_retired_bot_chat_timeout(self, tmp_path, monkeypatch):
        from hermes_cli.config import migrate_config

        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml.safe_dump({
            "cron": {"bot_chat_delivery_timeout_seconds": 900, "max_parallel_jobs": 2},
        }), encoding="utf-8")
        monkeypatch.setenv("HERMES_HOME", str(tmp_path))
        migrate_config(interactive=False, quiet=True)
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert raw["cron"] == {"max_parallel_jobs": 2}

    def test_branch_stamped_home_still_gets_main_retired_key_steps(self, tmp_path, monkeypatch):
        """A home stamped 50 by a build whose v50 was the cron-key step skipped main's v46 (MCP
        `disabled: true`) and v50 (tirith keys). Both apply, and a second pass writes nothing."""
        from hermes_cli.config import migrate_config

        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml.safe_dump({
            "_config_version": 50,
            "mcp_servers": {"old": {"command": "x", "enabled": True, "disabled": True}},
            "security": {"redact_secrets": True, "tirith_enabled": True},
        }), encoding="utf-8")
        monkeypatch.setenv("HERMES_HOME", str(tmp_path))
        migrate_config(interactive=False, quiet=True)
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert raw["mcp_servers"]["old"] == {"command": "x", "enabled": False}
        assert raw["security"] == {"redact_secrets": True}
        settled = config_path.read_bytes()
        assert migrate_config(interactive=False, quiet=True)["config_added"] == []
        assert config_path.read_bytes() == settled



class TestNewerStamp:
    """A config stamped by a newer build (rollback, mixed desktop/CLI builds) is read as it is: no
    step runs on it, so this build does not rewrite what the newer one wrote, and saves keep it."""

    def _newer(self, tmp_path, monkeypatch):
        from hermes_cli.config import DEFAULT_CONFIG

        config_path = tmp_path / "config.yaml"
        config_path.write_text(yaml.safe_dump({
            "_config_version": DEFAULT_CONFIG["_config_version"] + 7,
            "mcp_servers": {"s": {"command": "x", "disabled": True}},
            "security": {"tirith_enabled": True},
            "zz_newer_section": {"k": 1},
        }), encoding="utf-8")
        monkeypatch.setenv("HERMES_HOME", str(tmp_path))
        return config_path

    def test_migrate_runs_no_step_on_it(self, tmp_path, monkeypatch):
        from hermes_cli.config import migrate_config

        config_path = self._newer(tmp_path, monkeypatch)
        before = config_path.read_bytes()
        results = migrate_config(interactive=False, quiet=True)
        assert config_path.read_bytes() == before
        assert "failed_step" not in results, "no step may even start on a newer file"
        assert any("newer Hermes" in w for w in results["warnings"])

    def test_a_legacy_disabled_server_stays_off_without_v46(self, tmp_path, monkeypatch):
        """v46 does not run on a newer file, so its `disabled: true` stays on disk; the runtime
        must still read it as off, or this build spawns a server the user turned off."""
        from hermes_cli.config import load_config, migrate_config
        import tools.mcp.connection as core
        from tools.mcp import manager as discovery
        from tools.mcp.models import mcp_server_enabled

        config_path = self._newer(tmp_path, monkeypatch)
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        raw["mcp_servers"]["t"] = {"command": "x"}
        config_path.write_text(yaml.safe_dump(raw), encoding="utf-8")
        migrate_config(interactive=False, quiet=True)
        assert load_config()["mcp_servers"]["s"]["disabled"] is True
        assert mcp_server_enabled(load_config()["mcp_servers"]["s"]) is False

        spawned = []
        monkeypatch.setattr(core, "_ensure_mcp_sdk", lambda: True)
        monkeypatch.setattr(discovery._loop, "_ensure_mcp_loop", lambda: None)
        monkeypatch.setattr(discovery, "_run_discovery_pass", lambda servers: spawned.extend(sorted(servers)))
        monkeypatch.setattr(discovery, "_acquire_discovery_lock_with_retry", lambda: None)
        monkeypatch.setattr(discovery, "_register_lazy_from_cache", lambda s: (s, 0, 0))
        monkeypatch.setattr(_mcp_store, "servers", {})
        discovery.discover_mcp_tools()
        assert spawned == ["t"]

    def test_whole_file_save_keeps_what_the_newer_build_wrote(self, tmp_path, monkeypatch):
        """Saves still work on a newer file and keep its stamp, unknown keys and legacy keys:
        only the migration steps rewrote a newer build's settings."""
        from hermes_cli.config import load_config, save_config

        config_path = self._newer(tmp_path, monkeypatch)
        stamp = yaml.safe_load(config_path.read_text(encoding="utf-8"))["_config_version"]
        cfg = load_config()
        cfg.setdefault("display", {})["personality"] = "pirate"
        save_config(cfg)
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        assert raw["display"]["personality"] == "pirate"
        assert raw["_config_version"] == stamp
        assert raw["zz_newer_section"] == {"k": 1}
        assert raw["mcp_servers"]["s"]["disabled"] is True
        assert raw["security"]["tirith_enabled"] is True


def test_raw_config_editor_maps_an_expected_refusal(tmp_path, monkeypatch):
    """PUT /api/config/raw says why an expected refusal saved nothing (409 here), not a 500."""
    from starlette.testclient import TestClient
    from hermes_cli import config as config_mod
    from hermes_cli.config_backend import ConfigWriteError
    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))

    def lost_race(*_a, **_kw):
        raise ConfigWriteError("config.yaml changed underneath this save", code="config_version_conflict")

    monkeypatch.setattr(config_mod, "save_config", lost_race)
    r = TestClient(app, raise_server_exceptions=False).put(
        "/api/config/raw", json={"yaml_text": "display:\n  skin: ares\n"},
        headers={_SESSION_HEADER_NAME: _SESSION_TOKEN})
    assert r.status_code == 409, (r.status_code, r.text)
    assert "changed underneath" in r.json()["detail"]
