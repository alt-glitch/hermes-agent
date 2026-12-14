"""What the model sees of the user's computer, against `main` (`tools/user_device`, `agent/user_device_prompt.py`):
the `device` property, the "User's computer" block, the consent card's summary and detail per tool, the refusal
sentences and the fingerprint, for a Linux device, a Windows device with and without Git Bash, and a macOS one, the
agent on the local backend and on docker. Every value must be `main`'s, byte for byte.

`computer_use` with `device="user"` is not built in this version (a device's tools are the five), so the devices
here have no cua-driver.
"""

import json
from dataclasses import replace

from tests.differential.baseline import requires_baseline, run_baseline

from hermes.tools.device.descriptor import UserDevice, agent_host_summary
from hermes.tools.device.dispatch import describe
from hermes.tools.device.prompt import block
from hermes.tools.device.routing import NOT_CONNECTED_ERROR, WITHDRAWN_ERROR
from hermes.tools.device.schema import device_property

pytestmark = requires_baseline

LINUX = UserDevice(device_id="laptop-0001", os="linux", os_version="Ubuntu 24.04.1 LTS", arch="x86_64",
                   hostname="ana-laptop", username="ana", home="/home/ana", shell="bash 5.2 (/bin/bash)",
                   shell_available=True, cwd="/home/ana/projects", temp_dir="/tmp")
WINDOWS = UserDevice(device_id="desk_0002-x", os="windows", os_version="Windows 11 Pro 23H2 (10.0.22631)",
                     arch="arm64", hostname="DESK", username="tek", home="C:\\Users\\tek", shell="Git Bash 2.47.1",
                     shell_available=True, cwd="/c/Users/tek", temp_dir="/c/Users/tek/AppData/Local/Temp",
                     mode="always")
DEVICES = {"linux": LINUX, "windows": WINDOWS, "windows-no-shell": replace(WINDOWS, shell_available=False),
           "macos": replace(LINUX, os="macos", os_version="macOS 15.2", arch="arm64", home="/Users/ana",
                            shell="zsh 5.9", cwd="/Users/ana")}
CALLS = [("terminal", {"command": "ls -la\nwc -l *"}),
         ("terminal", {"command": "npm run dev", "background": True, "workdir": "~/app"}),
         ("read_file", {"path": "~/notes.md"}),
         ("write_file", {"path": "C:\\Users\\tek\\a.txt", "content": "hello\n" * 3}),
         ("write_file", {"path": "big.txt", "content": "y" * 1_000_100}),
         ("patch", {"path": "a.py", "old_string": "x = 1", "new_string": "x = 2"}),
         ("patch", {"patch": "*** Begin Patch\n*** Update File: a.py\n-x\n+y\n*** End Patch"}),
         ("patch", {"patch": "*** Begin Patch\n*** End Patch", "path": "a.py", "mode": "patch"}),
         ("search_files", {"pattern": "TODO", "path": "src"}),
         ("search_files", {"pattern": "é"}),
         ("summary" * 100, {"x": 1})]

MAIN = """
import json, os, sys
from tools.user_device.descriptor import device_fingerprint
from tools.user_device.schema import device_property
from tools.user_device import dispatch
from agent.user_device_prompt import user_device_block
payload = json.load(sys.stdin)
out = {}
for backend in ("local", "docker"):
    os.environ["TERMINAL_ENV"] = backend
    for name, device in payload["devices"].items():
        out[f"{backend}/{name}"] = {"property": device_property(device), "block": user_device_block(device),
                                    "fingerprint": device_fingerprint(device)}
out["describe"] = [list(dispatch._describe(name, args)) for name, args in payload["calls"]]
out["errors"] = [dispatch.NOT_CONNECTED_ERROR, dispatch.WITHDRAWN_ERROR]
print(json.dumps(out))
"""


def _ours(host_label: str) -> dict[str, object]:
    out: dict[str, object] = {}
    for backend in ("local", "docker"):
        host = host_label if backend == "local" else agent_host_summary(backend)
        for name, device in DEVICES.items():
            out[f"{backend}/{name}"] = {"property": device_property(device, host), "block": block(device, host),
                                        "fingerprint": device.fingerprint()}
    out["describe"] = [list(describe(name, args)) for name, args in CALLS]
    out["errors"] = [NOT_CONNECTED_ERROR, WITHDRAWN_ERROR]
    return out


def _wire(device: UserDevice) -> dict[str, object]:
    facts = dict(device.facts())
    facts["off_profiles"] = list(device.off_profiles)
    return facts


def test_what_the_model_sees_of_the_users_computer_is_mains() -> None:
    devices = {name: _wire(device) for name, device in DEVICES.items()}
    theirs = run_baseline(MAIN, {"devices": devices, "calls": CALLS})
    assert theirs == json.loads(json.dumps(_ours(agent_host_summary("local"))))
