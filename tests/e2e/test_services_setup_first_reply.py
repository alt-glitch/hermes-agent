"""A brand-new user, from the first `hermes` to the first reply, on a key-based provider.

The real `hermes` in a pseudo-terminal on an empty home: the first-run offer ("Run setup now?"), the
chooser ("Use my own API key"), a provider that asks for its base URL (DeepSeek), the key typed without
echo, the fake provider's URL as the base URL, the first model, the effort, the primer, the
shared-metrics offer. Then `hermes -z` answers through the route setup wrote, with the typed key on
the wire, and the key is in `.env` only.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.e2e import fake_provider
from tests.e2e.repl_pty import Terminal

REPO = Path(__file__).resolve().parents[2]
HERMES = REPO / ".venv" / "bin" / "hermes"
DEEPSEEK = 15  # DeepSeek's row in the provider menu (0-based; main's order)
KEY = "sk-deepseek-e2e-0123456789"


def _env(home: Path, user: Path) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "TERM": "xterm-256color", "HOME": str(user), "USER": "user", "HERMES_HOME": str(home), "TZ": "UTC",
            "XDG_CONFIG_HOME": str(user / ".config"), "XDG_CACHE_HOME": str(user / ".cache")}


@pytest.mark.parametrize("argv", [(), ("--cli",)], ids=["terminal-ui", "classic"])
def test_first_hermes_to_first_reply(tmp_path: Path, argv: tuple[str, ...]) -> None:
    home, user, log = tmp_path / "home", tmp_path / "user", tmp_path / "requests.jsonl"
    home.mkdir()
    user.mkdir()
    server = fake_provider.serve([{"text": "hello from the fake model"}], log)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with Terminal.spawn([str(HERMES), *argv], env=_env(home, user), cwd=user, columns=100, lines=40) as term:
            term.wait_text("Run setup now? [Y/n]")
            term.press("enter")
            term.wait_text("How do you want to power Hermes?")
            term.press("down", "down", "enter")
            term.wait_text("Select provider")
            term.press(*["down"] * DEEPSEEK, "enter")
            term.wait_text("DEEPSEEK_API_KEY")
            term.type(KEY)
            term.press("enter")
            term.wait_text("Base URL")
            term.type(url)
            term.press("enter")
            term.wait_text("Select default model")
            term.press("enter")
            term.wait_text("Select reasoning effort")
            term.press("enter")
            term.wait_text("Help improve Hermes?")
            term.press("enter")
            assert term.wait_exit(30) == 0
            shown = term.transcript()
        assert KEY not in shown  # typed without echo
        assert "Shared metrics off." in shown
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), HOME=str(user), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), "-z", "Hi"], cwd=user, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "hello from the fake model\n"
    requests = [json.loads(line) for line in log.read_text().splitlines() if line]
    assert requests and all(r["headers"].get("authorization") == f"Bearer {KEY}" for r in requests)
    config = (home / "config.yaml").read_text()
    assert "provider: deepseek" in config and url in config and KEY not in config
    assert f"DEEPSEEK_API_KEY={KEY}" in (home / ".env").read_text().splitlines()


def test_a_custom_endpoint_to_first_reply(tmp_path: Path) -> None:
    """`hermes model`, "Custom endpoint": the probe finds the server's one model, the key goes to the
    endpoint's own `.env` variable, and `hermes -z` answers through it with that key on the wire."""
    home, user, log = tmp_path / "home", tmp_path / "user", tmp_path / "requests.jsonl"
    home.mkdir()
    user.mkdir()
    server = fake_provider.serve([{"text": "hello from a local server"}], log)
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    try:
        with Terminal.spawn([str(HERMES), "model"], env=_env(home, user), cwd=user, columns=100, lines=40) as term:
            term.wait_text("Select provider")
            term.press("up", "up", "up", "up", "enter")
            for prompt, text in (("API base URL", url), ("API key [optional]:", "sk-local-e2e-0123"),
                                 ("Choice [1-4", ""), ("Use this model?", ""), ("Context length", ""),
                                 ("Display name", "")):
                term.wait_text(prompt)
                if text:
                    term.type(text)
                term.press("enter")
            term.wait_text("Select reasoning effort")
            term.press("enter")
            assert term.wait_exit(30) == 0
            assert b"sk-local-e2e-0123" not in term.raw
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), HOME=str(user), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), "-z", "Hi"], cwd=user, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "hello from a local server\n"
    posts = [json.loads(line) for line in log.read_text().splitlines() if line and '"body": {}' not in line]
    assert any(r["headers"].get("authorization") == "Bearer sk-local-e2e-0123" for r in posts)
    config = (home / "config.yaml").read_text()
    assert "provider: custom" in config and "default: fake-model" in config and "sk-local-e2e-0123" not in config
    assert "custom_providers:" in config


def test_the_key_prompt_only_becomes_visible_after_echo_is_off(tmp_path: Path) -> None:
    """Pause the wizard at the prompt write. An immediate paste must be masked and read intact."""
    driver = """
import sys, termios
from hermes.services.setup.steps import Step, Masked, Keyed
from hermes.services.setup.terminal import answer

out = sys.stdout
class Screen:
    def __getattr__(self, key):
        return getattr(out, key)

    def write(self, text):
        if text == "Paste key: ":
            assert not termios.tcgetattr(0)[3] & termios.ECHO, "key prompt visible before echo disabled"
        return out.write(text)

sys.stdout = Screen()
result = answer(Step("test", Masked("Paste key: ")))
assert isinstance(result, Keyed)
assert result.value.reveal() == "clé-42", "input changed"
assert termios.tcgetattr(0)[3] & termios.ECHO
"""
    with Terminal.spawn([str(HERMES.with_name("python")), "-c", driver], env=_env(tmp_path, tmp_path),
                        cwd=tmp_path) as term:
        term.wait_text("Paste key:", timeout=5)
        term.paste("clé-42")
        term.press("enter")
        assert term.wait_exit(5) == 0, term.transcript()
        assert "clé-42".encode() not in term.raw
        assert "******" in term.transcript()
