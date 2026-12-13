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


def test_cli_and_package_manager_identify_the_same_source_checkout(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.services import install
    from pm.layout import Layout

    monkeypatch.chdir(tmp_path)
    checkout = Path(__file__).resolve().parents[2]
    assert Path(install.executing_root()) == Layout.resolve({"HERMES_HOME": str(tmp_path)}).checkout == checkout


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


def test_version_and_update_use_the_executing_package(payload: Path) -> None:
    root = payload.rename(payload.with_name("moved bundle"))
    home = root.parent / "user"
    home.mkdir()
    (home / ".install_method").write_text("git")
    # A checkout left by a prior installation cannot supply the package's version.
    other = home / "hermes-agent"
    other.mkdir()
    _git(other, "init", "-q")
    _git(other, "commit", "--allow-empty", "-qm", "prior checkout")
    _git(other, "tag", "v1.2.3")
    shutil.copytree(PACKAGE_DIR.parent / "hermes", _package(root).parent / "hermes",
                    ignore=shutil.ignore_patterns("__pycache__"))
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({**json.loads(manifest.read_text()), "commit": "a" * 40}))
    (root / "install-stamp.json").write_text(json.dumps({
        "schemaVersion": 2, "commit": "a" * 40, "source": "commit-build", "displayVersion": "git.aaaaaaa",
        "distribution": "runtime", "updateMechanism": "external", "payload": "runtime",
    }))
    env = {"HERMES_HOME": str(home), "HOME": str(home), "PYTHONPATH": str(_package(root).parent),
           "PATH": os.defpath, "PYTHONUTF8": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]

    def cli(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", "-s", "-m", "hermes.cli", *args], cwd=root.parent, env=env,
                              text=True, encoding="utf-8", capture_output=True, timeout=15)

    version = cli("--version")
    assert version.returncode == 0, version.stderr
    assert "Hermes Agent vgit.aaaaaaa" in version.stdout
    assert f"Install directory: {root}" in version.stdout
    assert "Install method: runtime" in version.stdout
    assert cli("acp", "--version").stdout.strip() == "git.aaaaaaa"
    update = cli("update")
    assert update.returncode == 2 and "package" in update.stderr
    assert "  hermes update" not in update.stderr
    channel = cli("update", "--set-channel", "main")
    assert channel.returncode == 2 and not (home / "config.yaml").exists()
    # Older packages only shipped manifest.json. Keep their ownership even when
    # a Nix wrapper exported its own stamp or this package's stamp is damaged.
    (other / "install-stamp.json").write_text(json.dumps({
        "commit": "b" * 40, "displayVersion": "1.2.3", "updateMechanism": "self",
    }))
    env["HERMES_INSTALL_ROOT"] = str(other)
    for body in ("", "{"):
        (root / "install-stamp.json").write_text(body)
        assert "Hermes Agent vgit.aaaaaaa" in cli("--version").stdout
        assert "package" in cli("update").stderr
    for name, command in (("docker", "docker pull"), ("apt", "pkg upgrade hermes-agent")):
        (root / ".install_method").write_text(name)
        assert f"Install method: {name}" in cli("--version").stdout
        assert command in cli("update").stderr


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo,
                          capture_output=True, check=True, text=True, timeout=10, env=env).stdout.strip()


@pytest.mark.parametrize("tag", [None, "v0.7.1", "canary.20261001T020304Z-v0.8.0"])
def test_bundle_archive_and_stamp_pin_one_commit_even_if_the_ref_moves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tag: str | None,
) -> None:
    import argparse
    from types import SimpleNamespace

    from pm.environments import bundle
    from pm.layout import Layout

    repo, out = tmp_path / "repo", tmp_path / "payload"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "content").write_text("first")
    _git(repo, "add", "content")
    _git(repo, "commit", "-qm", "first")
    commit = _git(repo, "rev-parse", "HEAD")
    if tag:
        _git(repo, "tag", "-a", tag, "-m", "release")
    layout = Layout.resolve({"HERMES_HOME": str(tmp_path / "home")}, checkout=repo)
    monkeypatch.setattr(Layout, "resolve", lambda: layout)

    def move(_session: object, dest: Path) -> list[SimpleNamespace]:
        dest.mkdir()
        (dest / "store.json").write_text("{}")
        (repo / "content").write_text("second")
        _git(repo, "commit", "-qam", "second")
        return [SimpleNamespace(package=n, name=n, version="0") for n in ("python", "uv")]

    monkeypatch.setattr(bundle, "_store", move)
    monkeypatch.setattr(bundle, "_venv", lambda session, staging, *args: (staging / "venv").mkdir())
    if os.name == "nt":
        # Use the host to mint the launcher. Our empty store has no python.exe.
        mint, python = bundle._mint, Path(getattr(sys, "_base_executable", sys.executable))
        monkeypatch.setattr(bundle, "_mint", lambda _, *args: mint(python, *args))
    assert bundle.bundle(argparse.Namespace(out=str(out), cache=None, ref="main")) == 0
    assert (out / "repo/content").read_text() == "first"
    assert json.loads((out / "manifest.json").read_text())["commit"] == commit
    stamp = json.loads((out / "install-stamp.json").read_text())
    assert stamp["commit"] == commit
    assert stamp["tag"] == tag
    assert stamp["displayVersion"] == (tag.split("v")[-1] if tag else f"git.{commit[:7]}")
    assert stamp["payload"] == "runtime"
    assert stamp["updateMechanism"] == "external"


@pytest.mark.parametrize("mode", ["wheel", "packaged", "linked-manifest", "invalid-root"])
def test_relocated_catalogs_do_not_follow_a_shadow_checkout(payload: Path, mode: str) -> None:
    root = payload.rename(payload.with_name("relocated payload"))
    site = _package(root).parent
    shutil.copytree(PACKAGE_DIR.parent / "hermes", site / "hermes", ignore=shutil.ignore_patterns("__pycache__"))
    manifest = root / "manifest.json"
    if mode == "wheel":
        manifest.unlink()
    elif mode == "linked-manifest":
        other = manifest.rename(root.parent / "alternate.json")
        try:
            manifest.symlink_to(other)
        except OSError as error:
            pytest.skip(f"cannot create a symlink on this host: {error}")
    elif mode == "invalid-root":
        manifest.write_text(json.dumps({**json.loads(manifest.read_bytes()), "repo": "../alternate checkout"}))
    resources = root / "repo" if mode == "packaged" else site / "hermes"
    shadow = root.parent / "alternate checkout"
    for directory, label in ((resources, "shipped"), (shadow, "shadow")):
        (directory / "locales").mkdir(parents=True)
        (directory / "locales/en.yaml").write_text(f"launch: {label}\n")
        (directory / "skills").mkdir()
    result = subprocess.run([sys.executable, "-I", "-B", "-c", """
import json, sys
sys.path.insert(0, sys.argv[1])
from hermes.core.i18n import Strings
from hermes.tools.knowledge.skills.sync import bundled_skills_dir
print(json.dumps([Strings()('launch'), str(bundled_skills_dir({})), str(bundled_skills_dir(
    {'HERMES_BUNDLED_SKILLS':'custom'}))]))
""", str(site)], env={**os.environ, "HERMES_INSTALL_ROOT": str(shadow), "HERMES_HOME": str(shadow / "home")},
                            cwd=shadow, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["shipped", str(resources / "skills"), "custom"]
