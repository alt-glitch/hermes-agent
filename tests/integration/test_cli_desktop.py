"""Desktop launcher boundary: real child processes, a disposable tree and a scripted toolchain."""

import json
import platform
import subprocess
import sys
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import clean_env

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
