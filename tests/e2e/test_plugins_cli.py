"""`hermes plugins ...` and a plugin's own `hermes <name>` command, through the real `hermes` process.

A fresh home; a plugin with a CLI command, a setting with a variable fallback and a declared secret is
installed, listed, shown, run, disabled and removed. Messages are `main`'s where the command means the same.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "greeter"
name = "Greeter"
version = "1.2.0"
api = 1
description = "Says hello from the command line."
secrets = ["GREETER_TOKEN"]

[settings.greeting]
type = "string"
default = "Hello"
env = "GREETER_GREETING"

[[cli]]
name = "greet"
help = "Say hello"
arguments = "cli:arguments"
handler = "cli:run"
"""

CODE = """\
from hermes_plugin import CliContext


def arguments(parser):
    parser.add_argument("--name", default="world")


def run(args, ctx: CliContext) -> int:
    plugin = ctx.plugin
    print(f"{plugin.settings['greeting']}, {args.name}! token={plugin.secret('GREETER_TOKEN')} "
          f"data={plugin.data_dir.name} hermes={len(ctx.hermes) > 0}")
    return 3
"""


def run(home: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "GREETER_"))}
    base.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="120", **(env or {}))
    return subprocess.run([str(HERMES), *args], env=base, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=60, check=False, cwd=home.parent)


def test_install_list_run_disable_remove(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    source = tmp_path / "greeter"
    source.mkdir()
    (source / "plugin.toml").write_text(MANIFEST)
    (source / "cli.py").write_text(CODE)
    bundled = "not enabled  bundled  2.0.0    disk-cleanup\nnot enabled  bundled  0.1.0    security-guidance\n"
    assert run(home, "plugins", "list", "--plain").stdout == bundled  # `main`'s rows for its bundled plugins
    assert run(home, "plugins", "list", "--user").stdout == "No plugins matched the selected filters.\n"

    installed = run(home, "plugins", "install", str(source))
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "✓ Installed" in installed.stdout and "Enable it with: hermes plugins enable greeter" in installed.stdout
    assert run(home, "plugins", "list", "--plain", "--no-bundled").stdout == "not enabled  path     1.2.0    greeter\n"

    off = run(home, "greet")
    assert off.returncode == 1 and "plugin greeter, which is not enabled" in off.stderr

    assert run(home, "plugins", "enable", "greeter").stdout == "✓ Plugin greeter enabled.\n"
    assert run(home, "plugins", "enable", "greeter").stdout == "Plugin 'greeter' is already enabled.\n"
    (home / ".env").write_text("GREETER_TOKEN=t0k\n")
    greeted = run(home, "greet", "--name", "Ada", env={"GREETER_GREETING": "Ahoy"})
    assert greeted.returncode == 3, greeted.stderr
    assert greeted.stdout == "Ahoy, Ada! token=t0k data=greeter hermes=True\n"

    shown = run(home, "plugins", "show", "greeter").stdout
    assert "greeter v1.2.0" in shown and "Status: enabled" in shown and "1 cli commands" in shown

    disabled = run(home, "plugins", "disable", "greeter")
    assert disabled.stdout.startswith("⊘ Plugin greeter disabled.\nNo running gateway answered.")
    assert run(home, "plugins", "list", "--plain", "--no-bundled").stdout == "disabled     path     1.2.0    greeter\n"

    removed = run(home, "plugins", "remove", "greeter")
    assert removed.returncode == 0 and f"✗ Plugin greeter removed from {home / 'plugins'}" in removed.stdout
    assert run(home, "plugins", "show", "greeter").returncode == 1
    assert "greeter" not in (home / "config.yaml").read_text()


def test_an_unknown_word_is_still_an_unknown_command(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / "plugins").mkdir(parents=True)
    done = run(home, "no-such-command-here")
    assert done.returncode == 2 and "is not a `hermes` command" in done.stderr


def test_validate_and_doctor(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    good = tmp_path / "greeter"
    good.mkdir()
    (good / "plugin.toml").write_text(MANIFEST)
    (good / "cli.py").write_text(CODE)
    assert run(home, "plugins", "validate", str(good)).stdout.endswith("Validation passed.\n")
    assert "OK:" in run(home, "plugins", "doctor", str(good)).stdout
    (good / "cli.py").write_text("import not_a_real_module_xyz\n")
    doctor = run(home, "plugins", "doctor", str(good), "--ci")
    assert doctor.returncode == 1 and "ERROR" in doctor.stdout and "not_a_real_module_xyz" in doctor.stdout
    (good / "plugin.toml").write_text(MANIFEST.replace("api = 1", "api = 1\nrequires_hermes = '>=1'"))
    bad = run(home, "plugins", "validate", str(good))
    assert bad.returncode == 1 and "plugin.requires_hermes" in bad.stdout


@pytest.mark.parametrize("argv", [(), ("--cli",)], ids=["terminal-ui", "classic"])
def test_a_plugin_slash_command_in_the_chat_repl(tmp_path: Path, argv: tuple[str, ...]) -> None:
    from tests.e2e.repl_pty import Terminal

    home = tmp_path / "home"
    home.mkdir()
    source = tmp_path / "shouter"
    source.mkdir()
    (source / "plugin.toml").write_text('[plugin]\nid = "shouter"\nname = "Shouter"\nversion = "1"\napi = 1\n\n'
                                        '[[command]]\nname = "shout"\ndescription = "Say it loud"\n'
                                        'handler = "code:shout"\n')
    (source / "code.py").write_text("def shout(call):\n    return call.args.upper() + '!' + ' via ' + call.platform\n")
    assert run(home, "plugins", "install", str(source), "--enable").returncode == 0
    (home / "config.yaml").write_text((home / "config.yaml").read_text() +
                                      "model:\n  provider: custom\n  default: fake-model\n"
                                      "  base_url: http://127.0.0.1:9/v1\n"
                                      "telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n"
                                      "    offer_version: 2\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", OPENAI_API_KEY="sk-fake")
    with Terminal.spawn([str(HERMES), *argv], env=env, cwd=tmp_path, columns=100, lines=30) as term:
        term.wait_text(chr(0x276F), timeout=120, screen_only=True)  # the composer glyph
        term.wait_idle(800, timeout=60)
        term.type("/shout hello there", per_key=0.01)
        term.press("enter")
        term.wait_text("HELLO THERE! via cli", timeout=60)
