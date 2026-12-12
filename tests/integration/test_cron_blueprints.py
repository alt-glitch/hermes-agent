"""Blueprint setup uses the same catalog, scheduler validation and profile inventory on every surface."""
import json
from pathlib import Path

import pytest
from hermes_plugin import ManifestError, parse_manifest
from tests.integration import test_rpc_settings as rpc

from hermes.cron.blueprints import catalog

home, client = rpc.home, rpc.client

_PLUGIN = """
[plugin]
id = "team"
name = "Team coordination"
version = "0.1.0"
api = 1

[[blueprint]]
key = "standup"
title = "Team standup"
description = "A digest for the selected project."
schedule_template = "{minute} {hour} * * 1-5"
prompt_template = "Review issues for {project}."
skills = ["triage"]

[[blueprint.slots]]
name = "time"
type = "time"
label = "When?"
default = "08:30"

[[blueprint.slots]]
name = "project"
type = "text"
label = "Which project?"
"""


def test_all_defaults_and_weekday_slots() -> None:
    items = catalog.builtins()
    assert len(items) == 16
    assert all(catalog.fill(item, {}).schedule for item in items)
    reminder = next(item for item in items if item.key == "custom-reminder")
    draft = catalog.fill(reminder, {"what": "call Sam", "recurrence": "weekdays", "time": "9:05"})
    assert "call Sam" in draft.prompt and draft.schedule == "5 9 * * 1-5"
    assert draft.deliver == "origin"
    for invalid in ({"unknown": "yes"}, {"time": "24:00"}, {"recurrence": "yesterday"}, {"what": ""}):
        with pytest.raises(ValueError):
            catalog.fill(reminder, invalid)


def test_manifest_validation_reports_invalid_slots_and_ambiguous_declarations() -> None:
    assert parse_manifest(_PLUGIN).contributions() == {"blueprints": 1}
    for invalid in (_PLUGIN.replace("{project}", "{project.title}"),
                    _PLUGIN.replace("{project}", "{absent}"),
                    _PLUGIN.replace("standup", "other:standup"),
                    _PLUGIN + _PLUGIN[_PLUGIN.index("[[blueprint]]"):]):
        with pytest.raises(ManifestError):
            parse_manifest(invalid)


def test_catalog_reflects_profile_changes_and_validates_again_at_create(home: Path, client: rpc.Client) -> None:
    plugin = home / "plugins/team"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(_PLUGIN)
    (home / "config.yaml").write_text("plugins:\n  enabled: [team]\n")
    rows = client.ok("cron.blueprints")["blueprints"]
    team = next(row for row in rows if row["key"] == "team:standup")
    assert team["plugin"] == "team" and team["prefill"] is None
    ref = {"key": team["key"]}
    assert client.fails("cron.instantiate", {**ref, "values": {}}) == "invalid_params"
    assert client.fails("cron.instantiate", {**ref, "values": {"project": False}}) == "invalid_params"
    assert client.ok("cron.list")["jobs"] == []
    job = client.ok("cron.instantiate", {**ref, "values": {"project": "blue"}})
    assert job["prompt"] == "Review issues for blue."
    saved = json.loads((home / "cron/jobs.json").read_text())["jobs"][0]
    assert saved["skills"] == ["triage"] and saved["schedule"]["expr"] == "30 8 * * 1-5"
    (home / "config.yaml").write_text("plugins:\n  disabled: [team]\n")
    assert client.fails("cron.instantiate", {**ref, "values": {"project": "red"}}) == "not_found"
    assert len(client.ok("cron.blueprints")["blueprints"]) == 16


def test_desktop_can_schedule_a_builtin_with_connected_destinations(home: Path, client: rpc.Client) -> None:
    result = client.ok("cron.instantiate", {"key": "weekly-review",
                                            "values": {"day": "friday", "time": "14:35", "deliver": "local,inbox"}})
    assert result["deliver"] == "local,inbox"
    saved = json.loads((home / "cron/jobs.json").read_text())["jobs"][0]
    assert saved["skills"] == ["weekly-review-planning"] and saved["schedule"]["expr"] == "35 14 * * 5"
