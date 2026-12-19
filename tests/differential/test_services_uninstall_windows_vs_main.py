"""What `hermes uninstall` removes on Windows around the checkout, against `main` (`remove_path_from_windows_registry`,
`remove_hermes_env_vars_windows`, `remove_portable_tooling_windows`, `remove_windows_bin_launchers`): the same user
PATH left, the same entries and variables removed, the same installer tooling and launchers gone.

No Windows here: both sides edit an in-memory `HKCU\\Environment` (on `main`'s side a stand-in `winreg` module, the
registry's boundary; on ours the `UserEnvironment` the uninstall is given) holding what `main`'s install.ps1 wrote,
and a home laid out as `main`'s Windows installer left it (PortableGit, Node, gateway-service, launcher copies).
"""

import json
import subprocess
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.services.uninstall import code

pytestmark = requires_main

_REG_SZ, _REG_EXPAND_SZ = 1, 2

_MAIN = r"""
import json, pathlib, sys, types
registry = json.loads(sys.argv[2])

class Key:
    def __enter__(self): return self
    def __exit__(self, *exc): return False

def query(_key, name):
    if name not in registry:
        raise FileNotFoundError(name)
    return tuple(registry[name])

winreg = types.ModuleType("winreg")
winreg.HKEY_CURRENT_USER, winreg.KEY_READ, winreg.KEY_WRITE = 0, 1, 2
winreg.OpenKey = lambda *args: Key()
winreg.QueryValueEx = query
winreg.SetValueEx = lambda _key, name, _reserved, kind, value: registry.__setitem__(name, [value, kind])
winreg.DeleteValue = lambda _key, name: registry.pop(name)
sys.modules["winreg"] = winreg

from hermes_cli import uninstall
home = pathlib.Path(sys.argv[1])
found = {
    "path": uninstall.remove_path_from_windows_registry(home, include_managed_bin=sys.argv[3] == "full"),
    "variables": uninstall.remove_hermes_env_vars_windows(),
    "tooling": sorted(p.name for p in uninstall.remove_portable_tooling_windows(home)),
    "launchers": sorted(p.name for p in uninstall.remove_windows_bin_launchers(windows=True)),
}
print(json.dumps({"found": found, "registry": registry}))
"""


class _Registry:
    """An in-memory `HKCU\\Environment`."""

    def __init__(self, values: dict[str, list[object]]) -> None:
        self.values = {name: list(value) for name, value in values.items()}

    def read(self, name: str) -> tuple[str, int] | None:
        found = self.values.get(name)
        return None if found is None else (str(found[0]), int(str(found[1])))

    def write(self, name: str, value: str, kind: int) -> None:
        self.values[name] = [value, kind]

    def delete(self, name: str) -> None:
        del self.values[name]


def _home(root: Path) -> Path:
    """A home as `main`'s Windows installer left it."""
    home = root / "hermes"
    for folder in ("git/cmd", "git/usr/bin", "node", "gateway-service", "hermes-agent/.hermes/bin", "bin"):
        (home / folder).mkdir(parents=True)
    (home / "git" / "cmd" / "git.exe").write_bytes(b"MZ")
    (home / "node" / "node.exe").write_bytes(b"MZ")
    for name in ("hermes.exe", "hermes-agent.exe", "uv.exe"):
        (home / "bin" / name).write_bytes(b"MZ")
    (home / "config.yaml").write_text("model: {}\n")
    return home


def _registry(home: Path, shape: str) -> dict[str, list[object]]:
    """The user environment `main`'s install.ps1 wrote (entries as it stored them: the home's path, backslashes
    after it), with the person's own entries around them."""
    ours = [f"{home}\\git\\cmd", f"{home}\\git\\bin", f"{home}\\git\\usr\\bin", f"{home}\\node",
            f"{home}\\hermes-agent\\.hermes\\bin\\", f"{str(home).upper()}\\NODE", f"{home}\\bin"]
    theirs = ["C:\\Windows\\system32", "%USERPROFILE%\\AppData\\Local\\Microsoft\\WindowsApps", "D:\\tools\\git\\cmd"]
    values: dict[str, list[object]] = {}
    if shape != "no PATH":
        values["Path"] = [";".join([theirs[0], *ours[:4], theirs[1], *ours[4:], theirs[2], ""]), _REG_EXPAND_SZ]
    if shape != "no variables":
        values["HERMES_HOME"] = [str(home), _REG_SZ]
        values["HERMES_GIT_BASH_PATH"] = [f"{home}\\git\\bin\\bash.exe", _REG_SZ]
    values["OTHER"] = ["kept", _REG_SZ]
    return values


@pytest.mark.parametrize("shape", ["main's install", "no PATH", "no variables"])
@pytest.mark.parametrize("mode", ["full", "keep data"])
def test_the_windows_leftovers_removed_are_mains(tmp_path: Path, shape: str, mode: str) -> None:
    main_home, home = _home(tmp_path / "main"), _home(tmp_path / "ours")
    env = environment() | {"BENCH_HOME": str(main_home), "BENCH_CWD": str(tmp_path / "main"),
                           "HOME": str(tmp_path / "main"), "HERMES_HOME": str(main_home), "LC_ALL": "C.UTF-8"}
    done = subprocess.run(
        [str(launcher()), "python", "-c", _MAIN, str(main_home), json.dumps(_registry(main_home, shape)), mode],
        env=env, capture_output=True, text=True, timeout=300, check=False, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stderr
    theirs = json.loads(done.stdout.splitlines()[-1])

    registry = _Registry(_registry(home, shape))
    install = code.Install(home / "hermes-agent", home, home, tmp_path / "ours", {"USERPROFILE": "C:\\Users\\u"},
                           platform="win32")
    lines: list[str] = []
    found = {
        "path": code.strip_windows_path(install, registry),
        "variables": code.remove_windows_variables(registry, lines.append),
        "tooling": sorted(p.name for p in code.remove_windows_tooling(install)),
        "launchers": sorted(p.name for p in code.remove_windows_launchers(install, lines.append)),
    }

    def plain(text: str, where: Path) -> str:
        return text.replace(str(where), "<home>").replace(str(where).upper(), "<HOME>")

    ours_path, their_path = registry.values.get("Path"), theirs["registry"].get("Path")
    if mode == "keep data" and their_path is not None:
        # The one difference: `main` leaves `<home>\bin` on a keep-data PATH (its first-run repair restages
        # launchers there, and its uv stays there); this uninstall removes that uv in either mode
        # (`remove_legacy_runtimes`), so nothing is left there to reach. REASONS row.
        kept = [e for e in str(their_path[0]).split(";") if e != f"{main_home}\\bin"]
        their_path = [";".join(kept), their_path[1]]
        theirs["found"]["path"] = [*theirs["found"]["path"], f"{main_home}\\bin"]
    assert plain(json.dumps(ours_path), home) == plain(json.dumps(their_path), main_home)
    assert {k: v for k, v in registry.values.items() if k != "Path"} == {
        k: v for k, v in theirs["registry"].items() if k != "Path"}
    assert plain(json.dumps(found), home) == plain(json.dumps(theirs["found"]), main_home)
    assert sorted(p.name for p in home.iterdir()) == sorted(p.name for p in main_home.iterdir())
    assert lines == []
