"""Shapes found in long-lived real homes, rebuilt synthetically, each run through the real `hermes`.

Every case here is a home shape that made a display command refuse or misbehave on a copy of a real
home (`scripts/compat/homes.py`). The homes themselves are private, so each test builds the same
shape with invented values: the same stale file, the same legacy key, the same machine state.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERMES = Path(sys.executable).parent / "hermes"
HOLD = """
import fcntl, os, sys
fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)
fcntl.flock(fd, fcntl.LOCK_EX)
print("held", flush=True)
sys.stdin.read()
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def hermes(tmp_path: Path, *argv: str, home: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(home or tmp_path / "h"), "PATH": "/usr/bin:/bin",
           "NO_COLOR": "1"}
    return subprocess.run([str(HERMES), *argv], env=env, capture_output=True, text=True, timeout=60, check=False)


def two_profiles(tmp_path: Path) -> Path:
    root = tmp_path / "h"
    write(root / "config.yaml", "model: m-default\n")
    write(root / "profiles" / "work" / "config.yaml", "model: m-work\n")
    return root


def test_profile_list_ignores_a_live_host_gateway_launched_from_another_root(tmp_path: Path) -> None:
    """A machine runs a gateway for another Hermes root (a test home, a second tenant): its host record
    is per OS user, so every root sees it. It names no owner of this root's profiles (main 304cf75bbd),
    so the list is printed, with both gateways stopped."""
    two_profiles(tmp_path)
    locks = tmp_path / "u" / ".local" / "state" / "hermes" / "gateway-locks"
    locks.mkdir(parents=True)
    holder = subprocess.Popen([sys.executable, "-c", HOLD, str(locks / "host-gateway.lock")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline() == "held\n"
        record = {"role": "gateway", "home": str(tmp_path / "elsewhere"), "pid": holder.pid,
                  "createTime": time.time(), "startTime": 1, "bootEpoch": "", "protocolVersion": 1,
                  "profiles": ["default"]}
        write(locks / "host-gateway.json", json.dumps(record))
        os.chmod(locks / "host-gateway.json", 0o600)
        done = hermes(tmp_path, "profile", "list")
    finally:
        holder.communicate("")
    assert done.returncode == 0, done.stderr
    rows = [line.split() for line in done.stdout.splitlines() if "m-" in line]
    assert [row[-4:-2] for row in rows] == [["m-default", "stopped"], ["m-work", "stopped"]]


def test_profile_list_warns_of_a_shared_bot_beside_old_plugins(tmp_path: Path) -> None:
    """Both profiles hold the same bot token and both have a `plugins/` written for main's old plugin
    contract. This build does not load those, and plugin API 1 declares no platforms, so no plugin can
    make the token shareable: the collision warning is printed, and nothing is written."""
    root = two_profiles(tmp_path)
    for home in (root, root / "profiles" / "work"):
        write(home / ".env", "DISCORD_BOT_TOKEN=invented-token\n")
        write(home / "plugins" / "old-style" / "plugin.yaml", "name: old-style\n")
        write(home / "plugins" / "old-style" / "__init__.py", "def register(ctx):\n    pass\n")
    before = files(tmp_path)
    done = hermes(tmp_path, "profile", "list")
    assert done.returncode == 0, done.stderr
    assert "⚠ Profile 'work' shares its discord credential with default" in done.stdout
    assert files(tmp_path) == before


def test_status_on_a_long_lived_home_states_every_row_and_writes_nothing(tmp_path: Path) -> None:
    """The shapes `hermes status` refused on every real home: a Claude Code login under the account home,
    a credential pool, `providers:` and `custom_providers` entries, several keyed providers, a Webapp
    turned on in the root, an email address without the rest of the email settings, the webhook
    platform, and a model provider that is a plugin written for main's old plugin contract."""
    root = tmp_path / "h"
    write(tmp_path / "u" / ".claude" / ".credentials.json",
          json.dumps({"claudeAiOauth": {"accessToken": "invented-access", "expiresAt": 1}}))
    write(root / "config.yaml", "\n".join((
        "model: {provider: old-provider, default: invented-model}",
        "providers: {lab: {name: Lab Endpoint, base_url: 'http://127.0.0.1:9/v1'}}",
        "custom_providers: [{name: Side Box, base_url: 'http://127.0.0.1:8/v1'}]",
        "webapp: {enabled: true}",
        "platforms: {webhook: {enabled: true}, matrix: {enabled: false}}", "")))
    write(root / ".env", "OPENROUTER_API_KEY=sk-or-invented\nDEEPSEEK_API_KEY=sk-ds-invented\n"
                         "EMAIL_ADDRESS=someone@example.invalid\n")
    write(root / "auth.json", json.dumps({"version": 1, "providers": {}, "credential_pool": {
        "openrouter": [{"id": "a1", "label": "OPENROUTER_API_KEY", "auth_type": "api_key", "priority": 0,
                        "source": "env:OPENROUTER_API_KEY", "access_token": "sk-or-invented"}]}}))
    write(root / "plugins" / "old-provider" / "plugin.yaml", "name: old-provider\nkind: model-provider\n")
    write(root / "profiles" / "work" / "config.yaml", "model: {provider: openrouter, default: m}\n")
    write(root / "profiles" / "work" / ".env", "OPENROUTER_API_KEY=sk-or-invented\n")
    before = files(tmp_path)
    done = hermes(tmp_path, "status")
    work = hermes(tmp_path, "-p", "work", "status")
    assert (done.returncode, work.returncode) == (0, 0), done.stderr + work.stderr
    rows = {line.split(":", 1)[0].strip(): line.split(":", 1)[1].strip() for line in done.stdout.splitlines()
            if line.startswith("  ") and ":" in line}
    assert rows["Provider"].startswith("old-provider (a plugin written for the previous plugin API: not loaded")
    assert rows["Providers"] == "DeepSeek, OpenRouter, Anthropic, Lab Endpoint, Side Box"
    assert rows["Platforms"] == "webhook"  # a core platform by its id, as main's registry
    assert rows["Web"] == "gateway Webapp on (not served by this build's gateway yet)"
    work_rows = [line.split() for line in work.stdout.splitlines()]
    assert ["Providers:", "OpenRouter,", "Anthropic"] in work_rows
    assert any(row[:1] == ["Web:"] for row in work_rows)  # the root's Webapp serves the named profile too
    assert files(tmp_path) == before


def test_tools_list_and_config_check_with_saved_toolsets_and_old_plugins(tmp_path: Path) -> None:
    """A saved `platform_toolsets` naming a toolset of a plugin written for main's old contract and a
    retired toolset, an MCP server, and `plugins.disabled` naming a platform whose token is set. Both
    commands answer (they refused before), say which plugin is not loaded, and write nothing."""
    root = tmp_path / "h"
    write(root / "config.yaml", "\n".join((
        "platform_toolsets: {cli: [terminal, file, old-tools, gone-toolset, lab-mcp], telegram: [web]}",
        "mcp_servers: {lab-mcp: {url: 'http://127.0.0.1:9/mcp'}}",
        "plugins: {disabled: [platforms/matrix]}", "")))
    write(root / ".env", "MATRIX_ACCESS_TOKEN=invented\n")
    write(root / "plugins" / "old-tools" / "plugin.yaml", "name: old-tools\nprovides_tools: [a_tool]\n")
    before = files(tmp_path)
    listed = hermes(tmp_path, "tools", "list")
    checked = hermes(tmp_path, "config", "check")
    assert (listed.returncode, checked.returncode) == (0, 0), listed.stderr + checked.stderr
    assert "Not loaded (written for the previous plugin API): old-tools" in listed.stdout
    assert "  ✓ enabled  terminal  " in listed.stdout and "lab-mcp" in listed.stdout
    warnings = [line.strip() for line in checked.stdout.splitlines() if line.strip().startswith("⚠")]
    assert warnings == [
        "⚠ platform 'cli' references toolset 'old-tools' of a plugin that is not loaded (written for the previous "
        "plugin API; see `hermes plugins list`)",
        "⚠ platform 'cli' references unknown toolset 'gone-toolset' — did you mean 'hermes-cli'?",
        "⚠ platform plugin 'platforms/matrix' is disabled while its required credentials are configured. "
        "Run `hermes plugins enable platforms/matrix` if you want it active."]
    assert files(tmp_path) == before


def test_gateway_status_reports_a_stale_state_file_left_by_a_crashed_gateway(tmp_path: Path) -> None:
    """A real home's `gateway_state.json` still says running for a process that is long gone (the machine
    rebooted, the gateway was killed), with a platform that had failed for good. `gateway status` says
    so under "Recent gateway health", as main does, and leaves the file alone."""
    gone = subprocess.Popen(["true"])
    gone.wait()
    write(tmp_path / "h" / "config.yaml", "model: m\n")
    write(tmp_path / "h" / "gateway_state.json", json.dumps({
        "pid": gone.pid, "kind": "hermes-gateway", "start_time": 1, "gateway_state": "running",
        "updated_at": "2026-01-02T03:04:05+00:00",
        "platforms": {"matrix": {"state": "fatal", "error_message": "invented failure"},
                      "telegram": {"state": "connected"}}}))
    before = files(tmp_path)
    done = hermes(tmp_path, "gateway", "status")
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith(
        "✗ Gateway is not running\n\nRecent gateway health:\n  ⚠ matrix: invented failure\n"
        "  ⚠ Stale gateway_state.json: recorded state 'running' but the recorded process is gone "
        "(likely an ungraceful shutdown)\n\nTo start:\n")
    assert files(tmp_path) == before


def test_a_turn_on_a_provider_from_an_old_plugin_says_why(tmp_path: Path) -> None:
    """9 of 14 real profiles name, as `model.provider`, a provider that a plugin written for main's old
    plugin contract supplied. This build does not load it: the one-shot refuses in one line that says
    so and where to look, instead of only 'not served'."""
    root = tmp_path / "h"
    write(root / "config.yaml", "model: {provider: old-provider, default: invented-model}\n")
    write(root / "plugins" / "old-provider" / "plugin.yaml", "name: old-provider\nkind: model-provider\n")
    done = hermes(tmp_path, "-z", "hi")
    assert done.returncode == 1
    assert done.stderr == ("hermes: provider 'old-provider' is not served by this build (a plugin written for the "
                           "previous plugin API: not loaded; see `hermes plugins list`)\n")


def test_config_set_provider_over_a_block_with_its_own_endpoint(tmp_path: Path) -> None:
    """5 of 14 real profiles keep a `base_url` in `model:`; `config set model.provider` refused on them.
    As main (#113719, #40862): a route another known provider owns is cleared with a notice, one of
    unknown ownership is kept with a warning, and bare custom keeps its URL."""
    def switch(config: str, provider: str) -> tuple[str, str]:
        root = tmp_path / provider
        write(root / "config.yaml", config)
        done = hermes(tmp_path, "config", "set", "model.provider", provider, home=root)
        assert done.returncode == 0, done.stderr
        return done.stdout, (root / "config.yaml").read_text()

    out, text = switch("model:\n  provider: openrouter\n  base_url: https://openrouter.ai/api/v1\n  default: m\n",
                       "nous")
    assert "base_url" not in text and "  Cleared model.base_url (https://openrouter.ai/api/v1) — that route " \
        "belonged to openrouter, not nous." in out
    out, text = switch("model:\n  provider: openrouter\n  base_url: http://10.0.0.5:8000/v1\n  default: m\n",
                       "anthropic")
    assert "base_url: http://10.0.0.5:8000/v1" in text and out.splitlines()[-1].startswith(
        "⚠ model.base_url (http://10.0.0.5:8000/v1) was set under openrouter and still applies to anthropic")
    out, text = switch("model:\n  provider: nous\n  base_url: http://10.0.0.5:8000/v1\n  default: m\n", "custom")
    assert "base_url: http://10.0.0.5:8000/v1" in text and len(out.splitlines()) == 1
