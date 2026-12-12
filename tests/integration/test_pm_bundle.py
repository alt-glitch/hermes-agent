"""A shipped bundle has no checkout install record in the user's home."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pm.artifacts.lockfile import Lock
from pm.artifacts.packages import get
from pm.artifacts.target import detect
from pm.disk.fs import tree_digest
from pm.disk.store import EntryRecord, StoreState
from pm.layout import PACKAGE_DIR


@pytest.fixture
def payload(tmp_path: Path) -> Path:
    root = tmp_path / "bundle"
    (root / "repo").mkdir(parents=True)
    (root / "repo/pyproject.toml").touch()
    (root / "repo/uv.lock").touch()
    (root / "bin").mkdir()
    launcher = "bin/hermes.cmd" if os.name == "nt" else "bin/hermes"
    (root / launcher).touch()
    (root / "manifest.json").write_text(json.dumps({
        "schema": 1, "repo": "repo", "venv": "venv", "store": "store", "target": detect().value,
        "runtime": {"commands": {"hermes": launcher}},
    }))
    package = _package(root)
    shutil.copytree(PACKAGE_DIR, package, ignore=shutil.ignore_patterns("__pycache__"))
    path = package / "lock.json"
    pin = Lock.load(path)["ripgrep"]
    path.write_bytes(Lock({"ripgrep": pin}, path).to_bytes())
    target = detect()
    name = get("ripgrep").entry_name(pin.version, target)
    folder = root / "store" / name
    folder.mkdir(parents=True)
    binary = folder / ("rg.exe" if os.name == "nt" else "rg")
    binary.write_bytes(b"stand-in")
    binary.chmod(0o755)
    entry = EntryRecord(name, pin.name, pin.version, target.value, pin.identity(target), tree_digest(folder))
    (root / "store/store.json").write_bytes(StoreState({name: entry}).to_bytes())
    return root


def _package(root: Path) -> Path:
    lib = "Lib" if os.name == "nt" else f"lib/python{sys.version_info.major}.{sys.version_info.minor}"
    return root / "venv" / lib / "site-packages/pm"


def _pm(root: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    home = root.parent / "home"
    env = {"HERMES_HOME": str(home), "HOME": str(home), "UV_CACHE_DIR": str(home / "uv"),
           "UV_OFFLINE": "1", "PATH": os.defpath, "PYTHONPATH": str(_package(root).parent)}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    env.update(extra)
    return subprocess.run([sys.executable, "-B", "-s", "-m", "pm", *args], cwd=root.parent, env=env,
                          text=True, encoding="utf-8", capture_output=True, timeout=15)


def test_relocated_bundle_is_usable_and_verifiable_without_home_state(payload: Path) -> None:
    root = payload.rename(payload.with_name("moved bundle"))
    before = tree_digest(root)
    result = _pm(root, "doctor")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "✓ ripgrep " in result.stdout
    output = _pm(root, "env", "ripgrep")
    assert Path(json.loads(output.stdout)["PATH"]).parent == root / "store"
    assert tree_digest(root) == before
    assert not (root.parent / "home").exists()


def test_bundle_doctor_rehashes_the_shipped_entry(payload: Path) -> None:
    binary = next((payload / "store").glob("ripgrep-*/rg*"))
    binary.write_bytes(b"changed")
    result = _pm(payload, "doctor")
    assert result.returncode == 1
    assert "✗ ripgrep: realized bytes do not match recorded digest" in result.stdout


def test_an_unrelated_manifest_cannot_redirect_the_shipped_store(payload: Path) -> None:
    manifest = payload / "manifest.json"
    data = json.loads(manifest.read_text())
    data["store"] = "../other"
    (payload / "store").rename(payload.parent / "other")
    manifest.write_text(json.dumps(data))
    result = _pm(payload, "env", "ripgrep")
    assert str(payload.parent / "other") not in result.stdout
    assert result.returncode != 0 or not json.loads(result.stdout)


@pytest.mark.parametrize("schema", [True, 1.0])
def test_manifest_requires_integer_schema(payload: Path, schema: object) -> None:
    manifest = payload / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "schema": schema}))
    result = _pm(payload, "env", "ripgrep")
    assert result.returncode != 0 and not result.stdout


@pytest.mark.parametrize("link", [False, True])
def test_a_shadow_program_cannot_replace_a_missing_shipped_executable(payload: Path, link: bool) -> None:
    binary = next((payload / "store").glob("ripgrep-*/rg*"))
    shadow = payload.parent / "shadow" / binary.name
    shadow.parent.mkdir()
    binary.rename(shadow)
    if link:
        try:
            binary.symlink_to(shadow)
        except OSError:
            if os.name == "nt":
                pytest.skip("creating symlinks requires Windows developer mode or privilege")
            raise
    output = _pm(payload, "env", "ripgrep", PATH=str(shadow.parent))
    assert output.returncode == 0 and json.loads(output.stdout) == {}
    assert _pm(payload, "doctor", PATH=str(shadow.parent)).returncode == 1


def test_bundle_tool_selection_does_not_depend_on_the_users_tool_store(payload: Path) -> None:
    store = payload.parent / "home/tools"
    store.mkdir(parents=True)
    (store / "store.json").write_bytes(b"{")
    output = _pm(payload, "env", "ripgrep")
    assert output.returncode == 0, output.stderr
    assert Path(json.loads(output.stdout)["PATH"]).parent == payload / "store"
    assert _pm(payload, "doctor").returncode == 0


def test_explicit_runtime_override_wins(payload: Path) -> None:
    override = payload.parent / "override"
    output = _pm(payload, "env", "ripgrep", HERMES_RUNTIME_DIR=str(override))
    assert output.returncode == 0 and json.loads(output.stdout) == {}
    assert not override.exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable mode")
def test_without_execute_permission_the_shipped_tool_cannot_mask_a_shadow(payload: Path) -> None:
    binary = next((payload / "store").glob("ripgrep-*/rg"))
    binary.chmod(0o644)
    output = _pm(payload, "env", "ripgrep")
    assert output.returncode == 0 and json.loads(output.stdout) == {}
    assert _pm(payload, "doctor").returncode == 1
