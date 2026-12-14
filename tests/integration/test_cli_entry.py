"""The real `hermes` process: argv in, exit code, stdout and stderr out.

Built commands match the golden capture from `main`; a command this build does not have yet says
so on one line with its own exit code while its help page still renders; the entry's own errors
(unknown command, bad profile, a settings change under `--ignore-user-config`) read as `main`'s;
container mode replaces the process with the same argv run in the container.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NEW = Path(sys.executable).parent / "hermes"
CAPTURE_ENV = {"COLUMNS": "100", "LINES": "50", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC",
               "HERMES_NO_UPDATE_CHECK": "1"}
NOT_BUILT = 69


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "PYTHON", "__HERMES"))}
    env.update(CAPTURE_ENV)
    env.update(extra)
    return env


# What every command writes, as `main`'s does: the home's log files (`hermes_logging.setup_logging`), and no
# profile, config or state.
ONLY_LOGS = ["logs", "logs/agent.log", "logs/errors.log"]


def _written(home: Path) -> list[str]:
    return sorted(path.relative_to(home).as_posix() for path in home.rglob("*"))


def run(args: list[str], home: Path, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(NEW), *args], env=clean_env(HERMES_HOME=str(home), **extra), cwd=REPO,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)


def test_all_command_tables_load_without_importing_any_handler(tmp_path: Path) -> None:
    # In a fresh interpreter even an indirect import of a handler is visible.
    inspect = """
import sys
from hermes.cli import parser, table

specs = [table.ROOT]
for command in table.COMMANDS:
    specs.extend(parser.module_nodes(command.module).values())
modules = {target.partition(':')[0] for spec in specs
           for target in (spec.handler, *spec.flags.values()) if target}
print(*sorted(modules.intersection(sys.modules)))
"""
    result = subprocess.run([sys.executable, "-I", "-c", inspect], env=clean_env(HERMES_HOME=str(tmp_path)),
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert not result.stdout.strip()


@pytest.fixture
def capture_home():
    """A home spelled like the capture harness's (help text wraps by its length)."""
    root = Path("/tmp/hermes-contract")
    root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="h", dir=root))
    (run_dir / "home").mkdir()
    yield run_dir / "home"
    shutil.rmtree(run_dir, ignore_errors=True)


def golden(section: str, name: str) -> str:
    """`main`'s captured output, or the intended copy where `contracts/intended/REASONS.md` records a deliberate
    difference (as `scripts/contracts/capture.py check` compares)."""
    intended = REPO / "contracts" / "intended" / section / name
    text = (intended if intended.is_file() else REPO / "contracts" / section / name).read_text()
    return text.split("\n", 2)[2] if section == "outputs" else text


GOLDEN = {
    "config path": ("outputs", "config-path.txt"),
    "config env-path": ("outputs", "config-env-path.txt"),
    "completion bash": ("outputs", "completion-bash.txt"),
    "completion zsh": ("outputs", "completion-zsh.txt"),
    "completion fish": ("outputs", "completion-fish.txt"),
    "--help": ("cli", "hermes.txt"),
    "config --help": ("cli", "hermes__config.txt"),
    "cron list --help": ("cli", "hermes__cron__list.txt"),
    "mcp add --help": ("cli", "hermes__mcp__add.txt"),
    "desktop --help": ("cli", "hermes__desktop.txt"),
}


@pytest.mark.parametrize("command", sorted(GOLDEN))
def test_output_matches_main(command: str, capture_home: Path) -> None:
    proc = run(command.split(), capture_home)
    assert proc.returncode == 0, proc.stderr
    out = "\n".join(line.rstrip() for line in proc.stdout.replace(str(capture_home), "$HERMES_HOME").splitlines())
    assert out + "\n" == golden(*GOLDEN[command])


def _unbuilt(*, group: bool) -> list[str] | None:
    """The first command path in the table whose handler is the not-built one and that runs with no
    further words (a leaf without required positionals, or a group's bare form); None when every such
    path is built. Chosen from the table so the example moves on as commands get built."""
    from hermes.cli import parser, table
    from hermes.cli.spec import Arg, Sub

    for row in table.COMMANDS:
        for path, spec in parser.module_nodes(row.module).items():
            has_sub = any(isinstance(a, Sub) for a in spec.arguments)
            required = any(isinstance(a, Arg) and not a.flags[0].startswith("-")
                           and a.options.get("nargs") not in ("?", "*") for a in spec.arguments)
            if spec.handler is None and has_sub == group and not required and path[0] not in {"pm", "dashboard"}:
                return list(path)
    return None


@pytest.mark.parametrize("argv, what", [
    ("leaf", None),
    # Every chat flag now reaches the UI (tests/e2e/test_cli_tui.py) except the run budget, which the
    # agent has not built: it must still refuse before starting the backend.
    (["chat", "--tui", "--model", "m", "--run-budget", "5"], "hermes --run-budget"),
    ("group", None),
])
def test_a_command_not_built_says_so_and_writes_nothing(argv: list[str] | str, what: str | None,
                                                        tmp_path: Path) -> None:
    if isinstance(argv, str):
        found = _unbuilt(group=argv == "group")
        if found is None:
            pytest.skip(f"every {argv} command path in the table is built: nothing left to say is not built")
        argv, what = found, "hermes " + " ".join(found)
    home = tmp_path / "home"
    home.mkdir()
    # Reach the launch checks after the first-run guard, without writing a profile.
    proc = run(argv, home, OPENAI_BASE_URL="http://127.0.0.1:9/v1")
    assert (proc.returncode, proc.stdout) == (NOT_BUILT, "")
    assert proc.stderr == f"`{what}` is not in this build of Hermes yet.\n"
    assert _written(home) == ONLY_LOGS


@pytest.mark.parametrize("argv", [[], ["--tui", "--model", "m"]])
def test_unconfigured_chat_without_a_terminal_explains_setup(argv: list[str], tmp_path: Path) -> None:
    env = {**CAPTURE_ENV, "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path), "PATH": os.environ["PATH"]}
    proc = subprocess.run([str(NEW), *argv], cwd=REPO, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert (proc.returncode, proc.stderr) == (1, "")
    assert "No interactive TTY detected for the first-run setup prompt." in proc.stdout
    assert "Run 'hermes setup' in an interactive terminal" in proc.stdout
    assert "Run setup now?" not in proc.stdout
    assert _written(tmp_path) == ONLY_LOGS


def test_unknown_commands_get_three_lines(tmp_path: Path) -> None:
    proc = run(["confg"], tmp_path)
    assert (proc.returncode, proc.stdout) == (2, "")
    assert proc.stderr == ("hermes: 'confg' is not a `hermes` command.\nDid you mean: config, cron?\n"
                           "Run `hermes --help` to see all commands.\n")
    nested = run(["config", "bogus"], tmp_path)
    assert (nested.returncode, nested.stderr) == (2, "hermes config: 'bogus' is not a `hermes config` command.\n"
                                                     "Run `hermes config --help` to see all commands.\n")
    plugin = run(["byterover"], tmp_path)
    assert "The 'byterover' memory plugin is not installed. Install it with: hermes plugins install byterover\n" \
        in plugin.stderr
    left_out = run(["honcho"], tmp_path)  # operator, 2026-12-13: external memory providers left out of v1.0
    assert "The Honcho memory provider is not available in this version of Hermes" in left_out.stderr


def test_profile_errors(tmp_path: Path) -> None:
    refused = run(["-p", "Work Bot", "config", "path"], tmp_path)
    assert (refused.returncode, refused.stdout) == (2, "")
    assert refused.stderr.endswith("Then run `hermes profile create work-bot`.\n"
                                   "Run `hermes profile list` to see your profiles.\n")
    missing = run(["-p", "nope", "config", "path"], tmp_path)
    assert (missing.returncode, missing.stderr) == (
        1, "Error: Profile 'nope' does not exist. Create it with: hermes profile create nope\n")
    (tmp_path / "active_profile").write_text("gone\n")
    stale = run(["config", "path"], tmp_path)
    assert (stale.returncode, stale.stderr) == (
        1, "Error: Saved profile 'gone' no longer exists. Switch back with: hermes profile use default\n")


@pytest.mark.parametrize("argv, refused", [
    (["--ignore-user-config", "config", "set", "model", "x"], True),
    (["--safe-mode", "profile", "list"], True),
    (["--ignore-user-config", "config", "path"], False),
    (["--safe-mode", "completion", "bash"], False),
])
def test_settings_commands_refuse_while_config_is_ignored(argv: list[str], refused: bool, tmp_path: Path) -> None:
    proc = run(argv, tmp_path)
    if refused:
        assert (proc.returncode, proc.stdout) == (1, "")
        assert proc.stderr == ("Error: config.yaml is ignored in this run (--ignore-user-config, --safe-mode): "
                               "start Hermes without it to change settings\n")
    else:
        assert proc.returncode == 0, proc.stderr
    env_form = subprocess.run([str(NEW), *[a for a in argv if not a.startswith("--")]], cwd=REPO, text=True,
                              env=clean_env(HERMES_HOME=str(tmp_path), HERMES_IGNORE_USER_CONFIG="1"),
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    assert (env_form.returncode == 1) == refused


@pytest.mark.skipif(sys.platform == "win32", reason="NixOS container mode is POSIX only")
def test_container_mode_runs_the_same_argv_in_the_container(tmp_path: Path) -> None:
    home, tools = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    tools.mkdir()
    record = tmp_path / "argv"
    docker = tools / "docker"
    docker.write_text(f'#!/bin/sh\n[ "$1" = inspect ] && exit 0\nprintf "%s\\n" "$@" > {record}\n')
    docker.chmod(docker.stat().st_mode | stat.S_IEXEC)
    (home / ".container-mode").write_text("backend=docker\ncontainer_name=box\nexec_user=me\nhermes_bin=/x/hermes\n")
    proc = run(["-p", "default", "status", "--deep"], home, PATH=f"{tools}:/usr/bin:/bin", TERM="xterm", COLORTERM="",
               LANG="")
    assert proc.returncode == 0, proc.stderr
    assert record.read_text().split("\n")[:-1] == [
        "exec", "-i", "-u", "me", "-e", "TERM=xterm", "-e", "LC_ALL=C.UTF-8", "box", "/x/hermes",
        "-p", "default", "status", "--deep"]
    (home / ".container-mode").write_text("backend=rm -rf\n")
    bad = run(["status"], home, PATH=f"{tools}:/usr/bin:/bin")
    assert bad.returncode == 1 and "has backend='rm -rf', which container routing does not accept" in bad.stderr


def test_pm_runs_its_own_command_line(capture_home: Path) -> None:
    """`hermes pm ...` hands the rest of argv to `pm.cli` (the pm lead's package); until it lands
    the command says it is not in this build."""
    import importlib.util

    proc = run(["pm", "--help"], capture_home)
    if importlib.util.find_spec("pm") is None:
        assert (proc.returncode, proc.stderr) == (NOT_BUILT, "`hermes pm` is not in this build of Hermes yet.\n")
    else:
        assert (proc.returncode, proc.stdout) == (0, golden("outputs", "pm-help.txt"))
