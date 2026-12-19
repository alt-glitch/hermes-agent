"""The plugins this version leaves out (operator, 2026-12-13), each the way `main` left it in a profile.

One case per left-out plugin: `main`'s catalog plugin installed (a `plugin.yaml` folder) and enabled. Through the
real `hermes`: `plugins list` and `plugins show` say in one plain sentence that it is not available in this version
and what happens instead, nothing crashes, and the plugin's folder, settings and data are left byte for byte. A
core-era key (`observability/langfuse`) and an id only named in `plugins.enabled` are listed the same way.

The external memory providers: a profile configured for one runs its turn on built-in memory and is told so (the
one-shot's notice, `hermes memory status`), `hermes memory setup <name>` changes nothing, and the provider's
settings stay.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

from hermes.plugins.scope import LEFT_OUT, LEFT_OUT_MEMORY

HERMES = Path(sys.executable).with_name("hermes")


def hermes(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    # No catalog defaults enabled here, as in main's own tests (tests/conftest.py sets HERMES_DISABLE_LAZY_INSTALLS):
    # these tests compare a home's plugin files and config.yaml byte for byte before and after.
    env.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="200", TZ="UTC", HERMES_DISABLE_LAZY_INSTALLS="1")
    return subprocess.run([str(HERMES), *args], env=env, cwd=home.parent, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120, check=False)


def snapshot(home: Path) -> dict[str, bytes]:
    return {str(p.relative_to(home)): p.read_bytes() for p in sorted(home.rglob("*"))
            if p.is_file() and p.relative_to(home).parts[0] in ("plugins", "plugin-data", "config.yaml", ".env")}


def previous_plugin(home: Path, plugin_id: str) -> None:
    folder = home / "plugins" / plugin_id
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text(f"name: {plugin_id}\nversion: 1.0.0\ndescription: main's plugin\n")
    (folder / "__init__.py").write_text("def register(ctx):\n    raise SystemExit('must never be imported')\n")
    data = home / "plugin-data" / plugin_id
    data.mkdir(parents=True)
    (data / "state.json").write_text('{"kept": true}\n')


@pytest.mark.parametrize("plugin_id", sorted(LEFT_OUT))
def test_an_installed_left_out_plugin_is_listed_with_why(tmp_path: Path, plugin_id: str) -> None:
    home = tmp_path / "home"
    previous_plugin(home, plugin_id)
    (home / "config.yaml").write_text(f"plugins:\n  enabled: [{plugin_id}]\n  entries:\n    {plugin_id}:\n"
                                      "      settings:\n        token_name: KEEP\n")
    before = snapshot(home)
    listed = hermes(home, "plugins", "list", "--json")
    assert listed.returncode == 0, listed.stderr
    row = next(r for r in json.loads(listed.stdout) if r["name"] == plugin_id)
    sentence = f"{LEFT_OUT[plugin_id]} is not available in this version of Hermes: the plugin stays off."
    assert row["status"] == "not in this version" and row["description"].startswith(sentence), row
    shown = hermes(home, "plugins", "show", plugin_id)
    assert shown.returncode == 0 and f"Problem: {sentence}" in shown.stdout, shown.stdout + shown.stderr
    assert "Traceback" not in listed.stderr + shown.stderr
    assert snapshot(home) == before


def test_a_core_era_key_and_a_name_only_in_the_list(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("plugins:\n  enabled: [observability/langfuse, snyk]\n")
    rows = {r["name"]: r for r in json.loads(hermes(home, "plugins", "list", "--json").stdout)}
    assert rows["langfuse"]["status"] == rows["snyk"]["status"] == "not in this version"
    assert rows["langfuse"]["description"].startswith("Langfuse tracing is not available in this version")
    assert (home / "config.yaml").read_text() == "plugins:\n  enabled: [observability/langfuse, snyk]\n"
    assert not (home / "plugins").exists()


# Files main's providers write in the home (their upstream code): left for main or a later version to read.
PROVIDER_STATE = {"honcho": {"honcho.json": '{"workspace": "kept", "peerName": "ada"}\n'},
                  "hindsight": {"hindsight/config.json": '{"bank_id": "kept"}\n'},
                  "holographic": {"memory_store.db": "not a real database, only bytes to keep\n"},
                  "supermemory": {"supermemory.json": '{"container_tag": "kept"}\n'}}


@pytest.mark.parametrize("name", sorted(LEFT_OUT_MEMORY))
def test_a_left_out_memory_provider_falls_back_to_built_in_memory(tmp_path: Path, name: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([{"text": "Hello."}], log)
    try:
        config = (f"memory:\n  provider: {name}\n  {name}:\n    workspace: kept\n"
                  "model:\n  provider: custom\n  default: fake-model\n"
                  f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / "config.yaml").write_text(config)
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        # What the provider kept in the home under main: its catalog plugin folder and the state it wrote there.
        own = {f"plugins/{name}/plugin.yaml": f"name: {name}\nkind: memory\n",
               f"plugins/{name}/__init__.py": "# the provider\n", **PROVIDER_STATE.get(name, {})}
        for relative, text in own.items():
            (home / relative).parent.mkdir(parents=True, exist_ok=True)
            (home / relative).write_text(text)
        sentence = (f"{LEFT_OUT_MEMORY[name]} is not available in this version of Hermes: built-in memory is used "
                    "instead.")
        turn = hermes(home, "-z", "Say hello.")
        assert turn.returncode == 0 and turn.stdout.strip() == "Hello.", turn.stdout + turn.stderr
        assert sentence in turn.stderr and "Traceback" not in turn.stderr, turn.stderr
        status = hermes(home, "memory", "status")
        assert status.returncode == 0 and "Plugin:    not in this version ✗" in status.stdout
        assert sentence in status.stdout, status.stdout
        setup = hermes(home, "memory", "setup", name)
        assert setup.returncode == 1 and f"{sentence} Its folder" in setup.stdout, setup.stdout
        assert (home / "config.yaml").read_text() == config
        assert {relative: (home / relative).read_text() for relative in own} == own
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(("verb", "code"), [(("status",), 0), (("list",), 0), (("install", "pyright"), 1),
                                            (("install-all",), 1), (("restart",), 1), (("which", "gopls"), 1)])
def test_lsp_commands_say_they_are_left_out(tmp_path: Path, verb: tuple[str, ...], code: int) -> None:
    home = tmp_path / "home"
    home.mkdir()
    config = "lsp:\n  enabled: true\n  servers:\n    pyright: {command: [pyright-langserver]}\n"
    (home / "config.yaml").write_text(config)
    done = hermes(home, "lsp", *verb)
    assert done.returncode == code and done.stdout.startswith("LSP diagnostics are not available in this version"), (
        done.stdout + done.stderr)
    assert (home / "config.yaml").read_text() == config


def test_the_start_up_notice_names_an_enabled_left_out_plugin_once(tmp_path: Path) -> None:
    """`main` enabled weixin and qqbot by default: the start-up notice (the REPL's, the desktop's) says it the
    first time, not at every start; `hermes plugins list` keeps saying it. An installed, never-enabled one is only
    listed."""
    from hermes.core.home import Home
    from hermes.plugins import previous_api_notice

    home = tmp_path / "home"
    previous_plugin(home, "weixin")
    previous_plugin(home, "qqbot")
    (home / "config.yaml").write_text("plugins:\n  enabled: [weixin]\n")
    profile = Home.at(home)
    assert previous_api_notice(profile) == (
        "Not loaded: weixin: The Weixin chat platform is not available in this version of Hermes: the plugin stays "
        "off. Its folder, settings and data are kept as they are.")
    assert previous_api_notice(profile) == ""
    rows = {r["name"]: r["status"] for r in json.loads(hermes(home, "plugins", "list", "--json").stdout)}
    assert rows["weixin"] == rows["qqbot"] == "not in this version"


def test_disabling_by_id_also_takes_the_core_era_key_out(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "config.yaml").write_text("plugins:\n  enabled: [observability/langfuse, other]\n")
    done = hermes(home, "plugins", "disable", "langfuse")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (home / "config.yaml").read_text() == "plugins:\n  enabled: [other]\n  disabled:\n    - langfuse\n"
    enabled = hermes(home, "plugins", "enable", "langfuse")
    assert enabled.returncode == 1 and "is not available in this version" in enabled.stdout + enabled.stderr


@pytest.mark.parametrize("plugin_id", ["langfuse", "honcho", "agent-importers"])
def test_installing_a_left_out_plugin_fetches_nothing(tmp_path: Path, plugin_id: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    done = hermes(home, "plugins", "install", plugin_id)
    assert done.returncode == 1 and done.stdout.startswith("Not installed: ") and "not available in this version" \
        in done.stdout, done.stdout + done.stderr
    assert not (home / "plugins").exists()


@pytest.mark.parametrize(("argv", "what"), [(("mcp-serve",), "MCP server mode"),
                                            (("import-agent", "codex"), "Importing other agents"),
                                            (("claw", "migrate"), "Importing other agents")])
def test_a_left_out_plugins_command_says_so(tmp_path: Path, argv: tuple[str, ...], what: str) -> None:
    home = tmp_path / "home"
    previous_plugin(home, "mcp-serve" if argv[0] == "mcp-serve" else "agent-importers")
    (home / "config.yaml").write_text("plugins:\n  enabled: [mcp-serve, agent-importers]\n")
    before = snapshot(home)
    done = hermes(home, *argv)
    assert (done.returncode, done.stderr) == (1, "")
    assert done.stdout.startswith(what) and "not available in this version of Hermes, so nothing was done" in \
        done.stdout, done.stdout
    assert snapshot(home) == before


def test_migrate_into_a_profile_that_does_not_exist_yet(tmp_path: Path) -> None:
    (tmp_path / "missing").mkdir()
    done = hermes(tmp_path / "missing" / "home", "migrate", "claude-code")
    assert done.returncode == 1 and "Traceback" not in done.stderr, done.stderr
    assert "Importing other agents is not available in this version of Hermes" in done.stdout


def test_chat_q_prints_the_memory_notice_before_the_reply(tmp_path: Path) -> None:
    """`hermes chat -q` shows the left-out provider's sentence on stdout before the reply, as main prints its
    provider notice there."""
    home = tmp_path / "home"
    home.mkdir()
    server = fake_provider.serve([{"text": "Hello."}, {"text": "Hello."}], tmp_path / "requests.jsonl")
    try:
        (home / "config.yaml").write_text("memory:\n  provider: honcho\nmodel:\n  provider: custom\n  default: m\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        done = hermes(home, "chat", "-q", "Say hello.")
        quiet = hermes(home, "chat", "-Q", "-q", "Say hello.")
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stdout + done.stderr
    sentence = "The Honcho memory provider is not available in this version of Hermes: built-in memory is used instead."
    assert sentence in done.stdout and done.stdout.index(sentence) < done.stdout.index("Hello."), done.stdout
    assert quiet.returncode == 0 and quiet.stdout == "Hello.\n", quiet.stdout   # -Q: the reply alone
