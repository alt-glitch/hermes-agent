"""Memory plugins run through the same selected factory in the CLI and ordinary sessions."""

from pathlib import Path

import pytest
from tests.integration.test_agent_memory_provider import users
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_services_memory_verbs import hermes

from hermes.agent import Session

MANIFEST = """
[plugin]
id = "local-notes"
name = "Notes"
version = "1.0.0"
api = 1

[[backend]]
family = "memory"
name = "notebook"
label = "Notebook"
factory = "notes:open_notes"
"""
CONFIG = """plugins:
  enabled: [local-notes]
memory:
  provider: notebook
  notebook:
    flavor: green
    api_key: invented-only-1234567
"""
PLUGIN = '''
from hermes_plugin.memory import MemoryProvider, registered


def open_notes(plugin):
    def log(text):
        with (plugin.data_dir / "observed").open("a") as stream:
            print(text, file=stream)

    class Notes(MemoryProvider):
        name = "notebook"

        def configure(self, settings):
            self.flavor = settings.get("flavor", "black")
            log("configured")

        def initialize(self, session_id, **kwargs):
            log("start " + session_id)

        def system_prompt_block(self):
            return "Notes from my notebook"

        def get_tool_schemas(self):
            return [{"name": "list_notes", "description": "List", "parameters": {"type": "object"}}]

        def prefetch(self, query, **kwargs):
            return self.flavor + " tea"

        def sync_turn(self, user, assistant, **kwargs):
            log("answer " + assistant)

        def shutdown(self):
            log("closed")

    def register(ctx):
        ctx.register_memory_provider(Notes())

    return registered(register)
'''


def install(root: Path, code: str = PLUGIN) -> Path:
    plugin = root / "plugins/local-notes"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST)
    (plugin / "notes.py").write_text(code)
    return root / "plugin-data/local-notes/observed"


def test_session_selects_one_provider_per_conversation_and_releases_it(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "first"}, {"text": "second"}], CONFIG) as (home, env, log):
        observed = install(home.path)
        with Session.open(home, environ=env, cwd=tmp_path) as session:
            session.run_turn("Do you remember tea?")
            key = session.id
        with Session.resume(home, key, environ=env) as again:
            again.run_turn("What kind of tea?")
        first, second = bodies(log)
        assert "green tea" in users(first)[0] and "green tea" in users(second)[-1]
        assert "Notes from my notebook" in str(first["messages"][0])
        assert any(tool["function"]["name"] == "list_notes" for tool in first["tools"])
        assert observed.read_text().splitlines() == [
            "configured", f"start {key}", "answer first", "closed",
            "configured", f"start {key}", "answer second", "closed"]


def test_cli_status_reports_only_the_selected_plugin_as_available(tmp_path: Path) -> None:
    root = tmp_path / "h"
    observed = install(root)
    (root / "config.yaml").write_text(CONFIG)
    result = hermes(tmp_path, "status")
    assert result.returncode == 0, result.stderr
    assert "Plugin:    installed ✓" in result.stdout
    assert "Status:    available ✓" in result.stdout
    assert "• notebook  (no setup needed) ← active" in result.stdout
    assert "invented-only" not in result.stdout
    assert observed.read_text().splitlines() == ["configured", "closed"]


def test_explicit_setup_selects_an_enabled_memory_plugin_without_losing_settings(tmp_path: Path) -> None:
    root = tmp_path / "h"
    install(root)
    path = root / "config.yaml"
    path.write_text(CONFIG.replace("provider: notebook", "provider: ''"))
    result = hermes(tmp_path, "setup", "notebook")
    assert result.returncode == 0, result.stderr
    assert "Activation saved to config.yaml" in result.stdout
    assert "provider: notebook" in path.read_text() and "flavor: green" in path.read_text()


@pytest.mark.parametrize("reason", ["inactive", "disabled", "marked"])
def test_inventory_does_not_execute_inactive_plugins(tmp_path: Path, reason: str) -> None:
    root = tmp_path / "h"
    observed = install(root)
    config = CONFIG
    if reason == "inactive":
        config = CONFIG.replace("provider: notebook", "provider: ''")
    if reason == "disabled":
        config = CONFIG.replace("enabled:", "disabled:")
    if reason == "marked":
        (root / "profiles_run_elsewhere").mkdir()
        (root / "profiles_run_elsewhere/default.json").write_text("{}")
    (root / "config.yaml").write_text(config)
    result = hermes(tmp_path, "status")
    assert result.returncode == 0
    assert "notebook" in result.stdout and "available ✓" not in result.stdout
    assert not observed.exists()


@pytest.mark.parametrize("reply", ["", "[SILENT]", "(No response generated)", "`NO_REPLY`",
                                   "[silent] nothing today", "explainer"])
def test_undelivered_routine_replies_are_not_archived(reply: str) -> None:
    from unittest.mock import Mock

    from hermes.agent import failures
    from hermes.agent.memory import Memory, MemoryProvider

    if reply == "explainer":
        reply = failures.explained("", "budget_exhausted", "fake")
    hooks = Mock(spec=MemoryProvider)
    backend = Memory(hooks, "scheduled", "cron")
    backend.turn_answered("Check the queue", reply)
    backend.close([{"role": "assistant", "content": reply}])
    hooks.sync_turn.assert_not_called()
    hooks.queue_prefetch.assert_not_called()
    hooks.on_session_end.assert_not_called()
    hooks.shutdown.assert_called_once()


@pytest.mark.parametrize(("reply", "platform"), [("Alert!\nSilent", "cron"), ("[SILENT]", "cli"),
                                                 ("No reply: a quote from a story", "cron")])
def test_real_reports_and_interactive_mentions_are_still_stored(reply: str, platform: str) -> None:
    from unittest.mock import Mock

    from hermes.agent.memory import Memory, MemoryProvider

    hooks = Mock(spec=MemoryProvider)
    backend = Memory(hooks, "scheduled", platform)
    backend.turn_answered("Check the queue", reply)
    backend.close([{"role": "assistant", "content": reply}])
    hooks.sync_turn.assert_called_once()
    hooks.queue_prefetch.assert_called_once()
    hooks.on_session_end.assert_called_once()
    hooks.shutdown.assert_called_once()


@pytest.mark.parametrize("resume", [False, True])
def test_open_failure_discards_the_selected_provider_without_archiving(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool) -> None:
    from hermes.agent import setup

    def fail(*_args: object) -> None:
        raise RuntimeError("failed while preparing tools")

    with provider(tmp_path, [{"text": "first"}], CONFIG) as (home, env, _log):
        observed = install(home.path)
        key = ""
        if resume:
            with Session.open(home, environ=env, cwd=tmp_path) as session:
                session.run_turn("Do you remember tea?")
                key = session.id
            observed.write_text("")
        monkeypatch.setattr(setup, "with_mcp", fail)
        with pytest.raises(RuntimeError, match="failed while preparing tools"):
            if resume:
                Session.resume(home, key, environ=env)
            else:
                Session.open(home, environ=env, cwd=tmp_path)
        assert observed.read_text().splitlines() == ["configured", "closed"]


@pytest.mark.parametrize("reason", ["crash", "disabled", "removed", "duplicate", "marked", "off", "broken-config"])
def test_a_stale_or_broken_memory_backend_cannot_receive_conversations(tmp_path: Path, reason: str) -> None:
    from hermes.core.home import Home
    from hermes.plugins import Plugins, bind_memory

    path = tmp_path / "config.yaml"
    config = CONFIG
    observed = install(tmp_path)
    if reason == "duplicate":
        other = tmp_path / "plugins/other-notes"
        other.mkdir()
        (other / "plugin.toml").write_text(MANIFEST.replace("local-notes", "other-notes"))
        (other / "notes.py").write_text(PLUGIN)
        config = CONFIG.replace("[local-notes]", "[local-notes, other-notes]")
    if reason == "crash":
        (tmp_path / "plugins/local-notes/notes.py").write_text("raise SystemExit(1)")
    path.write_text(config)
    plugins = Plugins.open(Home.at(tmp_path), {})
    try:
        memory = bind_memory(plugins, "notebook", {})
        if reason in ("crash", "duplicate"):
            assert memory is None and not observed.exists()
            return
        assert memory is not None and memory.available()
        if reason == "marked":
            (tmp_path / "profiles_run_elsewhere").mkdir()
            (tmp_path / "profiles_run_elsewhere/default.json").write_text("{}")
        elif reason == "off":
            path.write_text(CONFIG.replace("provider: notebook", "provider: none"))
        elif reason == "removed":
            path.unlink()
        elif reason == "broken-config":
            path.write_text("memory: [")
        else:
            path.write_text(CONFIG.replace("enabled:", "disabled:"))
        assert not memory.available()
        assert memory.invoke("sync_turn", lambda: memory.provider.sync_turn("query", "sensitive"), None) is None
        assert observed.read_text().splitlines() == ["configured"]
        memory.close()
    finally:
        plugins.close()
