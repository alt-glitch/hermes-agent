"""Desktop launcher boundary: real child processes, a disposable tree and a scripted toolchain."""

import json
import platform
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import clean_env

from hermes.cli.commands.desktop import build
from hermes.cli.commands.desktop.build import Workspace

pytestmark = [pytest.mark.platforms("posix"),
              pytest.mark.skipif(sys.platform != "linux",
                                 reason="Linux package layout")]

BINARY = "linux-arm64-unpacked/Hermes" if platform.machine() == "aarch64" else "linux-unpacked/Hermes"

LAUNCHER = """from pathlib import Path
import os
from hermes.cli.commands import desktop
from hermes.cli.entry import main
desktop.install_root = lambda: Path(os.environ["CHECKOUT"])
raise SystemExit(main())
"""

RECORDER = """import json, os, sys
from pathlib import Path
Path(os.environ['RECORDED']).write_text(json.dumps({
    'args': sys.argv[1:], 'cwd': os.getcwd(),
    **{key: os.environ.get(key) for key in (
        'HERMES_DESKTOP_CWD', 'HERMES_DESKTOP_HERMES_ROOT', 'HERMES_DESKTOP_BOOT_FAKE',
        'HERMES_DESKTOP_IGNORE_EXISTING', 'HERMES_DESKTOP_DISABLE_GPU', 'HERMES_DESKTOP_PASSWORD_STORE',
        'HERMES_DESKTOP_RENDERER_ACCESSIBILITY', 'ELECTRON_OZONE_PLATFORM_HINT')},
}))
sys.exit(7)
"""

TOOL = """import os, pathlib, platform, sys
from pathlib import Path
app = Path(os.environ['CHECKOUT']) / 'apps/desktop'
with (app / 'invocations.log').open('a') as out:
    print(Path(sys.argv[0]).name, *sys.argv[1:], file=out)
if Path(sys.argv[0]).name == 'pnpm':
    dist = app / 'node_modules/electron'
    dist.mkdir(parents=True, exist_ok=True)
    (dist / 'package.json').write_text('{}')
elif Path(sys.argv[0]).name == 'node':
    (Path.cwd()/'path.txt').write_text('electron')
    exe = Path.cwd()/'dist/electron'
    exe.parent.mkdir(exist_ok=True)
    exe.write_text('runtime')
elif Path(sys.argv[0]).name == 'bun':
    arch = {'x86_64': 'x64', 'aarch64': 'arm64'}[platform.machine()]
    folder = 'linux-unpacked' if arch == 'x64' else 'linux-arm64-unpacked'
    output = app/'dist'
    if '--dir' in sys.argv:
        stage = Path(sys.argv[-1].partition('=')[2]) / folder
        stage.mkdir()
        exe = stage/'Hermes'
        exe.write_text(os.environ.get('GENERATION', 'first'))
        output = stage/'resources/app.asar.unpacked/dist'
    for name in ['main.js', 'preload.cjs', 'guest.cjs', 'pty-host.cjs',
                 f'native/node-pty/prebuilds/linux-{arch}/pty.node', 'renderer/assets/chunk.js']:
        path = output/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    (output/'renderer/index.html').write_text('<script type="module" src="./assets/chunk.js"></script>')
    if os.environ.get('TORN'):
        (output/'renderer/assets/chunk.js').unlink()
    if replacement := os.environ.get('SWAP'):
        folder = stage.parent
        folder.rename(replacement)
        folder.mkdir()
        (folder/'outside').write_text('retain')
    if target := os.environ.get('REDIRECT'):
        redirect = pathlib.Path(target)
        linked = exe if os.environ.get('LINK_EXE') else stage
        linked.rename(redirect)
        linked.symlink_to(redirect)
"""


def script(path: Path, source: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n" + source)
    path.chmod(0o700)


def setup(root: Path, *, installed: bool = True) -> Workspace:
    workspace = Workspace(root / "checkout")
    workspace.app.mkdir(parents=True)
    (workspace.app / "package.json").write_text("{}")
    (root / "profile").mkdir()
    (root / "user").mkdir()
    for tool in ("pnpm", "bun", "node"):
        script(root / "bin" / tool, TOOL)
    script(workspace.app / "src/node_modules/.bin/vite", TOOL)
    if installed:
        electron = workspace.app / "node_modules/electron"
        script(electron / "dist/electron", RECORDER)
        (electron / "package.json").write_text("{}")
        (electron / "path.txt").write_text("electron")
        dist = workspace.app / "dist"
        (dist / "renderer").mkdir(parents=True)
        for file in ("main.js", "renderer/index.html", "index.html"):
            (dist / file).write_text("ready")
    return workspace


def environment(root: Path) -> dict[str, str]:
    env = clean_env(HOME=str(root / "user"), HERMES_HOME=str(root / "profile"), CHECKOUT=str(root / "checkout"),
                    RECORDED=str(root / "child.json"), PATH=str(root / "bin"), DISPLAY=":stub",
                    XDG_DATA_HOME=str(root / "user/share"), XDG_CONFIG_HOME=str(root / "user/config"))
    for key in ("KDE_SESSION_VERSION", "KDE_FULL_SESSION", "GNOME_KEYRING_CONTROL", "WAYLAND_DISPLAY"):
        env.pop(key, None)
    return env


def invoke(root: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-I", "-c", LAUNCHER, *args], env={**environment(root), **extra},
                          input="", capture_output=True, text=True, cwd=root, timeout=50)


def test_source_and_packaged_handoffs(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    profile = tmp_path / "profile"
    (profile / "profiles/work").mkdir(parents=True)
    (profile / "active_profile").write_text("work")
    (profile / "profiles/work/config.yaml").write_text(
        "_config_version: 57\ndesktop:\n  disable_gpu: true\n  renderer_accessibility: false\n"
        "  electron_flags: '--flag=ok \"--title=two words\"'\n  password_store: kwallet6\n  ozone_platform_hint: x11\n")
    source = invoke(tmp_path, "gui", "--skip-build", "--source", "--cwd", "project", "--hermes-root", "root",
                    "--local", "--close-preview", "--fake-boot", "--ignore-existing")
    assert source.returncode == 7, (source.stdout, source.stderr)
    child = json.loads((tmp_path / "child.json").read_text())
    assert child["args"] == [".", "--local", "--close-preview"]
    assert child["cwd"] == str(workspace.app)
    assert child["HERMES_DESKTOP_CWD"] == str(tmp_path / "project")
    assert child["HERMES_DESKTOP_HERMES_ROOT"] == str(tmp_path / "root")
    assert child["HERMES_DESKTOP_BOOT_FAKE"] == child["HERMES_DESKTOP_IGNORE_EXISTING"] == "1"
    script(workspace.release / BINARY, RECORDER)
    packaged = invoke(tmp_path, "-p", "work", "desktop", "--skip-build", HERMES_DESKTOP_DISABLE_GPU="0")
    assert packaged.returncode == 7, (packaged.stdout, packaged.stderr)
    child = json.loads((tmp_path / "child.json").read_text())
    assert child["args"] == ["--flag=ok", "--title=two words", "--profile", "work"]
    assert child["HERMES_DESKTOP_DISABLE_GPU"] == child["HERMES_DESKTOP_RENDERER_ACCESSIBILITY"] == "0"
    assert child["HERMES_DESKTOP_PASSWORD_STORE"] == "kwallet6"
    assert child["ELECTRON_OZONE_PLATFORM_HINT"] == "x11"


def test_build_lock_runtime_loss_and_torn_package(tmp_path: Path) -> None:
    workspace = setup(tmp_path, installed=False)
    args = ["desktop", "--build-only"]
    with workspace.lock(tmp_path / "profile"):
        busy = invoke(tmp_path, *args)
        assert busy.returncode == 2 and "already running" in busy.stdout
    first = invoke(tmp_path, *args, "--source")
    assert first.returncode == 0, (first.stdout, first.stderr)
    log = workspace.app / "invocations.log"
    before = log.read_bytes()
    assert "up to date" in invoke(tmp_path, *args, "--source").stdout
    assert log.read_bytes() == before
    (workspace.app / "node_modules/electron/package.json").unlink()
    assert invoke(tmp_path, *args, "--source").returncode == 0
    assert log.read_bytes().count(b"pnpm") == 2
    release = invoke(tmp_path, *args)
    assert release.returncode == 0, (release.stdout, release.stderr)
    binary = workspace.release / BINARY
    assert binary.read_text() == "first"
    stale = invoke(tmp_path, *args, "--force-build", GENERATION="second", TORN="1")
    assert stale.returncode == 1 and "incomplete staged package" in stale.stdout
    assert binary.read_text() == "first"
    assert invoke(tmp_path, *args, GENERATION="second").returncode == 0
    assert binary.read_text() == "second"
    assert not (tmp_path / "child.json").exists()


def test_missing_build_and_display_do_not_launch(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    for args in (["--skip-build"], ["--skip-build", "--source"]):
        failure = invoke(tmp_path, "desktop", *args, DISPLAY="")
        assert failure.returncode == 1
        assert "no packaged" in failure.stdout or "X11 or Wayland" in failure.stdout
    assert invoke(tmp_path, "desktop", "--skip-build", "--source", "--build-only", DISPLAY="").returncode == 0
    assert not (workspace.app / "invocations.log").exists()
    assert not (tmp_path / "child.json").exists()
    (workspace.app / "package.json").unlink()
    missing = invoke(tmp_path, "desktop")
    assert missing.returncode == 1 and "source not found" in missing.stdout


@pytest.mark.parametrize("link", ["release", ".previous", "app", "backup"])
def test_build_refuses_linked_package_directories(tmp_path: Path, link: str) -> None:
    workspace = setup(tmp_path)
    release = workspace.release
    folder = Path(BINARY).parent
    redirected = tmp_path / "redirected"
    redirected.mkdir()
    previous = release / ".previous"
    target = {"release": release, ".previous": previous, "app": release / folder, "backup": previous / folder}[link]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(redirected)
    if link != "release":
        binary = release / BINARY
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_text("old")
    before = set(redirected.rglob("*"))
    with pytest.raises((OSError, RuntimeError)):
        workspace.prepare(source=False, force=True, env=environment(tmp_path))
    assert target.is_symlink() and set(redirected.rglob("*")) == before
    if link != "release":
        assert (release / BINARY).read_text() == "old"


def test_desktop_refresh_preserves_earlier_builds_and_resumes_interrupted_move(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    env = environment(tmp_path)
    first = workspace.prepare(source=False, force=True, env=env)
    (first.parent / "local").write_text("retain")
    for version in ("second", "third"):
        current = workspace.prepare(source=False, force=True, env={**env, "GENERATION": version})
        assert current.read_text() == version
    previous = workspace.release / ".previous" / BINARY
    assert previous.read_text() == "second"
    assert [path.read_text() for path in workspace.release.rglob("local")] == ["retain"]
    first.parent.rename(tmp_path / "third")
    workspace._recover()
    assert first.read_text() == "second"
    assert (tmp_path / "third/Hermes").read_text() == "third"


def test_refresh_never_takes_over_unknown_output(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    local = (workspace.release / BINARY).parent / "local"
    local.parent.mkdir(parents=True)
    local.write_text("unrelated")
    with pytest.raises((OSError, RuntimeError)):
        workspace.prepare(source=False, force=True, env=environment(tmp_path))
    assert local.read_text() == "unrelated"


def test_desktop_build_refuses_parent_swap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = setup(tmp_path)
    env = environment(tmp_path)
    workspace.prepare(source=False, force=True, env=env)
    saved = tmp_path / "saved"
    original = Workspace._dependencies

    def swap(self: Workspace, env: Mapping[str, str]) -> None:
        original(self, env)
        workspace.release.rename(saved)
        target = workspace.release / BINARY
        target.parent.mkdir(parents=True)
        target.write_text("outsider")

    monkeypatch.setattr(Workspace, "_dependencies", swap)
    with pytest.raises((OSError, RuntimeError)):
        workspace.prepare(source=False, force=True, env=env)
    assert (workspace.release / BINARY).read_text() == "outsider"
    assert (saved / BINARY).read_text() == "first"


@pytest.mark.parametrize("link_exe", [True, False])
def test_refuse_redirected_package_outputs(tmp_path: Path, link_exe: bool) -> None:
    workspace = setup(tmp_path)
    env = environment(tmp_path)
    binary = workspace.prepare(source=False, force=True, env=env)
    with pytest.raises((RuntimeError, OSError)):
        workspace.prepare(source=False, force=True, env={
            **env, "REDIRECT": str(tmp_path / "external"), "LINK_EXE": "1" if link_exe else "", "GENERATION": "unsafe",
        })
    assert binary.read_text() == "first"


@pytest.mark.parametrize("after_backup", [True, False])
def test_interrupted_desktop_publish_restores_previous_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_backup: bool,
) -> None:
    workspace = setup(tmp_path)
    env = environment(tmp_path)
    binary = workspace.prepare(source=False, force=True, env=env)
    original = build.rename_exclusive

    def interrupt(source: Path, target: Path) -> None:
        if not after_backup and target == binary.parent and source.parent.name != ".previous":
            raise KeyboardInterrupt
        original(source, target)
        if after_backup and source == binary.parent:
            raise KeyboardInterrupt

    monkeypatch.setattr(build, "rename_exclusive", interrupt)
    with pytest.raises(KeyboardInterrupt):
        workspace.prepare(source=False, force=True, env={**env, "GENERATION": "aborted"})
    assert binary.read_text() == "first"


def test_replaced_staging_folder_survives_cleanup(tmp_path: Path) -> None:
    workspace = setup(tmp_path)
    env = environment(tmp_path)
    binary = workspace.prepare(source=False, force=True, env=env)
    with pytest.raises((RuntimeError, OSError)):
        workspace.prepare(source=False, force=True, env={**env, "SWAP": str(tmp_path / "moved")})
    assert binary.read_text() == "first"
    assert [p.read_text() for p in workspace.app.glob("build/desktop-*/outside")] == ["retain"]


def test_build_uses_this_checkouts_pm_node_and_pnpm_ahead_of_path(tmp_path: Path) -> None:
    from pm import Layout
    from pm.artifacts.lockfile import Lock
    from pm.artifacts.packages import get
    from pm.disk.fs import tree_digest
    from pm.disk.store import EntryRecord, StoreState
    from pm.environments.state import InstallState

    workspace = setup(tmp_path, installed=False)
    env = environment(tmp_path)
    layout = Layout.resolve(environ=env, checkout=workspace.root)
    pins = Lock.load(layout.lock_file)
    records: dict[str, EntryRecord] = {}
    state = InstallState(str(workspace.root))
    for tool in ("node", "pnpm"):
        pin = pins[tool]
        name = get(tool).entry_name(pin.version, layout.target)
        folder = layout.store / name
        relative = get(tool).binary_path(layout.target)
        assert relative
        script(folder / relative, TOOL)
        script(tmp_path / "bin" / tool, "raise SystemExit('unexpected ambient tool')")
        state = state.with_tool(tool, name)
        records[name] = EntryRecord(name, tool, pin.version, layout.target.value, pin.identity(layout.target),
                                    tree_digest(folder), frozenset({str(layout.state)}))
    layout.state.mkdir(parents=True)
    (layout.state / "state.json").write_bytes(state.to_bytes())
    (layout.store / "store.json").write_bytes(StoreState(records).to_bytes())
    result = invoke(tmp_path, "desktop", "--build-only")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (workspace.release / BINARY).read_text() == "first"
    log = (workspace.app / "invocations.log").read_text()
    assert "pnpm install --frozen-lockfile" in log and "node install.js" in log
