"""What a port finds of the previous Hermes' state for the same plugin, through a real `hermes <command>`.

`main` kept every plugin's files in `<home>/plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/` (`PluginState`). A
plugin for this API standing in for it gets that folder as `plugin.data_dir`, opened in place (nothing moved, so
`main` still finds it); a profile that never ran `main` gets `plugin-data/<id>/`. The folder name is checked
against `main`'s own `PluginState` when the baseline is configured.

`plugin.program("chromium")` is the browser Hermes' browser tool would launch: `browser.executable_path` first, and
a pinned path that is not a browser is the plugin's error with the browser tool's message.
"""

import os
import subprocess
import sys
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "{id}"
name = "Probe"
version = "1.0.0"
api = 1
description = "Shows what it finds."

[[cli]]
name = "probe"
help = "Show the data folder and the browser"
handler = "cli:run"
"""

CODE = """\
from hermes_plugin import PluginError


def run(args, ctx) -> int:
    folder = ctx.plugin.data_dir
    library = folder / "tracks.jsonl"
    print(f"data={folder.relative_to(ctx.home)} library={library.read_text().strip() if library.exists() else '-'}")
    try:
        print(f"chromium={ctx.plugin.program('chromium')}")
    except PluginError as error:
        print(f"refused={error}")
    return 0
"""


def _probe(tmp_path: Path, plugin_id: str, config: str = "") -> tuple[Path, list[str]]:
    home = tmp_path / "home"
    plugin = home / "plugins" / plugin_id
    plugin.mkdir(parents=True, exist_ok=True)
    (plugin / "plugin.toml").write_text(MANIFEST.format(id=plugin_id))
    (plugin / "cli.py").write_text(CODE)
    (home / "config.yaml").write_text(f"plugins:\n  enabled: [{plugin_id}]\n{config}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", HERMES_RUNTIME_DIR=str(tmp_path / "store"))
    done = subprocess.run([str(HERMES), "probe"], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=60, check=False, cwd=tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    return home, done.stdout.splitlines()


def test_a_port_opens_the_folder_main_kept_in_place(tmp_path: Path) -> None:
    previous = tmp_path / "home" / "plugin-data" / "agent-plugin-elevenlabs-music-cb9c7304"
    previous.mkdir(parents=True)
    (previous / "tracks.jsonl").write_text('{"id": "t1"}\n')
    home, lines = _probe(tmp_path, "elevenlabs-music")
    assert lines[0] == 'data=plugin-data/agent-plugin-elevenlabs-music-cb9c7304 library={"id": "t1"}'
    assert sorted(p.name for p in (home / "plugin-data").iterdir()) == ["agent-plugin-elevenlabs-music-cb9c7304"]


def test_a_fresh_profile_and_a_profile_with_both_folders_use_the_plugins_own(tmp_path: Path) -> None:
    home, lines = _probe(tmp_path, "elevenlabs-music")
    assert lines[0] == "data=plugin-data/elevenlabs-music library=-"
    previous = home / "plugin-data" / "agent-plugin-elevenlabs-music-cb9c7304"
    previous.mkdir()
    (previous / "tracks.jsonl").write_text("old\n")
    _home, lines = _probe(tmp_path, "elevenlabs-music")
    assert lines[0] == "data=plugin-data/elevenlabs-music library=-"  # once its own exists, that one stays
    assert (previous / "tracks.jsonl").read_text() == "old\n"


@requires_baseline
def test_the_folder_name_is_mains() -> None:
    from hermes.plugins.runtime.handle import previous_data_name

    ids = ["elevenlabs-music", "elevenlabs-sound-effects", "google-meet", "Camofox_Browser", "näive", "--x--"]
    main = run_baseline("import json,sys\nfrom hermes_cli.plugins_state import PluginState\n"
                        "print(json.dumps([PluginState(i).data_dir.name for i in json.load(sys.stdin)]))", ids)
    assert [previous_data_name(i) for i in ids] == main


def test_chromium_is_the_browser_tools(tmp_path: Path) -> None:
    browser = tmp_path / "my-chrome"
    browser.write_text("#!/bin/sh\n")
    browser.chmod(0o755)
    _home, lines = _probe(tmp_path, "probe", f"browser:\n  executable_path: {browser}\n")
    assert lines[1] == f"chromium={browser}"
    _home, lines = _probe(tmp_path, "probe", "browser:\n  executable_path: /nowhere/chrome\n")
    assert lines[1] == ("refused=browser.executable_path is set to /nowhere/chrome, which is not a browser on this "
                        "machine: fix the path, or clear it to use Hermes's Chromium.")

