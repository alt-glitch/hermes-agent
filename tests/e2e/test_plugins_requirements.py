"""A plugin's Python packages, through the real `hermes` process and a real package index.

A local PEP 503 index (an HTTP server on loopback) serves a wheel built here; uv, driven by pm, resolves the
plugin's pin from it into the plugin's own side environment. What a user sees is `main`'s: the consent
question's words, a non-interactive install that leaves the plugin installed but disabled, `hermes plugins
enable` preparing the packages, the plugin's own command importing them, and removal taking them away.
A pin that would change a package Hermes uses is refused at enable and Hermes' environment is untouched.
"""

import base64
import hashlib
import io
import os
import subprocess
import sys
import threading
import zipfile
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from importlib import metadata
from pathlib import Path

import pytest

HERMES = Path(sys.executable).with_name("hermes")

MANIFEST = """\
[plugin]
id = "packaged"
name = "Packaged"
version = "1.0.0"
api = 1
python = [{pins}]

[[cli]]
name = "packaged"
help = "Print a value from the plugin's own package"
handler = "cli:run"
"""

CODE = """\
import hermes_test_dep


def run(args, ctx) -> int:
    print("value=" + hermes_test_dep.VALUE)
    return 0
"""


def wheel(name: str, version: str, module: str, requires: tuple[str, ...] = ()) -> tuple[str, bytes]:
    """A minimal pure-Python wheel (PEP 427), written by hand so the test needs no build backend."""
    dist = f"{name.replace('-', '_')}-{version}"
    files = {f"{module}/__init__.py": f'VALUE = "{name}-{version}"\n',
             f"{dist}.dist-info/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
             + "".join(f"Requires-Dist: {r}\n" for r in requires),
             f"{dist}.dist-info/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
                                        "Tag: py3-none-any\n"}
    record = []
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, text in files.items():
            data = text.encode()
            archive.writestr(path, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            record.append(f"{path},sha256={digest},{len(data)}")
        record.append(f"{dist}.dist-info/RECORD,,")
        archive.writestr(f"{dist}.dist-info/RECORD", "\n".join(record) + "\n")
    return f"{dist}-py3-none-any.whl", buffer.getvalue()


@pytest.fixture
def index(tmp_path: Path) -> Iterator[str]:
    """`/simple/<project>/` pages linking wheels under `/files/`, as any PEP 503 index serves them."""
    root = tmp_path / "index"
    # The index also serves a Markdown (a base dependency of every install) that is not the version Hermes runs
    # with: resolved alone, the greedy plugin's requirement would be satisfied by it; resolved against Hermes'
    # versions, it cannot be.
    assert metadata.version("Markdown") != "1.0.0"
    wheels = [("hermes-test-dep", "1.0.0", "hermes_test_dep", ()),
              ("markdown", "1.0.0", "markdown_stand_in", ()),
              ("hermes-test-greedy", "1.0.0", "hermes_test_greedy", ("markdown==1.0.0",))]
    for name, version, module, requires in wheels:
        filename, data = wheel(name, version, module, requires)
        (root / "files").mkdir(parents=True, exist_ok=True)
        (root / "files" / filename).write_bytes(data)
        page = root / "simple" / name
        page.mkdir(parents=True)
        sha = hashlib.sha256(data).hexdigest()
        (page / "index.html").write_text(f'<a href="../../files/{filename}#sha256={sha}">{filename}</a>\n')
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/simple"
    server.shutdown()
    server.server_close()
    thread.join()


def run(home: Path, index: str, *args: str) -> subprocess.CompletedProcess[str]:
    keep = ("HERMES_RUNTIME_DIR",)  # the store's Python and uv, so pm builds without downloading them
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_") or k in keep}
    env.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="120", UV_DEFAULT_INDEX=index, UV_OFFLINE="0")
    return subprocess.run([str(HERMES), *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=600, check=False, cwd=home.parent)


def plugin(tmp_path: Path, *pins: str) -> Path:
    source = tmp_path / "packaged"
    source.mkdir()
    (source / "plugin.toml").write_text(MANIFEST.format(pins=", ".join(f'"{p}"' for p in pins)))
    (source / "cli.py").write_text(CODE)
    return source


def test_packages_are_asked_for_prepared_at_enable_used_and_removed(tmp_path: Path, index: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    source = plugin(tmp_path, "hermes-test-dep==1.0.0")

    installed = run(home, index, "plugins", "install", str(source), "--enable")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "Packaged declares Python dependencies:\n  - hermes-test-dep==1.0.0" in installed.stdout
    assert "Non-interactive install — skipping dependency install. Run `hermes plugins enable` when ready to " \
           "prepare them." in installed.stdout
    assert "Enable it with: hermes plugins enable packaged" in installed.stdout
    listed = run(home, index, "plugins", "list")
    assert "not enabled" in listed.stdout.split("packaged", 1)[1].splitlines()[0]

    enabled = run(home, index, "plugins", "enable", "packaged")
    assert enabled.returncode == 0, enabled.stdout + enabled.stderr
    assert "✓ Plugin packaged enabled." in enabled.stdout
    used = run(home, index, "packaged")
    assert used.returncode == 0, used.stdout + used.stderr
    assert used.stdout.strip() == "value=hermes-test-dep-1.0.0"
    with pytest.raises(metadata.PackageNotFoundError):  # Hermes' own environment never got it
        metadata.version("hermes-test-dep")
    assert (home / "environments" / "plugin-packaged").is_dir()

    removed = run(home, index, "plugins", "remove", "packaged")
    assert removed.returncode == 0, removed.stdout + removed.stderr
    assert not (home / "environments" / "plugin-packaged").exists()


def test_yes_deps_prepares_without_asking(tmp_path: Path, index: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    installed = run(home, index, "plugins", "install", str(plugin(tmp_path, "hermes-test-dep==1.0.0")),
                    "--yes-deps", "--enable")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "Consent given up front — preparing them without prompting." in installed.stdout
    assert "✓ Plugin packaged enabled." in installed.stdout
    assert run(home, index, "packaged").stdout.strip() == "value=hermes-test-dep-1.0.0"


def test_a_pin_that_would_change_a_package_hermes_uses_is_refused(tmp_path: Path, index: str) -> None:
    home = tmp_path / "home"
    home.mkdir()
    installed = run(home, index, "plugins", "install", str(plugin(tmp_path, "hermes-test-greedy==1.0.0")),
                    "--no-deps")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert "--no-deps: skipping dependency consent; the plugin stays disabled." in installed.stdout
    enabled = run(home, index, "plugins", "enable", "packaged")
    assert enabled.returncode == 1
    assert "packaged was not enabled: its Python packages could not be prepared" in enabled.stdout
    listed = run(home, index, "plugins", "list")
    assert "not enabled" in listed.stdout.split("packaged", 1)[1].splitlines()[0]
    command = run(home, index, "packaged")
    assert command.returncode != 0 and "value=" not in command.stdout


CHILD = """\
import subprocess


def run(args, ctx) -> int:
    child = ctx.plugin.python_child()
    code = "import os, hermes_test_dep; print(hermes_test_dep.VALUE, os.environ.get('OPENAI_API_KEY', '-'), " \\
           "os.environ['HERMES_HOME'])"
    done = subprocess.run([*child.argv, "-c", code], env=dict(child.environ), capture_output=True, text=True)
    print(done.stdout.strip() or done.stderr.strip())
    return done.returncode
"""


def test_a_child_python_imports_the_plugins_packages_and_gets_no_credentials(tmp_path: Path, index: str,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """(1.6) `python_child()`: a helper the plugin starts (google-meet's bot) imports the plugin's side environment
    with Hermes' interpreter; a provider key Hermes holds is not passed on (`main`'s served_profile_child_env)."""
    home = tmp_path / "home"
    home.mkdir()
    source = plugin(tmp_path, "hermes-test-dep==1.0.0")
    (source / "plugin.toml").write_text((source / "plugin.toml").read_text().replace("api = 1", 'api = "1.6"'))
    (source / "cli.py").write_text(CHILD)
    installed = run(home, index, "plugins", "install", str(source), "--yes-deps", "--enable")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-reach-the-child")   # Hermes' own environment has it
    used = run(home, index, "packaged")
    assert used.returncode == 0, used.stdout + used.stderr
    assert used.stdout.strip() == f"hermes-test-dep-1.0.0 - {home}"
