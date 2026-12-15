"""An MCP server's API key saved from the desktop, against `main`: the same steps through `main`'s
`mcp.servers.set_api_key` (tui_gateway, in its own environment through `b.sh`) and the rewrite's `mcp.set_key`,
each on its own home with the same config.yaml. Compared after every step: the profile's `.env` values and the
`mcp_servers` section of config.yaml, and whether the step was refused. Not compared: refusal wording and result
bodies (each desktop reads its own).

Servers here carry no other headers: `main` replaces the whole `headers` block, the rewrite keeps other headers
(tests/integration/test_rpc_mcp_keys_status.py covers that difference).
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from main_tree import launcher, requires_main, venv
from ruamel.yaml import YAML
from tests.integration.test_rpc_settings import Client

from hermes.core.config.env import EnvFile

pytestmark = requires_main

CONFIG = """mcp_servers:
  notes:
    url: https://example.org/mcp
  remote:
    url: https://example.org/other
  local:
    command: notes-mcp
    args: [--stdio]
  shared:
    command: shared-mcp
    env: {LOG_LEVEL: debug}
"""

# (server, value, env_var)
STEPS: list[tuple[str, str, str]] = [
    ("notes", "Bearer sk-live-1", ""),
    ("notes", "bearer", ""),
    ("notes", "  sk-live-2  ", ""),
    ("remote", "BEARER tok-3", "REMOTE_TOKEN"),
    ("local", "tok-4", ""),
    ("shared", "tok-5", "SHARED_TOKEN"),
    ("ghost", "tok-6", ""),
]

MAIN = """
import json, sys
import tui_gateway.server as srv
out = []
for name, value, env_var in json.loads(sys.argv[1]):
    params = {"name": name, "value": value, **({"env_var": env_var} if env_var else {})}
    reply = srv._methods["mcp.servers.set_api_key"](1, params)
    env = open(sys.argv[2] + "/.env").read() if __import__("os").path.exists(sys.argv[2] + "/.env") else ""
    out.append({"refused": "error" in reply, "env": env, "config": open(sys.argv[2] + "/config.yaml").read()})
print("RESULT " + json.dumps(out))
"""


def _state(refused: bool, env: str, config: str) -> dict[str, Any]:
    return {"refused": refused, "env": EnvFile(env).raw, "mcp_servers": YAML(typ="safe").load(config)["mcp_servers"]}


def _main(root: Path) -> list[dict[str, Any]]:
    home, script = root / "home", root / "steps.py"
    script.write_text(MAIN)
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(Path(launcher()).parent / "hermes-baseline"),
           "HOME": str(root / "user"), "TZ": "UTC"}
    command = [str(launcher()), str(venv() / "bin" / "python"), str(script), json.dumps(STEPS), str(home)]
    done = subprocess.run(command, capture_output=True, text=True, env=env, timeout=300, check=False)
    # main's server takes stdout for its protocol on import and sends prints to stderr.
    line = next((x for x in (done.stdout + done.stderr).splitlines() if x.startswith("RESULT ")), None)
    assert line is not None, done.stderr[-3000:]
    return [_state(**step) for step in json.loads(line[len("RESULT "):])]


def _new(root: Path) -> list[dict[str, Any]]:
    home = root / "home"
    client = Client(home)
    try:
        out = []
        for name, value, env_var in STEPS:
            revision = client.ok("mcp.list")["revision"]
            reply = client.call("mcp.set_key", {"name": name, "revision": revision, "value": value, "env_var": env_var})
            env = (home / ".env").read_text() if (home / ".env").exists() else ""
            out.append(_state("error" in reply, env, (home / "config.yaml").read_text()))
        return out
    finally:
        client.close()


def test_an_api_key_lands_in_env_and_config_as_mains(tmp_path: Path) -> None:
    sides = {}
    for side in ("main", "new"):
        root = tmp_path / side
        (root / "home").mkdir(parents=True)
        (root / "user").mkdir()
        (root / "home" / "config.yaml").write_text(CONFIG)
        sides[side] = _main(root) if side == "main" else _new(root)
    for step, main, new in zip(STEPS, sides["main"], sides["new"], strict=True):
        assert new == main, step
