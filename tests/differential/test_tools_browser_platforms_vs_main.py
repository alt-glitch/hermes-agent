"""Where real-profile browsing looks for the user's browser on each platform, differential: `main`'s
hermes_cli/browser_connect.py (real_profile_data_dir, detect_default_chromium, chromium_executable) and this build's
hermes.tools.browser.real_profile (data_dir, default_browser, executable) asked the same questions about the same
machine: the same home, the same folders on disk, the same `defaults` (macOS LaunchServices) and `xdg-settings`
(Linux) answers from stand-in programs on PATH.

What `main`'s fixes pin: a pre-release channel (Beta, Dev, Canary) is told apart from the stable browser before the
stable one can match it, on every platform (#95549: a beta default must never drive the stable profile); on macOS
only the `https` handler counts, and macOS 26's LSHandlerPreferredVersions block (a version number where older
releases wrote "-") is not read as the bundle id (#95620); Brave Origin is not Brave; Linux looks for the profile
natively, then under snap, then Flatpak, the first that exists, else the native place so the error names it.
Windows' default comes from the Shell or registry, which only a Windows machine has; its folder layout is compared.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv

from hermes.tools.browser import real_profile

pytestmark = [pytest.mark.platforms("linux"), requires_main]
KEYS = ("chrome", "chromium", "brave", "brave-origin", "edge", "firefox")

DRIVER = r"""
import json, os, sys
case = json.load(sys.stdin)
os.environ.clear()
os.environ.update(case["env"])
from hermes_cli import browser_connect as bc
asked = case["ask"]
if asked == "data_dir":
    print(json.dumps([bc.real_profile_data_dir(key, case["system"]) for key in case["keys"]]))
elif asked == "default":
    print(json.dumps(bc.detect_default_chromium(case["system"])))
else:
    print(json.dumps([bc.chromium_executable(key, "Linux") for key in case["keys"]]))
"""


def _main(ask: str, env: dict[str, str], root: Path, **more: Any) -> Any:
    home = root / "main-home"
    home.mkdir(parents=True, exist_ok=True)
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER],
                          input=json.dumps({"ask": ask, "env": env, "keys": KEYS, **more}), capture_output=True,
                          text=True, env={"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home),
                                          "BENCH_CWD": str(root)}, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _program(folder: Path, name: str, answer: str | None) -> None:
    """A stand-in `name` printing *answer* (None: the program is not installed)."""
    folder.mkdir(parents=True, exist_ok=True)
    if answer is not None:
        (folder / f"{name}.out").write_text(answer)
        (folder / name).write_text(f"#!/bin/sh\ncat '{folder / name}.out'\n")
        (folder / name).chmod(0o755)


LINUX_LAYOUTS = {
    "nothing-there-names-the-native-folder": (),
    "snap-profiles": ("snap/chromium/common/chromium", "snap/brave/current/.config/BraveSoftware/Brave-Browser"),
    "flatpak-profiles": (".var/app/com.google.Chrome/config/google-chrome",
                         ".var/app/com.microsoft.Edge/config/microsoft-edge",
                         ".var/app/org.chromium.Chromium/config/chromium"),
    "native-wins-over-snap-and-flatpak": ("cfg/chromium", "snap/chromium/common/chromium",
                                          ".var/app/org.chromium.Chromium/config/chromium"),
}


@pytest.mark.parametrize("layout", sorted(LINUX_LAYOUTS))
@pytest.mark.parametrize("xdg", [True, False], ids=["xdg-config-home", "no-xdg"])
def test_linux_profile_folder_as_main(tmp_path: Path, layout: str, xdg: bool) -> None:
    home = tmp_path / "user"
    for relative in LINUX_LAYOUTS[layout]:
        (home / relative).mkdir(parents=True)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"} | ({"XDG_CONFIG_HOME": str(home / "cfg")} if xdg else {})
    ours = [real_profile.data_dir(key, env, "Linux") for key in KEYS]
    assert ours == _main("data_dir", env, tmp_path, system="Linux")


@pytest.mark.parametrize("system", ["Darwin", "Windows"])
@pytest.mark.parametrize("local", [True, False], ids=["localappdata", "no-localappdata"])
def test_macos_and_windows_profile_folder_as_main(tmp_path: Path, system: str, local: bool) -> None:
    env = {"HOME": str(tmp_path / "user"), "PATH": "/usr/bin:/bin"} | (
        {"LOCALAPPDATA": "C:\\Users\\ada\\AppData\\Local"} if local else {})
    ours = [real_profile.data_dir(key, env, system) for key in KEYS]
    assert ours == _main("data_dir", env, tmp_path, system=system)


def _handlers(*entries: str) -> str:
    return "(\n" + ",\n".join("    {\n" + entry + "\n    }" for entry in entries) + "\n)\n"


HTTP_ONLY = '        LSHandlerRoleAll = "com.google.chrome";\n        LSHandlerURLScheme = http;'
DARWIN = {
    "chrome": _handlers(HTTP_ONLY.replace("chrome", "apple.safari"),
                        '        LSHandlerRoleAll = "com.google.chrome";\n        LSHandlerURLScheme = https;'),
    "macos-26-preferred-versions": _handlers(
        '        LSHandlerPreferredVersions =         {\n            LSHandlerRoleAll = "7559.97";\n        };\n'
        '        LSHandlerRoleAll = "com.google.chrome";\n        LSHandlerURLScheme = https;'),
    "older-placeholder-role": _handlers(
        '        LSHandlerPreferredVersions =         {\n            LSHandlerRoleAll = "-";\n        };\n'
        '        LSHandlerRoleAll = "com.microsoft.edgemac";\n        LSHandlerURLScheme = https;'),
    "viewer-role-and-mixed-case": _handlers(
        '        LSHandlerRoleViewer = "com.Brave.Browser";\n        LSHandlerURLScheme = "https";'),
    "brave-origin-is-not-brave": _handlers(
        '        LSHandlerRoleAll = "com.brave.browser.origin";\n        LSHandlerURLScheme = https;'),
    "beta-channel-fails-closed": _handlers(
        '        LSHandlerRoleAll = "com.google.chrome.beta";\n        LSHandlerURLScheme = https;'),
    "safari": _handlers('        LSHandlerRoleAll = "com.apple.safari";\n        LSHandlerURLScheme = https;'),
    "only-an-http-handler": _handlers(HTTP_ONLY),
    "nothing-registered": "",
}


@pytest.mark.parametrize("case", sorted(DARWIN))
def test_macos_default_browser_as_main(tmp_path: Path, case: str) -> None:
    tools = tmp_path / "bin"
    _program(tools, "defaults", DARWIN[case])
    env = {"HOME": str(tmp_path / "user"), "PATH": f"{tools}:/usr/bin:/bin"}
    (tmp_path / "user").mkdir()
    assert real_profile.default_browser(env, "Darwin") == _main("default", env, tmp_path, system="Darwin")


LINUX_DEFAULTS = {
    "google-chrome": "google-chrome.desktop\n", "flatpak-chrome": "com.google.Chrome.desktop\n",
    "chrome-beta-fails-closed": "google-chrome-beta.desktop\n", "brave-origin": "brave-origin.desktop\n",
    "brave-origin-nightly": "brave-origin-nightly.desktop\n", "brave": "brave-browser.desktop\n",
    "edge": "microsoft-edge.desktop\n", "edge-dev": "microsoft-edge-dev.desktop\n",
    "chromium-snap": "chromium_chromium.desktop\n", "firefox": "firefox.desktop\n", "empty": "",
    "no-xdg-settings": None,
}


@pytest.mark.parametrize("case", sorted(LINUX_DEFAULTS))
def test_linux_default_browser_as_main(tmp_path: Path, case: str) -> None:
    tools = tmp_path / "bin"
    _program(tools, "xdg-settings", LINUX_DEFAULTS[case])
    env = {"HOME": str(tmp_path / "user"), "PATH": f"{tools}:/bin"}
    (tmp_path / "user").mkdir()
    assert real_profile.default_browser(env, "Linux") == _main("default", env, tmp_path, system="Linux")


@pytest.mark.parametrize("installed", [
    ("google-chrome-stable",), ("chromium",), ("brave",), ("brave-origin-nightly", "brave-origin"),
    ("msedge", "microsoft-edge-stable"), ("brave-origin-nightly", "msedge")])
def test_linux_browser_program_as_main(tmp_path: Path, installed: tuple[str, ...]) -> None:
    tools = tmp_path / "bin"
    for name in installed:
        _program(tools, name, "")
    env = {"HOME": str(tmp_path / "user"), "PATH": str(tools)}
    (tmp_path / "user").mkdir()
    ours = [real_profile.executable(key, env, "Linux") for key in KEYS]
    assert ours == _main("program", env, tmp_path)
