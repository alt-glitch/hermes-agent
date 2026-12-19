"""Which chat platforms take `/update`, against `main`'s gateway rule, without starting a gateway.

`main` (gateway/slash_commands.py `_handle_update_command`) lets a chat ask for an update when its platform is one of
`GatewayRunner._UPDATE_ALLOWED_PLATFORMS` or a registered platform plugin with `allow_update_command`; the rewrite
reads `PlatformSpec.updates`. Every platform both builds serve is compared; the rewrite's own `loopback` stands where
`main`'s `local` platform does (both allowed).
"""

import json
import os
import subprocess
from pathlib import Path

from main_tree import launcher, requires_main, venv

from hermes.gateway.platforms import SPECS

pytestmark = requires_main

MAIN = """
import json
from gateway.platform_registry import platform_registry
from gateway.run import GatewayRunner
from hermes_cli.plugins import discover_plugins
discover_plugins()
allowed = {p.value for p in GatewayRunner._UPDATE_ALLOWED_PLATFORMS}
allowed |= {e.name for e in platform_registry.all_entries() if e.allow_update_command}
print(json.dumps({"allowed": sorted(allowed), "known": sorted(e.name for e in platform_registry.all_entries())}))
"""
# `main`'s chat platforms that are not plugins: no registry entry, so not allowed unless in the built-in set.
BUILT_IN = ("webhook", "msgraph_webhook", "api_server", "relay")


def test_the_platforms_that_take_update_are_mains(tmp_path: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"BENCH_HOME": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", MAIN], env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    found = json.loads(done.stdout.strip().splitlines()[-1])
    theirs = {name: name in found["allowed"] for name in (*found["known"], *BUILT_IN)}
    ours = {spec.name: spec.updates for spec in SPECS if spec.name != "loopback"}
    shared = theirs.keys() & ours.keys()
    assert len(shared) >= 20, sorted(shared)
    assert {name: ours[name] for name in shared} == {name: theirs[name] for name in shared}
    assert not theirs["whatsapp_cloud"] and not theirs["a2a"] and not theirs["webhook"]
