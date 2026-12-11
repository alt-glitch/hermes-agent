"""`hermes webhook list` on homes shaped like long-lived real ones: the webhook platform off (most
profiles), and on with saved routes of every kind (filters, scripts, cron jobs, direct delivery, a
target no gateway can reach). Run through the real `hermes`; nothing is written, no lock is taken.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERMES = Path(sys.executable).parent / "hermes"
ROUTES = {
    "gh": {"events": ["push", "pull_request"], "deliver": "log", "description": "Pushes to the repo", "secret": "x",
           "script": "filter.py"},
    "bad": {"deliver": "nowhere", "prompt": "Hi {x}", "events": ["a"], "deliver_only": True, "skills": ["s1", "s2"]},
    "cronny": {"cron_job": "nightly", "profile": "work"},
    "direct": {"deliver": "telegram", "deliver_only": True, "deliver_chat_id": "123"},
}
ON = "_config_version: 57\nplatforms:\n  webhook:\n    enabled: true\n    extra:\n      host: '::1'\n      port: 9001\n"


def files(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def hermes(tmp_path: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(tmp_path / "h"), "PATH": "/usr/bin:/bin", "NO_COLOR": "1"}
    return subprocess.run([str(HERMES), *argv], env=env, capture_output=True, text=True, timeout=60, check=False)


def home(tmp_path: Path, config: str, routes: dict | None = None, env: str = "") -> Path:
    root = tmp_path / "h"
    root.mkdir()
    (root / "config.yaml").write_text(config)
    if routes is not None:
        (root / "webhook_subscriptions.json").write_text(json.dumps(routes))
    if env:
        (root / ".env").write_text(env)
    return root


def test_webhook_list_shows_each_saved_route_as_main_does(tmp_path: Path) -> None:
    """URLs use the bound host (bracketed IPv6) and port, a profile-bound route its `/p/<profile>`
    prefix; an undeliverable target is flagged with a subscribe line that keeps the route's options."""
    root = home(tmp_path, ON, ROUTES)
    before = files(root)
    done = hermes(tmp_path, "webhook", "list")
    assert done.returncode == 0, done.stderr
    assert done.stdout == """
  4 webhook subscription(s):

  ◆ gh
    Pushes to the repo
    URL:     http://[::1]:9001/webhooks/gh
    Profile: default
    Events:  push, pull_request
    Deliver: log
    Script:  filter.py

  ◆ bad
    URL:     http://[::1]:9001/webhooks/bad
    Profile: default
    Events:  a
    Deliver: nowhere (INVALID) (direct — no agent)
    Fix:     hermes webhook subscribe bad --deliver telegram --deliver-chat-id <CHAT_ID> --prompt 'Hi {x}' --events a \
--skills s1,s2 --deliver-only
             (subscribe replaces the whole route; adjust the platform and chat ID as needed)

  ◆ cronny
    URL:     http://[::1]:9001/p/work/webhooks/cronny
    Profile: work
    Events:  (all)
    Deliver: cron job 'nightly'

  ◆ direct
    URL:     http://[::1]:9001/webhooks/direct
    Profile: default
    Events:  (all)
    Deliver: telegram (direct — no agent)

"""
    assert files(root) == before


def test_webhook_list_with_the_platform_off_says_how_to_turn_it_on(tmp_path: Path) -> None:
    root = home(tmp_path, "_config_version: 57\n", ROUTES)
    done = hermes(tmp_path, "webhook", "list")
    assert done.returncode == 1
    assert done.stdout.startswith("\n  Webhook platform is not enabled. To set it up:\n")
    assert f"  2. Or manually add to {root}/config.yaml:\n" in done.stdout
    assert done.stdout.endswith("  Then start the gateway: hermes gateway run\n\n")


def test_webhook_list_follows_the_gateway_on_an_env_switch(tmp_path: Path) -> None:
    """`WEBHOOK_ENABLED=true` in `.env` is how the setup hint's third option turns the platform on,
    and the gateway serves it; the list then shows the routes on the default port."""
    home(tmp_path, "_config_version: 57\n", {}, env="WEBHOOK_ENABLED=true\n")
    done = hermes(tmp_path, "webhook", "list")
    assert done.returncode == 0, done.stderr
    assert done.stdout == "  No dynamic webhook subscriptions.\n  Create one with: hermes webhook subscribe <name>\n"
    (tmp_path / "h" / "webhook_subscriptions.json").write_text(json.dumps({"r": {}}))
    assert "    URL:     http://localhost:8644/webhooks/r\n" in hermes(tmp_path, "webhook", "list").stdout
