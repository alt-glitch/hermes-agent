"""Blueprint setup uses the same catalog, scheduler validation and profile inventory on every surface."""
import json
from pathlib import Path

import pytest
from hermes_plugin import ManifestError, parse_manifest
from tests.integration import test_rpc_settings as rpc

from hermes.tools.scheduling.blueprints import catalog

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


def test_blueprint_shortcut_and_suggestion_lifecycle(home: Path, client: rpc.Client) -> None:
    def run(line: str) -> str:
        return client.ok("commands.run", {"line": line, "request": line.replace(" ", "_")})["output"]

    assert "morning-brief" in run("/bp")
    assert "Invalid time" in run("/blueprint morning-brief time=25:00")
    assert "Scheduled" in run('/bp custom-reminder what="call Pat" time=10:05 deliver=local')
    first = client.ok("cron.list")["jobs"]
    assert len(first) == 1 and "call Pat" in first[0]["prompt"]
    assert "Added 4" in run("/suggest catalog")
    assert "Dismissed" in run("/suggestions dismiss 1")
    assert "Scheduled" in run("/suggestions accept 1")
    assert len(client.ok("cron.list")["jobs"]) == 2
    path = home / "cron/suggestions.json"
    data = json.loads(path.read_text())
    accepted = data["suggestions"][1]
    assert accepted["source"] == "catalog" and accepted["status"] == "accepted"
    # The creator died between committing the job and updating the suggestions file.
    accepted["status"] = "pending"
    path.write_text(json.dumps(data))
    assert "Scheduled" in run(f"/suggestions accept {accepted['id']}")
    assert len(client.ok("cron.list")["jobs"]) == 2
    assert "Cleared 1" in run("/suggestions clear")
    assert "Added 1" in run("/suggestions catalog")
    assert json.loads(path.read_text())["suggestions"][0]["status"] == "dismissed"


def test_an_installed_blueprint_is_an_offer_until_accepted(home: Path, client: rpc.Client) -> None:
    from hermes.core.home import Home
    from hermes.tools.scheduling.blueprints import suggestions

    root = Home.at(home)
    skill = home / "skills/finance/accounts"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("""---
name: accounts
description: Reconcile the week
metadata:
  hermes:
    blueprint:
      schedule: "0 11 * * 1"
      deliver: inbox
      prompt: List invoices
---
Report only.
""")
    assert suggestions.installed(root, skill)
    assert not suggestions.installed(root, skill)
    assert client.ok("cron.list")["jobs"] == []
    assert "accounts" in client.ok("commands.run", {"request": "list", "line": "/suggest"})["output"]
    client.ok("commands.run", {"request": "yes", "line": "/suggest accept 1"})
    job = json.loads((home / "cron/jobs.json").read_text())["jobs"][0]
    assert job["deliver"] == "inbox" and job["skills"] == ["accounts"]
    assert job["prompt"] == "List invoices"
    assert not suggestions.pending(root)
