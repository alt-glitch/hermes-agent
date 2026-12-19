"""`hermes uninstall` of a Windows install `main`'s installer made, keep-data and full, through the whole sequence:
the user PATH and the variables `main`'s install.ps1 set are cleaned, its PortableGit, Node, gateway-service and
launcher copies go, the person's data stays unless `--full`. The registry is an in-memory `HKCU\\Environment` (no
Windows here); everything else is the real filesystem."""

from pathlib import Path

import pytest

from hermes.services.uninstall import code


class _Registry:
    def __init__(self, values: dict[str, tuple[str, int]]) -> None:
        self.values = dict(values)

    def read(self, name: str) -> tuple[str, int] | None:
        return self.values.get(name)

    def write(self, name: str, value: str, kind: int) -> None:
        self.values[name] = (value, kind)

    def delete(self, name: str) -> None:
        del self.values[name]


@pytest.mark.parametrize("full", [False, True])
def test_a_windows_install_from_main_leaves_nothing_of_hermes_but_the_data_kept(tmp_path: Path, full: bool) -> None:
    account = tmp_path / "account"
    home = account / "AppData" / "Local" / "hermes"
    for folder in ("git/cmd", "node", "gateway-service", "hermes-agent/.hermes/bin", "bin", "sessions"):
        (home / folder).mkdir(parents=True)
    (home / "bin" / "hermes.exe").write_bytes(b"MZ")
    (home / "config.yaml").write_text("model: {}\n")
    path = f"C:\\Windows;{home}\\git\\cmd;{home}\\node;{home}\\hermes-agent\\.hermes\\bin;{home}\\bin;D:\\mine"
    registry = _Registry({"Path": (path, 2), "HERMES_HOME": (str(home), 1), "OTHER": ("kept", 1)})
    lines: list[str] = []
    install = code.Install(home / "hermes-agent", home, home, account, {}, platform="win32")

    assert code.perform(install, lines.append, full=full, registry=registry), lines

    assert registry.values == {"Path": ("C:\\Windows;D:\\mine", 2), "OTHER": ("kept", 1)}
    screen = "\n".join(lines)
    assert "✓ Removed User env var: HERMES_HOME" in screen
    assert f"✓ Removed {home / 'git'}" in screen and f"✓ Removed {home / 'bin' / 'hermes.exe'}" in screen
    for gone in ("hermes-agent", "git", "node", "gateway-service", "bin"):
        assert not (home / gone).exists(), gone
    assert (home / "config.yaml").exists() is not full and (home / "sessions").exists() is not full
