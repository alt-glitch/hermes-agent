"""The user's computer as the Desktop declared it, and what the agent is built from.

`mode` (ask/always) is deliberately outside the fingerprint: the app enforces it on every action, so a change must
not rebuild the tools or the prompt. The fields and their order are `main`'s (`tools/user_device/descriptor.py`),
so the same device gives the same fingerprint on both.
"""

import hashlib
import json
import platform
from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Literal

from hermes.core.platform import os_family

DEVICE_TOOL_NAMES = ("terminal", "read_file", "write_file", "patch", "search_files")
"""Tools whose schema gains `device` and whose `device="user"` call runs on the user's computer."""

_OS_NAMES = {"darwin": "macOS", "win32": "Windows", "linux": "Linux"}


@dataclass(frozen=True, slots=True, kw_only=True)
class UserDevice:
    """`main`'s UserDeviceDescriptor (the wire validates it before it is recorded)."""

    device_id: str
    mode: Literal["ask", "always"] = "ask"
    os: Literal["windows", "macos", "linux"]
    os_version: str
    arch: str
    hostname: str
    username: str
    home: str
    shell: str
    shell_available: bool
    cwd: str
    temp_dir: str
    computer_use: bool = False
    app_version: str = ""
    off_profiles: tuple[str, ...] = ()
    connection_id: str = ""

    def fingerprint(self) -> str:
        """Stable digest of the fields the agent is built from (`main`'s field list and JSON)."""
        blob = json.dumps([getattr(self, name) for name in _FINGERPRINT_FIELDS], ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    @property
    def tool_names(self) -> tuple[str, ...]:
        """The tools a `device` parameter is offered on: `computer_use` too when the app found cua-driver on that
        computer (`main`'s `device_tool_names`)."""
        return (*DEVICE_TOOL_NAMES, "computer_use") if self.computer_use else DEVICE_TOOL_NAMES

    @property
    def windows(self) -> bool:
        return self.os == "windows"

    def facts(self) -> Mapping[str, object]:
        return {item.name: getattr(self, item.name) for item in fields(self)}


_FINGERPRINT_FIELDS = ("device_id", "os", "os_version", "arch", "hostname", "username", "home", "shell",
                       "shell_available", "cwd", "computer_use")


def host_os_label() -> str:
    """This host's OS as a person names it, with its release (`macOS 26.1`, `Linux 6.8.0-44-generic`): `main`'s
    `hermes_platform.host.summary.os_label`."""
    family = os_family()
    release = (platform.mac_ver()[0] if family == "darwin" else "") or platform.release()
    return f"{_OS_NAMES.get(family, platform.system() or family)} {release}".strip()


def agent_host_summary(backend: str) -> str:
    """The machine the agent's own tools act on, in a few words: this host's OS for the local terminal backend, else
    the backend (a sandbox is not the gateway host)."""
    backend = (backend or "local").strip().lower()
    return host_os_label() if backend == "local" else f"the {backend} terminal backend"
