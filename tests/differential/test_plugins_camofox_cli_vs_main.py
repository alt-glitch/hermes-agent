"""`hermes camofox status|signed-in|identity` against `main`'s plugin (hermes-official-plugins@b108680 camofox): the
same commands, on homes with the previous plugin installed, against the camofox-browser stand-in, print the same
lines and exit with the same codes, and send the server the same requests.

`signed-in` reads the server's storage-state route (CAMOFOX_API_KEY gates it): names, counts and expiries only,
never a cookie value. Needs a checkout of NousResearch/hermes-official-plugins (`HERMES_OFFICIAL_PLUGINS`).
"""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from tests.differential import mains_gateway, oneshot
from tests.integration.camofox_standin import Camofox

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "camofox"

pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)")]

SECRET = "cookie-value-never-shown"
# A scheduled agent's Camofox userId is derived from the profile's own path, which differs between the two homes:
# each side's id is a placeholder, and the server must have been asked to close that same id.
AGENT_ID = re.compile(r"hermes_ag_[0-9a-f]{12}")


def _hermes(side: str, home: Path, environ: dict[str, str], *args: str) -> tuple[int, str]:
    """Exit code and output, with the side's home and the stand-in's port as placeholders."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CAMOFOX_")}
    env.update(environ, HERMES_HOME=str(home), BENCH_HOME=str(home), BENCH_CWD=str(home), TZ="UTC", NO_COLOR="1",
               TERM="dumb", HERMES_NO_UPDATE_CHECK="1")
    argv = [str(oneshot.BSH), str(oneshot.MAIN_BIN)] if side == "main" else [str(Path(sys.executable).parent /
                                                                                  "hermes")]
    proc = subprocess.run([*argv, *args], env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120)
    out = AGENT_ID.sub("$AGENT_ID", proc.stdout.replace(str(home), "$HERMES_HOME"))
    return proc.returncode, out.replace(environ["CAMOFOX_URL"], "$CAMOFOX_URL") if "CAMOFOX_URL" in environ else out


def _storage(now: float) -> dict:
    return {"cookies": [
        {"name": "user_session", "value": SECRET, "domain": ".github.com", "path": "/", "expires": now + 86400},
        {"name": "logged_in", "value": SECRET, "domain": "github.com", "path": "/", "expires": -1},
        {"name": "old", "value": SECRET, "domain": "github.com", "path": "/", "expires": now - 60},
        {"name": "elsewhere", "value": SECRET, "domain": "example.com", "path": "/", "expires": -1},
    ], "origins": []}


def test_status_signed_in_and_identity_print_and_call_like_main(tmp_path: Path) -> None:
    now = float(int(time.time()))
    seen: dict[str, list[tuple[int, str]]] = {}
    sent: dict[str, list[tuple[str, str, str | None]]] = {}
    for side in ("main", "ours"):
        server = Camofox()
        server.storage["known"] = _storage(now)
        server.health = {"ok": True, "vncPort": 5901}
        home = tmp_path / side
        shutil.copytree(OFFICIAL / PLUGIN, home / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache"))
        (home / "config.yaml").write_text(f"plugins:\n  enabled: [{PLUGIN}]\n")
        url = {"CAMOFOX_URL": server.url}
        keyed = {**url, "CAMOFOX_API_KEY": "camofox-key"}
        runs = [
            ({}, ("camofox", "status")),
            (url, ("camofox", "status")),
            (url, ("camofox", "signed-in", "github.com")),                      # no key: the route is gated
            (keyed, ("camofox", "signed-in", "github.com")),                    # no durable identity
            (keyed, ("camofox", "signed-in", "ftp://github.com", "--user-id", "known")),
            (keyed, ("camofox", "signed-in", "github.com", "--user-id", "known")),          # no active session
            (keyed, ("camofox", "signed-in", "https://www.github.com/x", "--user-id", "known", "--open-session")),
            (keyed, ("camofox", "signed-in", "github.com", "--user-id", "known")),          # the tab is open now
            (keyed, ("camofox", "signed-in", "gitlab.com", "--user-id", "known")),
            (keyed, ("camofox", "signed-in", "github.com", "--user-id", "nobody", "--open-session")),
            (keyed, ("camofox", "identity", "job-1")),
        ]
        seen[side] = []
        try:
            for environ, args in runs:
                seen[side].append(_hermes(side, home, environ, *args))
        finally:
            server.close()
            if side == "main":
                mains_gateway.stop(home)
        sent[side] = [(r["method"], AGENT_ID.sub("$AGENT_ID", r["path"]), r["authorization"])
                      for r in server.requests if r["path"] != "/health"]
    for index, (main, ours) in enumerate(zip(seen["main"], seen["ours"], strict=True)):
        assert ours == main, index
    assert all(SECRET not in out for _code, out in seen["ours"])
    assert "Signed in: yes" in seen["main"][7][1]
    assert sent["ours"] == sent["main"]
