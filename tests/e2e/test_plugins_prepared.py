"""(1.6) An enabled plugin whose packages this build has not prepared gets them without a person's step, through
the real `hermes` process, pm, uv and a package index on loopback.

The profile is the one an upgrade leaves: the plugin installed and listed in `plugins.enabled` (as `main`'s config
had it), its pins never prepared here. `main` built them into its environment at `hermes update` and at the launch
that found it stale (`hermes_cli/venv_sync.py` `prepare_launch`, `pm/plugin_eviction.py`), so a user never ran a
command for it. Here: the next conversation start prepares them before its turn and the plugin's tool answers in
that same run; the update's step (`hermes update --prepare-plugins`, run by the new build) does every
profile. A pin that cannot be prepared never stops a start; it is recorded, said in `plugins list`, and retried on
`main`'s schedule (at once, then not again within 15 minutes) or as soon as what it is built from changes.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tests.e2e import fake_provider
from tests.e2e.test_plugins_requirements import HERMES, plugin, run
from tests.e2e.test_plugins_requirements import index as index

TOOL = """
[[tool]]
name = "dep_value"
description = "Say which hermes-test-dep is installed."
handler = "cli:tool"

[tool.parameters]
type = "object"
properties = {}
"""

TOOL_CODE = """

def tool(args, call) -> str:
    return "dep=" + hermes_test_dep.VALUE
"""


def upgraded(tmp_path: Path, index: str, *pins: str) -> Path:
    """A home holding the plugin enabled in config.yaml with its pins unprepared (as a profile `main` left)."""
    home = tmp_path / "home"
    home.mkdir()
    source = plugin(tmp_path, *pins)
    (source / "plugin.toml").write_text((source / "plugin.toml").read_text() + TOOL)
    (source / "cli.py").write_text((source / "cli.py").read_text() + TOOL_CODE)
    installed = run(home, index, "plugins", "install", str(source), "--no-deps")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    (home / "config.yaml").write_text("plugins:\n  enabled:\n  - packaged\n")
    return home


def oneshot(home: Path, index: str, tmp_path: Path, steps: list[dict]) -> tuple[subprocess.CompletedProcess[str],
                                                                                 list[dict]]:
    log = tmp_path / f"requests-{len(list(tmp_path.glob('requests-*')))}.jsonl"
    server = fake_provider.serve(steps, log)
    config = home / "config.yaml"
    kept = config.read_text()
    try:
        config.write_text(kept + f"model:\n  provider: custom\n  default: fake-model\n"
                                 f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        done = run(home, index, "-z", "What is installed?")
    finally:
        server.shutdown()
        server.server_close()
        config.write_text(kept)
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line] if log.exists() else []
    return done, bodies


def row(home: Path, index: str) -> dict[str, str]:
    listed = run(home, index, "plugins", "list", "--json")
    return next(r for r in json.loads(listed.stdout) if r["name"] == "packaged")


def test_the_next_start_prepares_an_enabled_plugins_packages_before_its_turn(tmp_path: Path, index: str) -> None:
    home = upgraded(tmp_path, index, "hermes-test-dep==1.0.0")
    listed = row(home, index)
    assert listed["status"] == "enabled"
    assert listed["description"] == ("not loaded: needs hermes-test-dep==1.0.0. Run `hermes plugins enable packaged` "
                                     "to prepare them.")

    steps = [{"tool_calls": [{"name": "dep_value", "arguments": {}}]}, {"text": "Done."}]
    first, bodies = oneshot(home, index, tmp_path, steps)
    assert first.returncode == 0, first.stdout + first.stderr
    assert "Preparing packaged's Python packages (hermes-test-dep==1.0.0)…\n✓ packaged's Python packages are " \
           "ready.\n" in first.stderr
    tool_rows = [m for m in bodies[-1]["messages"] if m["role"] == "tool"]
    assert tool_rows and tool_rows[-1]["content"] == "dep=hermes-test-dep-1.0.0"   # loaded in that same run

    again, _ = oneshot(home, index, tmp_path, [{"text": "Hi."}])
    assert again.returncode == 0, again.stderr
    assert "Preparing" not in again.stderr   # the record says this build prepared it: nothing to do
    assert row(home, index)["description"] == ""

    shutil.rmtree(home / "environments" / "plugin-packaged")   # gone since (by hand, a disk cleanup)
    rebuilt = run(home, index, "update", "--prepare-plugins")
    assert "✓ packaged's Python packages are ready." in rebuilt.stdout, rebuilt.stdout + rebuilt.stderr


def test_the_updates_step_prepares_every_profile(tmp_path: Path, index: str) -> None:
    home = upgraded(tmp_path, index, "hermes-test-dep==1.0.0")
    other = home / "profiles" / "work"
    other.mkdir(parents=True)
    installed = run(other, index, "plugins", "install", str(tmp_path / "packaged"), "--no-deps")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    (other / "config.yaml").write_text("plugins:\n  enabled:\n  - packaged\n")

    done = run(home, index, "update", "--prepare-plugins")
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("✓ packaged's Python packages are ready.") == 2
    for profile in (home, other):
        used = run(profile, index, "packaged")
        assert used.stdout.strip() == "value=hermes-test-dep-1.0.0", used.stdout + used.stderr


def test_a_failure_is_recorded_and_retried_on_mains_schedule(tmp_path: Path, index: str) -> None:
    home = upgraded(tmp_path, index, "hermes-test-greedy==1.0.0")
    for _ in range(2):   # main retries a first failure at once
        tried = run(home, index, "update", "--prepare-plugins")
        assert tried.returncode == 0, tried.stdout + tried.stderr
        assert "Preparing packaged's Python packages (hermes-test-greedy==1.0.0)…" in tried.stdout
        assert "⚠ packaged stays off until its packages are prepared:" in tried.stdout
        assert "Run `hermes plugins enable packaged` to try again." in tried.stdout
    waited = run(home, index, "update", "--prepare-plugins")
    assert waited.returncode == 0 and waited.stdout == ""   # then not again within 15 minutes
    record = json.loads((home / "environments" / "plugin-preparation.json").read_text())
    assert record["failed"]["packaged"]["attempts"] == 2
    listed = row(home, index)
    assert listed["status"] == "enabled"
    assert listed["description"].startswith("not loaded: needs hermes-test-greedy==1.0.0; the last try failed: ")
    started, _ = oneshot(home, index, tmp_path, [{"text": "Hi."}])
    assert started.returncode == 0, started.stderr    # a start goes on without the plugin
    assert "Preparing" not in started.stderr

    explicit = run(home, index, "plugins", "enable", "packaged")   # a person's step always tries
    assert explicit.returncode == 1
    assert "packaged was not enabled: its Python packages could not be prepared" in explicit.stdout

    manifest = home / "plugins" / "packaged" / "plugin.toml"   # what it is built from changes: tried afresh
    manifest.write_text(manifest.read_text().replace("hermes-test-greedy==1.0.0", "hermes-test-dep==1.0.0"))
    fixed = run(home, index, "update", "--prepare-plugins")
    assert "✓ packaged's Python packages are ready." in fixed.stdout, fixed.stdout + fixed.stderr
    assert json.loads((home / "environments" / "plugin-preparation.json").read_text())["failed"] == {}


GATEWAY_START = ("import os; from hermes.core.home import Home; from hermes.plugins import prepare_at_start; "
                 "prepare_at_start(Home.at(os.environ['HERMES_HOME']), os.environ, server=True)")


def test_a_gateway_start_does_not_repeat_a_build_that_just_failed(tmp_path: Path, index: str) -> None:
    """`main`'s #145470: the gateway an update restarts must not redo, before it serves, the build the update just
    failed (`venv_sync.dependency_sync_failed`). A terminal start still retries a first failure at once."""
    home = upgraded(tmp_path, index, "hermes-test-greedy==1.0.0")
    failed = run(home, index, "update", "--prepare-plugins")
    assert "⚠ packaged stays off" in failed.stdout, failed.stdout + failed.stderr
    record = home / "environments" / "plugin-preparation.json"
    before = json.loads(record.read_text())["failed"]["packaged"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") or k == "HERMES_RUNTIME_DIR"}
    env.update(HERMES_HOME=str(home), UV_DEFAULT_INDEX=index, UV_OFFLINE="0")
    gateway = subprocess.run([sys.executable, "-c", GATEWAY_START], env=env, capture_output=True, text=True,
                             timeout=600, check=False)
    assert gateway.returncode == 0, gateway.stderr
    assert json.loads(record.read_text())["failed"]["packaged"] == before   # not tried again
    terminal = run(home, index, "update", "--prepare-plugins")
    assert "Preparing packaged's Python packages" in terminal.stdout
    assert json.loads(record.read_text())["failed"]["packaged"]["attempts"] == 2


def test_a_profile_another_backend_maintains_is_left_to_it(tmp_path: Path, index: str) -> None:
    """A home with an ownership marker (a plugin runs its backend elsewhere) is not prepared here, as the config
    upgrade and the gateway leave it (`hermes.core.profiles.ownership`)."""
    from hermes.core.profiles.ownership import FOLDER

    home = upgraded(tmp_path, index, "hermes-test-dep==1.0.0")
    (home / FOLDER).mkdir(parents=True)
    (home / FOLDER / "default.json").write_text('{"plugin": "elsewhere"}')
    done = run(home, index, "update", "--prepare-plugins")
    assert done.returncode == 0 and "Preparing" not in done.stdout, done.stdout + done.stderr
    assert not (home / "environments" / "plugin-packaged").exists()


def test_two_starts_at_once_build_once(tmp_path: Path, index: str) -> None:
    home = upgraded(tmp_path, index, "hermes-test-dep==1.0.0")
    keep = ("HERMES_RUNTIME_DIR",)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") or k in keep}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", UV_DEFAULT_INDEX=index, UV_OFFLINE="0")
    starts = [subprocess.Popen([str(HERMES), "update", "--prepare-plugins"], env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(2)]
    said = [start.communicate(timeout=600)[0] for start in starts]
    assert all(start.returncode == 0 for start in starts), said
    assert sum(text.count("Preparing packaged's Python packages") for text in said) == 1, said
    generations = [p for p in (home / "environments" / "plugin-packaged").iterdir() if p.is_dir()]
    assert len(generations) == 1, generations
