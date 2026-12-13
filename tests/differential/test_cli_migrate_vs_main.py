"""`hermes migrate`, `hermes migrate openclaw`, `hermes migrate claude-code`, `hermes migrate codex`,
`hermes migrate cursor`, `hermes migrate grok-bot`, `hermes migrate openbot`, `hermes migrate xai` and
`hermes migrate relay` run by both executables on generated homes: output, exit code and the files left.

The six agent importers are the `agent-importers` catalog plugin's `hermes import-agent`; both homes get a
stand-in of that plugin, written for each side's plugin API, that prints the arguments and home it was run
with, so the comparison is of what `hermes migrate` decides and passes on. The plugin is enabled beforehand
and lazy installs are off on both sides: `main`'s first enable builds a plugin runtime and fetches default
plugins from the network (gigabytes in a scratch home), which is not what these commands do.
"""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from main_tree import hermes, launcher, requires_main

from hermes.core.config.yaml import parse

pytestmark = requires_main

# Compared above with a stand-in plugin for each side's API: the importers themselves are left out of this
# version (operator, 2026-12-13; `test_agent_import_is_left_out_and_says_so`), so on a real home these say that
# plainly. The ledger reads them as not at parity.
PENDING_CLI = frozenset({"hermes migrate", "hermes migrate openclaw", "hermes migrate claude-code",
                         "hermes migrate codex", "hermes migrate cursor", "hermes migrate grok-bot",
                         "hermes migrate openbot"})

_MAIN_PLUGIN = {
    "plugin.yaml": "name: agent-importers\nlabel: Agent Importers\nkind: standalone\nversion: 1.2.3\n"
                   "description: stand-in\nprovides_tools: []\nprovides_hooks: []\n",
    "__init__.py": '''import os, sys
from .stub import arguments, report
def register(ctx):
    ctx.register_cli_command(name="import-agent", help="stand-in", description="stand-in",
                             setup_fn=arguments, handler_fn=lambda args: sys.exit(report(args)))
''',
}
_REWRITE_PLUGIN = {
    "plugin.toml": '[plugin]\nid = "agent-importers"\nname = "Agent Importers"\nversion = "1.2.3"\napi = 1\n'
                   'description = "stand-in"\n\n[[cli]]\nname = "import-agent"\nhelp = "stand-in"\n'
                   'arguments = "stub:arguments"\nhandler = "stub:run"\n',
}
_STUB = '''import os


def arguments(p):
    p.add_argument("agent")
    for flag in ("--dry-run", "--overwrite", "--yes", "--activate-routines", "--migrate-secrets", "--from-setup"):
        p.add_argument(flag, action="store_true")
    p.add_argument("--source")
    p.add_argument("--bot", action="append")


def report(args):
    shown = {k: v for k, v in sorted(vars(args).items()) if k in (
        "agent", "dry_run", "overwrite", "yes", "activate_routines", "migrate_secrets", "from_setup", "source", "bot")}
    print("import-agent", shown, "home", os.environ.get("HERMES_HOME"))
    return int(os.environ.get("STUB_EXIT", "0"))


def run(args, ctx):
    return report(args)
'''


def _home(root: Path, side: str, *, config: str = "", plugin: bool = True) -> Path:
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    (root / "user").mkdir(exist_ok=True)
    enabled = "plugins:\n  enabled:\n    - agent-importers\n" if plugin else ""
    (home / "config.yaml").write_text("_config_version: 57\n" + enabled + config)
    if plugin:
        target = home / "plugins" / "agent-importers"
        target.mkdir(parents=True)
        for name, text in {**(_MAIN_PLUGIN if side == "main" else _REWRITE_PLUGIN), "stub.py": _STUB}.items():
            (target / name).write_text(text)
    return home


def _run(root: Path, side: str, *args: str, stdin: str = "", env: dict[str, str] | None = None,
         ) -> tuple[int, str, str]:
    home = root / "home"
    base = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "NO_COLOR": "1", "TZ": "UTC",
            "HERMES_DISABLE_LAZY_INSTALLS": "1", **(env or {})}
    if side == "main":
        exe = [str(launcher()), str(hermes())]
        base.update(BENCH_HOME=str(home), BENCH_CWD=str(root))
    else:
        exe = [str(Path(sys.executable).with_name("hermes"))]
        base.update(HERMES_HOME=str(home))
    proc = subprocess.run([*exe, *args], env=base, cwd=root, timeout=120, input=stdin, text=True,
                          capture_output=True)
    return proc.returncode, proc.stdout.replace(str(root), "$ROOT"), proc.stderr.replace(str(root), "$ROOT")


def _both(tmp: Path, *args: str, dirs: tuple[str, ...] = (), config: str = "", plugin: bool = True,
          stdin: str = "", env: dict[str, str] | None = None) -> tuple[tuple[int, str, str], ...]:
    out = []
    for side in ("main", "rewrite"):
        root = tmp / side
        _home(root, side, config=config, plugin=plugin)
        for d in dirs:
            target = root / "user" / d
            if "*" in d or d.endswith(".json"):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("{}")
            else:
                target.mkdir(parents=True, exist_ok=True)
        out.append(_run(root, side, *args, stdin=stdin, env=env))
    return tuple(out)


AGENT_RUNS = [
    ["migrate", "claude-code"],
    ["migrate", "claude-code", "--dry-run", "--overwrite", "-y", "--source", "~/.claude"],
    ["migrate", "codex", "--dry-run"],
    ["migrate", "codex", "--overwrite", "--yes", "--source", "/srv/codex"],
    ["migrate", "cursor", "--overwrite", "-y", "--source", "~/cursor-home"],
    ["migrate", "cursor", "--dry-run"],
    ["migrate", "openclaw", "--migrate-secrets", "--dry-run"],
    ["migrate", "openclaw", "--yes", "--overwrite", "--source", "/srv/claw"],
    ["migrate", "grok-bot", "--bot", "Ada", "--bot", "Bo", "--activate-routines"],
    ["migrate", "grok-bot", "--dry-run", "--overwrite", "--yes", "--source", "~/Downloads/grok-bot-export.json"],
    ["migrate", "openbot", "--source", "~/OpenBot/Agents", "--dry-run", "--yes"],
    ["migrate", "openbot", "--overwrite", "--activate-routines", "--bot", "Scout"],
]


@pytest.mark.parametrize("args", AGENT_RUNS)
def test_named_agent_runs_the_plugin_import(tmp_path: Path, args: list[str]) -> None:
    main, ours = _both(tmp_path, *args)
    assert main[0] == 0 and "import-agent" in main[1], main
    assert ours == main


@pytest.mark.parametrize("code", ["3", "1"])
def test_a_failed_import_is_reported_and_fails_the_command(tmp_path: Path, code: str) -> None:
    main, ours = _both(tmp_path, "migrate", "codex", env={"STUB_EXIT": code})
    assert main[0] == 1 and "stopped with errors" in main[1], main
    assert ours == main


def test_named_profile_imports_into_that_profile(tmp_path: Path) -> None:
    outs = []
    for side in ("main", "rewrite"):
        root = tmp_path / side
        _home(root, side, plugin=False)
        work = root / "home" / "profiles" / "work"
        work.mkdir(parents=True)
        (work / "config.yaml").write_text("_config_version: 57\nplugins:\n  enabled:\n    - agent-importers\n")
        target = work / "plugins" / "agent-importers"
        target.mkdir(parents=True)
        for name, text in {**(_MAIN_PLUGIN if side == "main" else _REWRITE_PLUGIN), "stub.py": _STUB}.items():
            (target / name).write_text(text)
        outs.append(_run(root, side, "-p", "work", "migrate", "codex"))
    assert "profiles/work" in outs[0][1], outs[0]
    assert outs[1] == outs[0]


def test_sticky_profile_does_not_redirect_the_root_import(tmp_path: Path) -> None:
    outs = []
    for side in ("main", "rewrite"):
        root = tmp_path / side
        _home(root, side)
        (root / "home" / "profiles" / "work").mkdir(parents=True)
        (root / "home" / "profiles" / "work" / "config.yaml").write_text("_config_version: 57\n")
        (root / "home" / "active_profile").write_text("work\n")
        outs.append(_run(root, side, "-p", "default", "migrate", "cursor"))
    assert "home $ROOT/home\n" in outs[0][1], outs[0]
    assert outs[1] == outs[0]


@pytest.mark.parametrize(("dirs", "env", "stdin"), [
    ((), None, ""),                                                     # nothing found
    ((".claude", ".codex"), {"HERMES_NONINTERACTIVE": "1"}, ""),         # found, nobody to ask
    ((".cursor",), None, ""),                                           # one found, closed stdin: yes
    ((".claude", ".codex"), None, ""),                                  # two: the checklist keeps both
    ((".openclaw", ".claude", "Downloads/grok-bot-export-1.json"), None, ""),  # "any of them"
    ((".moltbot",), None, "n\n"),                                       # declined
    ((".config/OpenBot",), None, "maybe\ny\n"),                         # asked again, then yes
])
def test_bare_migrate_offers_what_it_finds(tmp_path: Path, dirs: tuple[str, ...], env: dict[str, str] | None,
                                           stdin: str) -> None:
    main, ours = _both(tmp_path, "migrate", dirs=dirs, env=env, stdin=stdin)
    assert main[0] == 0
    assert ours == main


# -- xai -----------------------------------------------------------------------------------------------

XAI_CONFIGS = [
    "",
    "auxiliary:\n  vision:\n    model: grok-4-fast-non-reasoning  # keep me\n    provider: xai\n"
    "delegation:\n  model: \"XAI/Grok-Code-Fast-1\"\n",
    "auxiliary:\n  title_generation:\n    model: x-ai/grok-3\n  compression:\n    model: grok-4.3\n"
    "tts:\n  xai:\n    model: grok-4-0709\nplugins:\n  image_gen:\n    xai:\n      model: grok-imagine-image-pro\n",
    "delegation:\n  model: grok-4-1-fast-non-reasoning\n  reasoning_effort: high\n",
    "auxiliary: [1, 2]\ndelegation: off\n",
]


@pytest.mark.parametrize("config", XAI_CONFIGS)
@pytest.mark.parametrize("args", [["migrate", "xai"], ["migrate", "xai", "--apply"],
                                  ["migrate", "xai", "--apply", "--no-backup"]])
def test_xai_scan_and_rewrite(tmp_path: Path, config: str, args: list[str]) -> None:
    results = _both(tmp_path, *args, config=config, plugin=False)
    assert results[1][0] == results[0][0]
    assert _xai_lines(results[1][1]) == _xai_lines(results[0][1])
    trees, backups, modes = [], [], []
    for side in ("main", "rewrite"):
        home = tmp_path / side / "home"
        trees.append(parse((home / "config.yaml").read_text()))
        kept = (home / "backups" / "config").glob("*.pre-migrate-xai.*")
        backups.append(sorted(p.name.rsplit(".", 1)[0] for p in kept))
        modes.append(os.stat(home / "config.yaml").st_mode & 0o007)
        if "# keep me" in config:
            assert "# keep me" in (home / "config.yaml").read_text()
    assert trees[1] == trees[0]
    assert backups[1] == backups[0]
    assert modes[1] == modes[0]


def _xai_lines(out: str) -> list[str]:
    """The report with the backup's timestamp (a second apart between two runs) cut off."""
    return [line.rsplit(".", 1)[0] if "Backup:" in line else line for line in out.splitlines()]


def test_xai_main_model_is_scanned_where_it_lives(tmp_path: Path) -> None:
    """`main` scanned `principal.model`, a key no config has; the rewrite scans `model.default` (REASONS.md)."""
    config = "model:\n  default: grok-4-fast-non-reasoning\n  provider: xai\n"
    main, ours = _both(tmp_path, "migrate", "xai", "--apply", config=config, plugin=False)
    assert "No retired xAI models" in main[1]
    assert "model.default: 'grok-4-fast-non-reasoning'" in ours[1]
    tree = parse((tmp_path / "rewrite" / "home" / "config.yaml").read_text())
    assert tree["model"] == {"default": "grok-4.3", "provider": "xai"}
    assert tree["agent"] == {"reasoning_effort": "none"}


# -- relay ---------------------------------------------------------------------------------------------

RELAY_ENVS = [
    None,
    "OPENAI_API_KEY=sk-1\n",
    "HERMES_NEMO_RELAY_ATIF_AGENT_NAME=x\n",
    "HERMES_NEMO_RELAY_ATIF_ENABLED=1\nHERMES_NEMO_RELAY_PLUGINS_TOML=/x.toml\n",
    "export HERMES_NEMO_RELAY_ATIF_ENABLED=1\nHERMES_NEMO_RELAY_ATIF_AGENT_NAME=\"My Bot\"\nOTHER=1",
    "HERMES_NEMO_RELAY_ATOF_ENABLED=true\nHERMES_NEMO_RELAY_ATOF_MODE=OVERWRITE\n"
    "HERMES_NEMO_RELAY_ATOF_OUTPUT_DIRECTORY=/tmp/a b\n",
    "HERMES_NEMO_RELAY_ATIF_ENABLED=yes\nHERMES_NEMO_RELAY_ATIF_OUTPUT_DIRECTORY=/o\n"
    "HERMES_NEMO_RELAY_ATIF_AGENT_VERSION=2\nHERMES_NEMO_RELAY_ATOF_ENABLED=on\nHERMES_NEMO_RELAY_ATOF_FILENAME=f.jsonl\n"
    "HERMES_NEMO_RELAY_ATIF_MODEL_NAME=m\nHERMES_NEMO_RELAY_ATIF_FILENAME_TEMPLATE=t-{session_id}.json\n",
]


@pytest.mark.parametrize("dotenv", RELAY_ENVS)
@pytest.mark.parametrize("args", [["migrate", "relay"], ["migrate", "relay", "--no-validate"],
                                  ["migrate", "relay", "--all-profiles"]])
def test_relay_env_becomes_plugins_toml(tmp_path: Path, dotenv: str | None, args: list[str]) -> None:
    results, files = [], []
    for side in ("main", "rewrite"):
        root = tmp_path / side
        home = _home(root, side, plugin=False)
        work = home / "profiles" / "work"
        work.mkdir(parents=True)
        (work / "config.yaml").write_text("_config_version: 57\n")
        (work / ".env").write_text("HERMES_NEMO_RELAY_ATOF_ENABLED=1\n")
        if dotenv is not None:
            (home / ".env").write_text(dotenv)
        results.append(_run(root, side, *args))
        left = {}
        for base in (home, work):
            for name in (".env", "relay-plugins.toml"):
                path = base / name
                if path.exists():
                    left[f"{base.name}/{name}"] = path.read_text().replace(str(root), "$ROOT")
        files.append(left)
    assert results[1] == results[0]
    assert files[1] == files[0]
    for text in (v for k, v in files[1].items() if k.endswith(".toml")):
        tomllib.loads(text)


@pytest.mark.parametrize("installed", [False, True])
def test_agent_import_is_left_out_and_says_so(tmp_path: Path, installed: bool) -> None:
    """Left out of this version (operator, 2026-12-13): without an importer plugin for this API (none at all, or
    `main`'s catalog plugin still in the profile), `hermes migrate <agent>` and the bare offer say so plainly,
    install nothing from the catalog, and leave the other agent's files and `main`'s plugin folder untouched."""
    home = _home(tmp_path, "rewrite", plugin=False)
    (tmp_path / "user" / ".codex").mkdir(parents=True)
    (tmp_path / "user" / ".codex" / "config.toml").write_text("model = 'x'\n")
    if installed:
        for name, text in {**_MAIN_PLUGIN, "stub.py": _STUB}.items():
            (home / "plugins" / "agent-importers").mkdir(parents=True, exist_ok=True)
            (home / "plugins" / "agent-importers" / name).write_text(text)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    plain = ("Importing other agents is not available in this version of Hermes, so nothing was imported; the "
             "other agent's files are left as they are.")
    code, out, err = _run(tmp_path, "rewrite", "migrate", "codex", "--dry-run")
    assert code == 1 and plain in out and "Traceback" not in err, (out, err)
    code, out, err = _run(tmp_path, "rewrite", "migrate", env={"HERMES_NONINTERACTIVE": "1"})
    assert code == 0 and out == f"  Found: Codex CLI. {plain}\n", (out, err)
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before
    assert (tmp_path / "user" / ".codex" / "config.toml").read_text() == "model = 'x'\n"

