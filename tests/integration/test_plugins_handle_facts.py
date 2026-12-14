"""API 1.6's additions to the plugin handle, at the plugin boundary through the real host: strict settings,
settings read from a fallback location in config.yaml and environment-first settings, and where a tool call's
conversation is shown (`ToolCall.surface`, a delegated child's parent's), the cron job of a cron run's session.

What each holds is the previous plugins' own behaviour: elevenlabs-music refused an out-of-choices setting before
billing (main's elevenlabs_api.py:88), bubblewrap refused a wrong-typed one so a typo never widened its sandbox
(sandbox.py:253-347), camofox read `browser.camofox.*` with its environment variables first
(camofox_client.py:59-103), music picked its wait from `session_surface()` (plugin_session.py:23-30).
"""

import json
from dataclasses import replace
from pathlib import Path

import pytest
from hermes_plugin import CommandCall, PluginError, SettingError
from tests.integration.test_agent_delegation import ONE_SHOT, delegate, provider, tool_results

from hermes.agent import Session
from hermes.core.home import Home
from hermes.plugins import Plugins

MANIFEST = """\
[plugin]
id = "facts"
name = "Facts"
version = "1.0.0"
api = "1.6"

[settings.model]
type = "string"
choices = ["v2", "v1"]
default = "v2"
strict = true

[settings.memory_mb]
type = "integer"
default = 256
strict = true

[settings.loose]
type = "integer"
default = 7

[settings.persistence]
type = "boolean"
default = false
config = "browser.camofox.managed_persistence"

[settings.adopt]
type = "boolean"
default = false
env = "CAMOFOX_ADOPT_EXISTING_TAB"
env_first = true
config = "browser.camofox.adopt_existing_tab"

[settings.user_id]
type = "string"
default = ""
env = "CAMOFOX_USER_ID"
env_first = true
config = "browser.camofox.user_id"

[[tool]]
name = "where_am_i"
description = "Say where this conversation is shown."
parameters = { type = "object", properties = {} }
handler = "facts:where"
"""

CODE = """\
def where(args, call):
    facts = call.plugin.sessions.get(call.session_id)
    return {"platform": call.platform, "surface": call.surface, "cron_job": facts.cron_job if facts else None}
"""


def install(home: Path, settings: str = "", extra: str = "") -> None:
    folder = home / "plugins" / "facts"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST)
    (folder / "facts.py").write_text(CODE)
    config = home / "config.yaml"
    text = config.read_text() if config.exists() else ""
    config.write_text(text + "plugins:\n  enabled: [facts]\n" + settings + extra)


def handle(home: Path, environ: dict[str, str] | None = None):
    plugins = Plugins.open(Home.at(home), environ or {})
    return plugins, plugins.activation("facts").handle


def test_a_strict_setting_refuses_a_bad_stored_value_and_the_rest_read(tmp_path: Path) -> None:
    install(tmp_path, "  entries:\n    facts:\n      settings:\n        model: v9\n        memory_mb: '2048'\n"
                      "        loose: 'nine'\n")
    plugins, plugin = handle(tmp_path)
    settings = plugin.settings
    with pytest.raises(SettingError) as model:
        settings["model"]
    assert str(model.value) == "plugins.entries.facts.settings.model is 'v9'; use one of v2, v1"
    with pytest.raises(SettingError) as memory:
        settings["memory_mb"]
    assert str(memory.value) == "plugins.entries.facts.settings.memory_mb must be a whole number (got '2048')"
    assert settings["loose"] == 7  # not strict: the default stands in, as before
    assert settings["persistence"] is False
    plugins.close()


def test_a_setting_falls_back_to_its_config_location_and_env_first_wins(tmp_path: Path) -> None:
    install(tmp_path, extra="browser:\n  camofox:\n    managed_persistence: true\n    user_id: from-config\n")
    plugins, plugin = handle(tmp_path)
    assert plugin.settings["persistence"] is True and plugin.settings["user_id"] == "from-config"
    plugins.close()
    plugins, plugin = handle(tmp_path, {"CAMOFOX_USER_ID": "from-env"})
    assert plugin.settings["user_id"] == "from-env"
    plugins.close()


@pytest.mark.parametrize(("variable", "adopt"), [("off", False), ("ON", True), ("maybe", True), (" ", True)])
def test_an_env_first_flag_that_is_not_a_yes_or_no_word_leaves_the_config_value(tmp_path: Path, variable: str,
                                                                               adopt: bool) -> None:
    """main's camofox `_flag`: a valid CAMOFOX_ADOPT_EXISTING_TAB wins, anything else is ignored for the config key."""
    install(tmp_path, extra="browser:\n  camofox:\n    adopt_existing_tab: true\n")
    plugins, plugin = handle(tmp_path, {"CAMOFOX_ADOPT_EXISTING_TAB": variable})
    assert plugin.settings["adopt"] is adopt
    plugins.close()


def test_a_tool_call_knows_the_surface_even_in_a_delegated_child(tmp_path: Path) -> None:
    queues = {"": [{"tool_calls": [{"name": "where_am_i", "arguments": {}}]},
                   delegate(tasks=[{"goal": "CHILD-GOAL: report"}]), {"text": "Parent final."}],
              "CHILD-GOAL": [{"tool_calls": [{"name": "where_am_i", "arguments": {}}]}, {"text": "child done"}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Where?")
            parent, _delegated = tool_results(session)
        bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    child = next(json.loads(m["content"]) for body in bodies for m in body.get("messages", [])
                 if m["role"] == "tool" and str(body["messages"][1].get("content", "")).startswith("CHILD-GOAL"))
    assert parent == {"platform": "cli", "surface": "cli", "cron_job": ""}
    assert child["platform"] == "subagent" and child["surface"] == "cli"


def test_a_cron_runs_session_names_its_job(tmp_path: Path) -> None:
    """camofox's durable identity keys on the job (main's task id `cron:<job>:<execution>`)."""
    queues = {"": [{"tool_calls": [{"name": "where_am_i", "arguments": {}}]}, {"text": "done"}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        install(home.path)
        options = replace(ONE_SHOT, source="cron", cron=("nightly-report", "exec-1"))
        with Session.open(home, environ=environ, cwd=work, options=options) as session:
            session.run_turn("Run the job.")
            (result,) = tool_results(session)
    assert result["cron_job"] == "nightly-report"


def test_cache_dir_hands_out_hermes_own_media_folders_only(tmp_path: Path) -> None:
    """music and sound effects write `cache/generated/audio`, camofox `cache/screenshots` and `cache/web`: the
    folders MEDIA delivery trusts, where main's plugins wrote (their library records name those paths)."""
    install(tmp_path)
    plugins, plugin = handle(tmp_path)
    audio = plugin.cache_dir("generated/audio")
    assert audio == tmp_path / "cache" / "generated" / "audio" and audio.is_dir()
    assert plugin.cache_dir("web") == tmp_path / "cache" / "web"
    with pytest.raises(PluginError, match=r"asked for the cache folder '\.\./sessions'"):
        plugin.cache_dir("../sessions")
    plugins.close()


def test_what_setup_returns_is_the_plugins_state_for_this_process(tmp_path: Path) -> None:
    folder = tmp_path / "plugins" / "keeper"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text('[plugin]\nid = "keeper"\nname = "Keeper"\nversion = "1"\napi = "1.6"\n'
                                        'setup = "keeper:setup"\n\n[[command]]\nname = "jobs"\n'
                                        'description = "Count"\nhandler = "keeper:jobs"\n')
    (folder / "keeper.py").write_text("class Jobs:\n    def __init__(self):\n        self.started = 0\n\n\n"
                                      "def setup(plugin):\n    return Jobs()\n\n\n"
                                      "def jobs(call):\n    call.plugin.state.started += 1\n"
                                      "    return str(call.plugin.state.started)\n")
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: [keeper]\n")
    plugins = Plugins.open(Home.at(tmp_path), {})
    entry = plugins.entry("keeper")
    assert entry is not None and entry.manifest is not None
    handler = entry.manifest.commands[0].handler
    handle = plugins.activation("keeper").handle
    said = [plugins.call("keeper", handler, CommandCall("jobs", "", handle)) for _ in range(2)]
    plugins.close()
    assert said == ["1", "2"]
