"""Password managers in Settings > Passwords & Logins against `main`: the same steps through `main`'s
`tui_gateway` vault handlers (in its own environment, `b.sh`) and through the rewrite's RPC server, each on
its own home with the same stand-in `bw` and `op` CLIs on PATH (the integration test's stand-ins, which
follow the real CLIs' non-interactive contracts). Compared at every step: the source rows, the listed
logins' metadata, and each refusal's message. Not compared: `vault.lock`'s result body (`main` answers
`{locked: true}` to its desktop, the rewrite `{}` to its own client: no client reads it).
"""

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from main_tree import launcher, requires_main, venv
from tests.integration.test_rpc_settings import Client
from tests.integration.test_rpc_vault_sources import BW, BW_PASSWORD, OP, OP_PASSWORD, _install

pytestmark = requires_main

STEPS: list[tuple[str, dict[str, Any]]] = [
    ("vault.sources", {}),
    ("vault.list", {}),
    ("vault.unlock", {"name": "bitwarden", "password": "not it"}),
    ("vault.unlock", {"name": "bitwarden", "password": ""}),
    ("vault.unlock", {"name": "bitwarden", "password": BW_PASSWORD}),
    ("vault.sources", {}),
    ("vault.list", {}),
    ("vault.unlock", {"name": "onepassword", "password": "wrong words"}),
    ("vault.unlock", {"name": "onepassword", "password": OP_PASSWORD}),
    ("vault.list", {}),
    ("vault.lock", {"name": "bitwarden"}),
    ("vault.sources", {}),
    ("vault.list", {}),
    ("vault.source.set", {"name": "bitwarden", "enabled": False}),
    ("vault.sources", {}),
    ("vault.unlock", {"name": "bitwarden", "password": BW_PASSWORD}),
    ("vault.source.set", {"name": "bitwarden", "enabled": True}),
    ("vault.sources", {}),
    ("vault.source.set", {"name": "lastpass", "enabled": True}),
    ("vault.lock", {}),
    ("vault.sources", {}),
]

MAIN = """
import json, sys
import tui_gateway.server as srv
out = []
for method, params in json.loads(sys.argv[1]):
    reply = srv._methods[method](1, params)
    out.append({"error": reply["error"]["message"]} if "error" in reply else reply["result"])
print("RESULT " + json.dumps(out))
"""

ITEM = ("id", "kind", "label", "origin", "identifier", "identifier_type", "backend")


def _seen(method: str, reply: dict[str, Any]) -> object:
    """A step's answer as compared: a refusal's message, or the result."""
    if "error" in reply:
        return {"error": reply["error"]}
    if method == "vault.lock":
        return "locked"
    if method == "vault.list":
        return [{k: item.get(k) for k in ITEM} for item in reply["items"]]
    return reply


def _main(root: Path, bin_dir: Path) -> list[object]:
    home, script = root / "home", root / "steps.py"
    home.mkdir()
    script.write_text(MAIN)
    env = {**os.environ, "BENCH_HOME": str(home), "BENCH_CWD": str(Path(launcher()).parent / "hermes-baseline"),
           "STANDIN": str(bin_dir), "HOME": str(root / "user"), "TZ": "UTC"}
    command = [str(launcher()), "sh", "-c", 'PATH="$STANDIN:$PATH" exec "$0" "$@"', str(venv() / "bin" / "python"),
               str(script), json.dumps(STEPS)]
    done = subprocess.run(command, capture_output=True, text=True, env=env, timeout=300, check=False)
    # main's server takes stdout for its protocol on import and sends prints to stderr.
    line = next((x for x in (done.stdout + done.stderr).splitlines() if x.startswith("RESULT ")), None)
    assert line is not None, done.stderr[-3000:]
    return [_seen(method, reply) for (method, _), reply in zip(STEPS, json.loads(line[len("RESULT "):]), strict=True)]


def _new(root: Path, bin_dir: Path, monkeypatch: Any) -> list[object]:
    home = root / "home"
    home.mkdir()
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    client = Client(home)
    try:
        out: list[object] = []
        for method, params in STEPS:
            reply = client.call(method, params)
            out.append(_seen(method, {"error": reply["error"]["message"]} if "error" in reply else reply["result"]))
        return out
    finally:
        client.close()


def test_password_manager_steps_answer_as_main(tmp_path: Path, monkeypatch: Any) -> None:
    sides: dict[str, list[object]] = {}
    for side in ("main", "new"):
        root = tmp_path / side
        bin_dir = root / "bin"
        bin_dir.mkdir(parents=True)
        log = root / "argv.log"
        _install(bin_dir, "bw", BW, log)
        _install(bin_dir, "op", OP, log)
        sides[side] = _main(root, bin_dir) if side == "main" else _new(root, bin_dir, monkeypatch)
    for (method, params), main, new in zip(STEPS, sides["main"], sides["new"], strict=True):
        assert new == main, f"{method} {params}"
