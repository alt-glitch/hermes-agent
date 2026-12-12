"""NixOS and Home Manager's common preparer on a private POSIX filesystem."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core.config.yaml import parse

pytestmark = pytest.mark.platforms("posix")
SCRIPT = Path(__file__).resolve().parents[2] / "packaging/nix/prepare.py"


def _prepare(home: Path, *command: str, **extra: object) -> subprocess.CompletedProcess[str]:
    plan = home.parent / "plan.json"
    plan.write_text(json.dumps({"settings": {}, "configFile": None, "documents": {}, "environmentFiles": [], **extra}))
    return subprocess.run([sys.executable, "-I", str(SCRIPT), str(plan), str(home), *command],
                          env={"HOME": str(home.parent), "PATH": os.defpath}, cwd=home.parent,
                          text=True, capture_output=True, timeout=10)


def test_nix_deep_merge_keeps_user_values_comments_and_unrelated_temporary_files(tmp_path: Path) -> None:
    home = tmp_path / "service"
    home.mkdir()
    other = tmp_path / "other"
    other.write_text("untouched")
    (home / "config.yaml.tmp").symlink_to(other)
    config = home / "config.yaml"
    config.write_text("# mine\nmodel:\n  default: old\n  retained: yes\nother: 123\n")
    for _ in range(2):
        result = _prepare(home, settings={"model": {"default": "new"}, "toolsets": ["browser"]})
        assert result.returncode == 0, result.stderr
        assert parse(config.read_text()) == {
            "model": {"default": "new", "retained": True}, "other": 123, "toolsets": ["browser"],
        }
        assert config.read_text().startswith("# mine\n")
        assert stat.S_IMODE(config.stat().st_mode) == 0o640
        assert not config.is_symlink()
        assert other.read_text() == "untouched"


def test_nix_config_file_and_nested_documents_copy_literally(tmp_path: Path) -> None:
    source, home = tmp_path / "source", tmp_path / "home"
    source.write_bytes(b"model: {}\r\n")
    result = _prepare(home, configFile=str(source), settings={"ignored": 1},
                      documents={"notes/on call.md": str(source)})
    assert result.returncode == 0, result.stderr
    for destination in (home / "config.yaml", home / "notes/on call.md"):
        assert destination.read_bytes() == source.read_bytes()
        assert stat.S_IMODE(destination.stat().st_mode) == 0o640


@pytest.mark.parametrize("name", ["../other/note", "link/note", "config.yaml", "link/file", "pipe", "hardlink"])
def test_nix_cannot_write_elsewhere_or_open_special_files(tmp_path: Path, name: str) -> None:
    home, other = tmp_path / "home", tmp_path / "other"
    home.mkdir()
    other.mkdir()
    note = other / "note"
    note.write_text("kept")
    (home / "link").symlink_to(other, target_is_directory=True)
    (home / "config.yaml").symlink_to(note)
    os.mkfifo(home / "pipe")
    os.link(note, home / "hardlink")
    result = _prepare(home, documents={name: __file__})
    assert result.returncode != 0
    assert note.read_text() == "kept"
    assert not (other / "file").exists()


def test_nix_preserves_unparseable_settings_without_printing_them(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    old = "private: [sensitive-value\n"
    (home / "config.yaml").write_text(old)
    result = _prepare(home, settings={"model": {"default": "new"}})
    assert result.returncode != 0 and "sensitive-value" not in result.stderr
    assert (home / "config.yaml").read_text() == old


def test_launchd_passes_secret_values_literally_and_does_not_execute_them(tmp_path: Path) -> None:
    secrets = tmp_path / "secret.env"
    secrets.write_text("export KEY=$(touch marker)\nPASSWORD='word # with spaces'\n")
    command = ("import os; assert os.environ['KEY']=='$(touch marker)'; "
               "assert os.environ['PASSWORD']=='word # with spaces'")
    result = _prepare(tmp_path / "home", sys.executable, "-I", "-c", command, environmentFiles=[str(secrets)])
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "marker").exists()
    assert not result.stdout and not result.stderr


def test_launchd_malformed_secret_file_cannot_start_the_gateway(tmp_path: Path) -> None:
    secrets = tmp_path / "secret.env"
    secrets.write_text("KEY='broken-secret\n")
    result = _prepare(tmp_path / "home", sys.executable, "-I", "-c", "open('launched','w').close()",
                      environmentFiles=[str(secrets)])
    assert result.returncode != 0 and "broken-secret" not in result.stderr
    assert not (tmp_path / "launched").exists()


def test_launchd_empty_key_blocks_startup(tmp_path: Path) -> None:
    secrets = tmp_path / "secret.env"
    secrets.write_text("''=invalid\n")
    result = _prepare(tmp_path / "home", sys.executable, "-I", "-c", "open('launched','w').close()",
                      environmentFiles=[str(secrets)])
    assert result.returncode != 0 and not (tmp_path / "launched").exists()


def test_nix_accepts_a_deliberately_linked_home(tmp_path: Path) -> None:
    selected, home = tmp_path / "selected", tmp_path / "home"
    selected.mkdir()
    home.symlink_to(selected, target_is_directory=True)
    result = _prepare(home, settings={"selected": True})
    assert result.returncode == 0, result.stderr
    assert parse((selected / "config.yaml").read_text()) == {"selected": True}


@pytest.mark.parametrize("owner", ["home-manager", "nixos"])
def test_service_preparation_rejects_an_unrelated_process_home(tmp_path: Path, owner: str) -> None:
    home = tmp_path / "chosen"
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"managedSystem": owner, "settings": {"theme": "red"}, "documents": {},
                                "environmentFiles": [], "configFile": None}))
    result = subprocess.run([sys.executable, "-I", str(SCRIPT), str(plan), str(home)],
                            env={"HERMES_HOME": str(tmp_path / "other"), "HERMES_MANAGED": owner},
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert not home.exists() and not (tmp_path / "other").exists()


@pytest.mark.parametrize("assignment", ["HERMES_HOME=another-home", "HERMES_MANAGED=false"])
def test_launchd_secret_files_cannot_change_the_managed_profile(tmp_path: Path, assignment: str) -> None:
    secrets = tmp_path / "service.env"
    secrets.write_text(assignment + "\n")
    result = _prepare(tmp_path / "chosen", sys.executable, "-I", "-c", "open('started','w').close()",
                      environmentFiles=[str(secrets)], managedSystem="home-manager")
    assert result.returncode != 0 and assignment not in result.stderr
    assert not (tmp_path / "started").exists() and not (tmp_path / "chosen").exists()


def test_launchd_executes_the_gateway_in_its_declared_profile(tmp_path: Path) -> None:
    home = tmp_path / "home with spaces"
    script = ("from hermes.core import platform; from hermes.core.home import Home; import os, sys; "
              "assert os.environ['HERMES_HOME'] == sys.argv[1]; "
              "assert platform.managed_system(Home.at(sys.argv[1]), os.environ) == 'home-manager'")
    result = _prepare(home, sys.executable, "-I", "-c", script, str(home), managedSystem="home-manager")
    assert result.returncode == 0, result.stderr
