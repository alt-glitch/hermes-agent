"""A plugin written for `main`'s plugin API, through the real `hermes`: never imported, and its author is told,
part by part, what porting it to plugin API 1 takes (`hermes plugins doctor`, `hermes plugins validate`), with
the doctor named in the notice a user sees and in the refusal to install it."""

import json
from pathlib import Path

from tests.e2e.test_plugins_cli import run

MANIFEST = """\
name: legacy
version: 1.0.0
requires_env:
  - LEGACY_TOKEN
"""

CODE = """\
from pathlib import Path

from hermes_cli.config import load_config
from gateway.platforms.base import BasePlatformAdapter

Path(__file__).with_name("imported").touch()


def _greet(args, **kwargs):
    return "hi"


def register(ctx):
    ctx.register_tool(name="legacy_greet", toolset="legacy", schema={}, handler=_greet)
    ctx.register_command("legacy", handler=_greet, description="Greet")
    for name, fn in (("pre_tool_call", _greet), ("on_stream_delta", _greet), ("on_session_end", _greet)):
        ctx.register_hook(name, fn)
    ctx.register_image_gen_provider(object())
"""


def _legacy(folder: Path) -> Path:
    folder.mkdir(parents=True)
    (folder / "plugin.yaml").write_text(MANIFEST)
    (folder / "__init__.py").write_text(CODE)
    return folder


def test_doctor_names_what_each_part_becomes_and_never_imports_it(tmp_path: Path) -> None:
    home = tmp_path / "home"
    folder = _legacy(home / "plugins" / "legacy")

    done = run(home, "plugins", "doctor", "legacy", "--ci")
    assert done.returncode == 1, done.stdout + done.stderr
    lines = [" ".join(line.split()) for line in done.stdout.splitlines()]
    assert lines[0] == ("ERROR: legacy is written for the previous plugin API (plugin.yaml and register(ctx)); this "
                        "Hermes lists it and never imports it.")
    expected = [
        "plugin.yaml requires_env -> [plugin] secrets = [...]",
        "__init__.py:3 import hermes_cli.config -> plugin.settings / plugin.set_setting (nothing writes the rest "
        "of Hermes' config)",
        "__init__.py:4 import gateway.platforms.base -> hermes_plugin.platform (Adapter, Inbound, Outbound, "
        "SendResult)",
        "__init__.py:14 register_tool('legacy_greet') -> a [[tool]] in plugin.toml (schema in the manifest; "
        "handler(args, call: ToolCall))",
        "__init__.py:15 register_command('legacy') -> a [[command]] (handler(call: CommandCall) -> str)",
        "__init__.py:16 register_hook('pre_tool_call') -> a [[hook]] with event = tool.before (answer Block(reason) "
        "or Rewrite(args))",
        "__init__.py:16 register_hook('on_stream_delta') -> not in plugin API 1 yet: this part cannot be ported now",
        "__init__.py:16 register_hook('on_session_end') -> a [[hook]] with event = turn.end (`main` fired it at the "
        "end of every turn)",
        "__init__.py:18 register_image_gen_provider(...) -> not in plugin API 1 yet: this part cannot be ported now",
        "7 of 9 parts have an API 1 counterpart.",
    ]
    assert lines[2:] == expected
    assert not (folder / "imported").exists()

    checked = run(home, "plugins", "validate", str(folder))
    assert checked.returncode == 1
    assert "✗ __init__.py:16 register_hook('on_stream_delta') — not in plugin API 1 yet" in checked.stdout
    assert "✓ __init__.py:14 register_tool('legacy_greet') — a [[tool]] in plugin.toml" in checked.stdout

    listed = json.loads(run(home, "plugins", "list", "--json").stdout)
    row = next(r for r in listed if r["name"] == "legacy")
    assert row["status"] == "previous API"
    assert row["description"].endswith("`hermes plugins doctor legacy` shows what porting it takes")
    assert not (folder / "imported").exists()


def test_installing_one_is_refused_with_the_way_to_the_diagnosis(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    folder = _legacy(tmp_path / "src" / "legacy")
    done = run(home, "plugins", "install", str(folder), "--enable")
    assert done.returncode == 1
    assert ("it needs porting to plugin.toml (`hermes plugins doctor <its folder>` lists what each part becomes)"
            in done.stdout + done.stderr)
    assert not (home / "plugins" / "legacy").exists() and not (folder / "imported").exists()
