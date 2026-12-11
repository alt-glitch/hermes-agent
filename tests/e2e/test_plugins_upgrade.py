"""A home written by `main`, with plugins written for `main`'s plugin API, through the real `hermes` process.

- A plugin Hermes ships a port of (claude-subscription-directsdk-experimental) keeps working: the port loads in
  its place, the turn goes through it to Claude Code (`fake_claude.py` stands in for the CLI), the profile's
  plugin setting reaches the CLI, and the user's plugin folder is left exactly as it was (`main` still finds it).
- A plugin with no port is never imported, and a provider it registered under another name is named with its
  plugin when a turn asks for it.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

HERMES = Path(sys.executable).with_name("hermes")
FAKE_CLAUDE = Path(__file__).with_name("fake_claude.py")
DIRECTSDK = "claude-subscription-directsdk-experimental"

# What `main`'s plugin folder holds that the port does not read: a manifest of the previous API and code that
# would fail loudly if anything imported it.
OLD_MANIFEST = f"name: {DIRECTSDK}\nkind: model-provider\nversion: 0.5.2\n"
OLD_CODE = "raise SystemExit('the previous-API plugin was imported')\n"


def run(home: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "CLAUDE_", "ANTHROPIC_"))}
    base.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="120", **(env or {}))
    return subprocess.run([str(HERMES), *args], env=base, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120, check=False, cwd=home.parent)


def tree_digest(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        digest.update(str(path.relative_to(folder)).encode())
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def fake_cli(tmp_path: Path, log: Path) -> Path:
    wrapper = tmp_path / "claude"
    wrapper.write_text(f"#!/bin/sh\nFAKE_CLAUDE_LOG={log} exec {sys.executable} {FAKE_CLAUDE} \"$@\"\n")
    wrapper.chmod(0o755)
    return wrapper


def test_a_shipped_port_stands_in_for_the_previous_api_plugin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    old = home / "plugins" / DIRECTSDK
    old.mkdir(parents=True)
    (old / "plugin.yaml").write_text(OLD_MANIFEST)
    (old / "__init__.py").write_text(OLD_CODE)
    (home / "config.yaml").write_text(
        f"model:\n  provider: {DIRECTSDK}\n  default: sonnet\n  base_url: process://{DIRECTSDK}\n"
        f"plugins:\n  enabled: [{DIRECTSDK}]\n  entries:\n    {DIRECTSDK}:\n      settings:\n"
        f"        claude_config_dir: {tmp_path / 'claude-login'}\n")
    before = tree_digest(old)
    log = tmp_path / "cli.jsonl"

    done = run(home, "-z", "Say hello.", env={"CLAUDE_SUBSCRIPTION_DIRECTSDK_COMMAND": str(fake_cli(tmp_path, log))})

    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "Hello from the fake Claude Code."
    sent = json.loads(log.read_text().splitlines()[0])
    assert sent["argv"][sent["argv"].index("--model") + 1] == "claude-sonnet-5-5[1m]"
    assert sent["frames"][-1]["message"]["content"] == [{"type": "text", "text": "Say hello."}]
    assert sent["env"]["steering"]["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude-login")
    assert sent["cwd_name"] == "workdir"
    assert (home / "plugin-data" / "claude-subscription-directsdk" / "workdir").is_dir()  # `main`'s folder
    assert tree_digest(old) == before

    shown = run(home, "plugins", "show", DIRECTSDK).stdout
    assert "Status: enabled" in shown
    assert "Source: port shipped with Hermes" in shown
    assert f"Stands in for: {old} (written for the previous plugin API" in shown


def test_a_provider_from_an_unported_plugin_is_named_with_its_plugin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    old = home / "plugins" / "old-gateway"
    old.mkdir(parents=True)
    (old / "plugin.yaml").write_text("name: old-gateway\nkind: model-provider\n")
    (old / "__init__.py").write_text(
        "raise SystemExit('imported')\nprofile = Profile(name=\"oldgw\", aliases=(\"og\",), api_mode=\"x\")\n")
    (home / "config.yaml").write_text("model:\n  provider: oldgw\n  default: some-model\n")

    done = run(home, "-z", "Say hello.")

    assert done.returncode == 1
    assert "provider 'oldgw' is not served by this build" in done.stderr
    assert "a plugin written for the previous plugin API: not loaded; see `hermes plugins list` (old-gateway)" \
        in done.stderr
