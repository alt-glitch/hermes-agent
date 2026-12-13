"""The mobile connector's port in a root `main` left: what the apps' setup and silent-runs screens read, per profile,
through the real `hermes gateway run`.

A root with a named profile `work`, both with `main`'s catalog plugin installed and enabled (as `main` installed it
by default). `/setup` lists both profiles; `/sessions/silent` names only the automated runs (cron, webhook) whose
last conversation row is a silence marker by Hermes' rule (a cron run that reported something, a run that stopped
on a tool result and a terminal chat that said `[SILENT]` are not); `?profile=work` reaches `work`'s pairing and
store, not the default's; `hermes plugins list` shows the port standing in for `main`'s folder, which is left as
it was.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

sys.path.insert(0, str(Path(__file__).parent))
from platform_world import HERMES, free_port, log_says  # noqa: E402

PLUGIN = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins")
              ) / "hermes-mobile-app-connector"
KEY = "gateway-key-0123456789abcdef"
pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(not (PLUGIN / "plugin.yaml").is_file(), reason="no hermes-official-plugins checkout")]


def _runs(home: Path) -> None:
    db = open_state(home)
    store = SessionStore(db)
    rows = [("quiet", "cron", [("user", "Check the disk."), ("assistant", "[SILENT]")]),
            ("loud", "cron", [("user", "Check the disk."), ("assistant", "The disk is 91% full.")]),
            ("hook", "webhook", [("user", "payload"), ("assistant", "[SILENT]"), ("tool", "{}")]),
            ("chat", "cli", [("user", "say nothing"), ("assistant", "[SILENT]")])]
    for n, (session, source, messages) in enumerate(rows):
        record = SessionRecord(session, source, "m", 100.0 + n, "/work", "default", None, "system", "[]", "custom",
                               "http://127.0.0.1:1/v1")
        store.create(record, MessageRecord(messages[0][0], messages[0][1], 100.0 + n))
        for role, text in messages[1:]:
            store.append(session, MessageRecord(role, text, 100.0 + n))
    db.close()


def _call(url: str) -> tuple[int, Any]:
    request = urllib.request.Request(url, headers={"X-Hermes-Session-Token": KEY})
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_setup_silent_runs_and_profiles(tmp_path: Path) -> None:
    root, port = tmp_path / "hermes", free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "API_SERVER"))}
    env |= {"HERMES_HOME": str(root), "HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks"), "TZ": "UTC",
            "HOME": str(tmp_path)}
    root.mkdir()
    assert subprocess.run([HERMES, "profile", "create", "work"], env=env, capture_output=True).returncode == 0
    for home in (root, root / "profiles" / "work"):
        shutil.copytree(PLUGIN, home / "plugins" / "hermes-mobile-app-connector",
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
        (home / "config.yaml").write_text("plugins:\n  enabled: [hermes-mobile-app-connector]\n")
    (root / ".env").write_text(f"API_SERVER_KEY={KEY}\nAPI_SERVER_PORT={port}\n")
    _runs(root)
    listed = subprocess.run([HERMES, "plugins", "list", "--plain"], env=env, capture_output=True, text=True)
    row = "enabled      port shipped with Hermes 2.0.3    hermes-mobile-app-connector\n"
    assert row in listed.stdout, listed.stdout
    gateway = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}/api/plugins/hermes-mobile-app-connector"
    try:
        log_says(root, "API server listening", timeout=40)
        assert _call(f"{base}/setup") == (200, {"protocol_version": 2, "plugin_version": "2.0.3", "state": "ready",
                                                "profiles": ["default", "work"]})
        assert _call(f"{base}/sessions/silent") == (200, {"silent": ["quiet"]})
        assert _call(f"{base}/sessions/silent?profile=work") == (200, {"silent": []})
        assert _call(f"{base}/pair?profile=work")[1]["paired"] is False
    finally:
        gateway.terminate()
        gateway.wait(timeout=30)
    assert (root / "plugins" / "hermes-mobile-app-connector" / "plugin.yaml").is_file()
    assert not (root / "plugins" / "hermes-mobile-app-connector" / "plugin.toml").exists()
