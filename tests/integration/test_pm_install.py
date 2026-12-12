"""`python -m pm` end to end: real archives from a local file server, a real uv and CPython,
real files, real subprocesses.

The upstream is an HTTP server on 127.0.0.1 serving tarballs of the Python and uv builds this
host already has (main's store at `_refs/baseline-runtime`) and small stand-in archives for the
other tools. Each test runs pm from a temp checkout (a copy of `src/pm` with its own lock.json
pointing at that server) with HERMES_HOME and the store in a temp dir and uv offline.
"""

import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
REFS = Path("/home/dev/workspaces/_refs")
RUNTIME = REFS / "baseline-runtime"
FIXTURES = REFS / "tmp" / "pm" / "fixtures"
UV_CACHE = REFS / "uv-cache"
PYTHON_ENTRY, UV_ENTRY = "python-3.14.9+20261021-linux-x64", "uv-0.13.5-linux-x64"
pytestmark = pytest.mark.skipif(not (RUNTIME / PYTHON_ENTRY).is_dir() or sys.platform != "linux",
                                reason="needs this host's CPython and uv builds")
STAND_INS = {"node": "bin/node", "npm": "package/bin/npm-cli.js", "pnpm": "package/pnpm", "ripgrep": "rg",
             "ffmpeg": "bin/ffmpeg", "cua-driver": "cua-driver", "chromium": "chrome-linux64/chrome"}


def _tar_of(directory: Path, top: str) -> bytes:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    cached = FIXTURES / f"{top}.tar.gz"
    if not cached.exists():
        partial = cached.with_suffix(".part")
        with tarfile.open(partial, "w:gz", compresslevel=1) as tar:
            tar.add(directory, arcname=top)
        partial.rename(cached)
    return cached.read_bytes()


def _stand_in(name: str, relative: str, version: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        path = relative if relative.startswith("package/") else f"{name}-{version}/{relative}"
        if name == "chromium":
            path = relative
        data = f"#!/bin/sh\necho {name} {version}\n".encode()
        info = tarfile.TarInfo(path)
        info.size, info.mode = len(data), 0o755
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class Upstream:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.hits: list[str] = []
        files, hits = self.files, self.hits

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                hits.append(self.path)
                body = files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                del format, args

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def serve(self, name: str, body: bytes) -> dict[str, str]:
        self.files[f"/{name}"] = body
        url = f"http://127.0.0.1:{self.httpd.server_port}/{name}"
        return {"url": url, "sha256": hashlib.sha256(body).hexdigest()}


@pytest.fixture(scope="module")
def upstream() -> Iterator[Upstream]:
    server = Upstream()
    yield server
    server.httpd.shutdown()


def test_download_repairs_changed_cache_bytes_and_then_works_offline(tmp_path: Path, upstream: Upstream) -> None:
    from pm.artifacts.download import fetch

    data = b"pinned package"
    artifact = upstream.serve("cached.tar.gz", data)
    cached = tmp_path / artifact["sha256"]
    cached.write_bytes(b"changed bytes!")
    hits = len(upstream.hits)
    assert fetch(artifact["url"], cached.name, tmp_path).read_bytes() == data
    assert fetch(artifact["url"], cached.name, tmp_path) == cached
    assert upstream.hits[hits:] == ["/cached.tar.gz"]


def test_download_rejects_a_non_digest_before_opening_paths(tmp_path: Path) -> None:
    from pm.artifacts.download import DownloadError, fetch

    source = tmp_path / "upstream"
    source.write_bytes(b"not a pin")
    with pytest.raises(DownloadError, match="invalid sha256"):
        fetch(source.as_uri(), "../old", tmp_path / "downloads")
    assert not (tmp_path / "old.lock").exists()


def test_download_checks_the_bytes_it_is_about_to_publish(tmp_path: Path, upstream: Upstream) -> None:
    from pm.artifacts.download import DownloadError, fetch

    artifact = upstream.serve("changed.tar.gz", b"x" * (1 << 20))
    final = tmp_path / artifact["sha256"]

    def change(_done: int, _total: int) -> None:
        with final.with_suffix(".part").open("r+b") as part:
            part.write(b"!")

    with pytest.raises(DownloadError, match="sha256 mismatch"):
        fetch(artifact["url"], final.name, tmp_path, progress=change)
    assert not final.exists()


@pytest.mark.parametrize("link", ["symbolic", "hard"])
def test_download_never_resumes_into_another_file(tmp_path: Path, upstream: Upstream, link: str) -> None:
    from pm.artifacts.download import fetch

    artifact = upstream.serve("pinned.tar.gz", b"pinned")
    other = tmp_path / "user-file"
    other.write_bytes(b"unrelated")
    part = tmp_path / (artifact["sha256"] + ".part")
    if link == "symbolic":
        part.symlink_to(other)
    else:
        part.hardlink_to(other)
    final = fetch(artifact["url"], artifact["sha256"], tmp_path)
    assert other.read_bytes() == b"unrelated"
    assert not final.is_symlink()
    assert final.read_bytes() == b"pinned"


def lock_for(upstream: Upstream, versions: dict[str, str] | None = None) -> dict:
    versions = {"node": "26.0.0", "npm": "12.0.0", "pnpm": "12.0.0", "ripgrep": "15.0.0", "ffmpeg": "9.0.0",
                "cua-driver": "0.5.0", "chromium": "1254+158.0.1.0", **(versions or {})}
    packages = {
        "python": {"version": "3.14.9+20261021", "artifacts": {"linux-x64": upstream.serve(
            "cpython.tar.gz", _tar_of(RUNTIME / PYTHON_ENTRY, "python"))}},
        "uv": {"version": "0.13.5", "artifacts": {"linux-x64": upstream.serve(
            "uv.tar.gz", _tar_of(RUNTIME / UV_ENTRY, "uv-x86_64-unknown-linux-gnu"))}},
    }
    for name, version in versions.items():
        archive = f"{name}-{version}.tgz" if name in ("npm", "pnpm") else f"{name}-{version}.tar.gz"
        artifacts = [upstream.serve(archive, _stand_in(name, STAND_INS[name], version))]
        if name == "pnpm":
            artifacts.append(upstream.serve(f"pnpm-dist-{version}.tgz", _stand_in(name, "package/dist/x.js", version)))
        row = artifacts if len(artifacts) > 1 else artifacts[0]
        packages[name] = {"version": version, "artifacts": {"linux-x64": row}}
    return {"schema": 1, "packages": packages}


def make_checkout(root: Path, lock: dict) -> Path:
    checkout = root / "checkout"
    shutil.copytree(REPO / "src" / "pm", checkout / "src" / "pm", ignore=shutil.ignore_patterns("__pycache__"))
    (checkout / "src" / "pm" / "lock.json").write_text(json.dumps(lock))
    (checkout / "src" / "pm" / "artifact-mirror.json").write_text("{}")
    hello = checkout / "src" / "hello"
    hello.mkdir()
    (hello / "__init__.py").write_text("def main():\n    print('hello from the generation')\n")
    (checkout / "pyproject.toml").write_text(
        '[project]\nname = "hello"\nversion = "0"\nrequires-python = ">=3.14"\ndependencies = []\n'
        '[project.scripts]\nhermes = "hello:main"\n[build-system]\nrequires = ["setuptools==84.1.0"]\n'
        'build-backend = "setuptools.build_meta"\n[tool.setuptools.packages.find]\nwhere = ["src"]\n')
    subprocess.run(["uv", "lock", "--offline", "--project", str(checkout)], check=True, capture_output=True,
                   env={**os.environ, "UV_CACHE_DIR": str(UV_CACHE), "UV_NO_CONFIG": "1"})
    return checkout


def pm(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "HERMES_", "UV_"))}
    env.update(PYTHONPATH=str(root / "checkout" / "src"), HERMES_HOME=str(root / "home"),
               HERMES_RUNTIME_DIR=str(root / "store"), UV_CACHE_DIR=str(UV_CACHE), UV_OFFLINE="1",
               HERMES_PM_RELEASE_AGE_DAYS="0")
    result = subprocess.run([sys.executable, "-m", "pm", *args], cwd=root, env=env, capture_output=True,
                            text=True, timeout=900)
    if check:
        assert result.returncode == 0, result.stdout + result.stderr
    return result


def snapshot(*roots: Path) -> dict[str, tuple[int, int]]:
    found = {}
    for root in roots:
        for path in root.rglob("*"):
            if "__pycache__" not in path.parts and not path.is_symlink():
                stat = path.stat()
                found[str(path)] = (stat.st_mtime_ns, stat.st_size)
    return found


BARE = ["✓ ffmpeg", "✓ node", "✓ npm", "✓ pnpm", "✓ python", "✓ ripgrep", "✓ venv", "✓ chromium", "✓ cua-driver"]


@pytest.fixture(scope="module")
def installed(tmp_path_factory: pytest.TempPathFactory, upstream: Upstream) -> Path:
    root = tmp_path_factory.mktemp("pm")
    make_checkout(root, lock_for(upstream))
    result = pm(root, "install")
    assert [line for line in result.stdout.splitlines() if line.startswith("✓")] == BARE
    return root


def test_a_bare_install_provisions_tools_venv_and_launcher(installed: Path) -> None:
    launcher = installed / "checkout" / ".hermes" / "bin" / "hermes"
    env = {**os.environ, "HERMES_HOME": str(installed / "home"), "HERMES_RUNTIME_DIR": str(installed / "store")}
    run = subprocess.run([str(launcher)], env=env, capture_output=True, text=True, timeout=120)
    assert run.stdout.strip() == "hello from the generation", run.stderr
    status = json.loads(pm(installed, "status").stdout)
    assert status["kind"] == "sync" and status["outcome"] == "ok" and status["venv_rebuild"]["ok"] is True


def test_a_no_op_install_reads_and_writes_nothing(installed: Path, upstream: Upstream) -> None:
    before, hits = snapshot(installed / "home", installed / "store"), len(upstream.hits)
    result = pm(installed, "install")
    assert result.stdout.splitlines() == BARE
    assert snapshot(installed / "home", installed / "store") == before
    assert len(upstream.hits) == hits


def test_env_and_doctor_report_the_install(installed: Path) -> None:
    env = json.loads(pm(installed, "env").stdout)
    assert env["PLAYWRIGHT_BROWSERS_PATH"] == str(installed / "store")
    assert str(installed / "store" / "ripgrep-15.0.0-linux-x64") in env["PATH"].split(os.pathsep)
    # Running the store Python writes bytecode into its own tree; that is not tampering.
    python = next((installed / "store").glob("python-*")) / "bin" / "python3"
    subprocess.run([str(python), "-c", "import csv, difflib, fractions, statistics"], check=True)
    doctor = pm(installed, "doctor").stdout.splitlines()
    assert "✓ ripgrep 15.0.0" in doctor and "✓ python 3.14.9+20261021" in doctor
    assert doctor[-1].startswith("✓ uv cache:")


def test_a_damaged_entry_is_reported_by_doctor_and_replaced_by_an_upgrade(installed: Path, upstream: Upstream) -> None:
    rg = installed / "store" / "ripgrep-15.0.0-linux-x64" / "rg"
    rg.write_text("tampered")
    doctor = pm(installed, "doctor", check=False)
    assert doctor.returncode == 1 and "✗ ripgrep: realized bytes do not match recorded digest" in doctor.stdout
    lock = installed / "checkout" / "src" / "pm" / "lock.json"
    lock.write_text(json.dumps(lock_for(upstream, {"ripgrep": "15.1.0"})))
    pm(installed, "install")
    assert "✓ ripgrep 15.1.0" in pm(installed, "doctor").stdout
    gc = pm(installed, "gc").stdout.splitlines()
    assert "removing ripgrep-15.0.0-linux-x64" in gc
    assert gc[-1].startswith("gc: removed ") and "install state dir(s) of deleted checkouts" in gc[-1]
    assert not (installed / "store" / "ripgrep-15.0.0-linux-x64").exists()


def test_explicit_install_repairs_the_same_pin_in_a_new_entry(tmp_path: Path, upstream: Upstream) -> None:
    make_checkout(tmp_path, lock_for(upstream))
    pm(tmp_path, "install")

    def selected() -> Path:
        path = json.loads(pm(tmp_path, "env", "ripgrep").stdout)["PATH"]
        return Path(path.split(os.pathsep)[0]) / "rg"

    old = selected()
    good = old.read_bytes()
    old.write_bytes(b"changed")
    requests = len(upstream.hits)
    pm(tmp_path, "install", "--trust-recorded")
    assert selected() == old
    pm(tmp_path, "install")
    replacement = selected()
    assert replacement.read_bytes() == good
    assert old.read_bytes() == b"changed"
    replacement.unlink()
    pm(tmp_path, "install", "ripgrep")
    repaired = selected()
    assert repaired.read_bytes() == good
    assert not replacement.exists()
    pm(tmp_path, "install", "ripgrep")
    assert selected() == repaired
    assert len(upstream.hits) == requests
    assert "✓ ripgrep 15.0.0" in pm(tmp_path, "doctor").stdout
    pm(tmp_path, "gc")
    assert not old.parent.exists()
    assert repaired.read_bytes() == good


@pytest.mark.parametrize("damage", ["python", "execute-bit"])
def test_repair_python_keeps_the_existing_launcher_runnable(tmp_path: Path, upstream: Upstream, damage: str) -> None:
    from pm.commands import publish_launchers
    from pm.environments.install import Session
    from pm.layout import Layout

    version = "3.14.9"
    archive = upstream.serve("test-python.tar.gz", _stand_in("python", "bin/python3", version))
    pin = {"version": version, "artifacts": {"linux-x64": archive}}
    checkout = make_checkout(tmp_path, {"schema": 1, "packages": {"python": pin}})
    launcher = checkout / ".hermes" / "bin" / "hermes"
    layout = Layout.resolve({"HERMES_HOME": str(tmp_path / "home"), "HERMES_RUNTIME_DIR": str(tmp_path / "store")},
                            checkout)
    layout = layout._replace(lock_file=checkout / "src" / "pm" / "lock.json")
    pm(tmp_path, "install", "python")
    assert not launcher.exists()  # a first tools-only install does not opt into the app
    assert publish_launchers(Session(layout))
    if damage == "python":
        (layout.store / f"python-{version}-linux-x64" / "bin" / "python3").unlink()
    else:
        launcher.chmod(0o644)
    pm(tmp_path, "install", "python")
    assert os.access(launcher, os.X_OK)
    assert subprocess.check_output([str(launcher)], text=True).strip() == f"python {version}"


def test_activation_restores_a_missing_store_owner_before_gc(tmp_path: Path, upstream: Upstream) -> None:
    version = "15.0.0"
    archive = upstream.serve("test-ripgrep.tar.gz", _stand_in("ripgrep", "rg", version))
    pin = {"version": version, "artifacts": {"linux-x64": archive}}
    make_checkout(tmp_path, {"schema": 1, "packages": {"ripgrep": pin}})
    pm(tmp_path, "install", "--tools-only")
    record = tmp_path / "store" / "store.json"
    state = json.loads(record.read_bytes())
    name, = state["entries"]
    state["entries"][name]["users"] = []
    record.write_text(json.dumps(state))
    pm(tmp_path, "install", "--tools-only", "--trust-recorded")
    pm(tmp_path, "gc")
    assert (tmp_path / "store" / name / "rg").is_file()


def test_a_killed_install_converges_on_the_next_run(tmp_path: Path, upstream: Upstream) -> None:
    make_checkout(tmp_path, lock_for(upstream))
    env = {**os.environ, "PYTHONPATH": str(tmp_path / "checkout" / "src"), "HERMES_HOME": str(tmp_path / "home"),
           "HERMES_RUNTIME_DIR": str(tmp_path / "store"), "UV_CACHE_DIR": str(UV_CACHE), "UV_OFFLINE": "1"}
    child = subprocess.Popen([sys.executable, "-m", "pm", "install"], env=env, stdout=subprocess.PIPE, text=True)
    assert child.stdout is not None
    while (line := child.stdout.readline()) and not line.startswith("✓ npm"):
        pass
    child.send_signal(signal.SIGKILL)
    child.wait()
    result = pm(tmp_path, "install")
    assert [line for line in result.stdout.splitlines() if line.startswith("✓")] == BARE
    assert not [p for p in (tmp_path / "store").iterdir() if p.name.startswith((".staging-", ".trash-"))]


def test_without_and_named_install_record_the_users_choice(tmp_path: Path, upstream: Upstream) -> None:
    make_checkout(tmp_path, lock_for(upstream))
    result = pm(tmp_path, "install", "--without", "agent-browser")
    assert "✓ chromium" not in result.stdout and "✓ cua-driver" in result.stdout
    assert "✓ chromium" not in pm(tmp_path, "install").stdout
    bad = pm(tmp_path, "install", "--without", "nope", check=False)
    assert bad.returncode == 1 and bad.stdout.startswith("✗ --without accepts only optional default packages")
    assert "✓ chromium" in pm(tmp_path, "install", "chromium").stdout
    assert "✓ chromium" in pm(tmp_path, "install").stdout


def test_main_s_store_and_install_records_are_taken_over_in_one_step(tmp_path: Path, upstream: Upstream) -> None:
    """main published node and recorded this checkout as its owner; this pm adopts the entry
    without downloading it, honours main's declined default, and removes main's pointer files."""
    lock = lock_for(upstream)
    checkout = make_checkout(tmp_path, lock)
    from pm.layout import install_key

    key = install_key(checkout)
    node = tmp_path / "store" / "node-26.0.0-linux-x64"
    (node / "bin").mkdir(parents=True)
    (node / "bin" / "node").write_text("#!/bin/sh\necho main's node\n")
    sha = lock["packages"]["node"]["artifacts"]["linux-x64"]["sha256"]
    (tmp_path / "store" / "facts.json").write_text(json.dumps({"schema": 1, "packages": {"node": {
        "entry": node.name, "version": "26.0.0", "target": "linux-x64", "artifacts": [sha], "digest": "x",
        "owners": [key], "env": {"PATH": ["{{store}}/node-26.0.0-linux-x64/bin"]}}}}))
    state = tmp_path / "home" / "installs" / key
    (state / "inputs").mkdir(parents=True)
    (state / "facts.json").write_text('{"schema": 1, "packages": {"venv": {"stamp": "s"}}}')
    (state / "declined-packages.json").write_text('{"schema": 1, "declined": ["agent-browser"]}')
    seen = len(upstream.hits)
    result = pm(tmp_path, "install")
    assert "✓ chromium" not in result.stdout and "✓ node" in result.stdout
    assert not any(hit.startswith("/node-") for hit in upstream.hits[seen:])
    assert (node / "bin" / "node").read_text() == "#!/bin/sh\necho main's node\n"
    assert not (tmp_path / "store" / "facts.json").exists() and not (state / "facts.json").exists()
    assert not (state / "inputs").exists()


def test_environment_prints_only_the_interpreter(installed: Path) -> None:
    result = pm(installed, "environment", "side", "--requirement", "setuptools==84.1.0")
    assert result.stdout.count("\n") == 1 and Path(result.stdout.strip()).is_file()
    again = pm(installed, "environment", "side", "--requirement", "setuptools==84.1.0")
    assert again.stdout == result.stdout
    both = pm(installed, "environment", "side", check=False)
    assert both.returncode == 2 and both.stdout == ""


def test_an_extra_ensured_mid_process_is_importable_in_that_process(tmp_path: Path, upstream: Upstream) -> None:
    """What `hermes.tools` does for an optional dependency: `Extras.ensure` builds a generation
    with the extra and the running process imports from it, without a restart."""
    checkout = make_checkout(tmp_path, lock_for(upstream))
    pyproject = checkout / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace(
        "[build-system]", '[project.optional-dependencies]\ndemo = ["certifi==2026.10.19"]\n'
                          'all = ["hello[demo]"]\nlater = ["certifi==2026.10.19"]\nfresh = ["certifi==2026.10.19"]\n'
                          '[tool.hermes.extras-anchors]\nlater = "certifi"\nfresh = "certifi"\n[build-system]'))
    subprocess.run(["uv", "lock", "--offline", "--project", str(checkout)], check=True, capture_output=True,
                   env={**os.environ, "UV_CACHE_DIR": str(UV_CACHE), "UV_NO_CONFIG": "1"})
    pm(tmp_path, "install", "--without", "later")
    python = next((tmp_path / "store").glob("python-*")) / "bin" / "python3"
    code = ("import sys; from pm import Extras, Layout; e = Extras.load(Layout.resolve()); "
            "print(e.declared, e.available('later'), e.supported('later'));"
            "\ntry:\n    e.ensure('later')\nexcept Exception as error:\n    print('refused:', error)\n"
            "import pm; pm.Extras  # the package root resolves lazily\n"
            "import subprocess\n")
    env = {**os.environ, "PYTHONPATH": str(checkout / "src"), "HERMES_HOME": str(tmp_path / "home"),
           "HERMES_RUNTIME_DIR": str(tmp_path / "store"), "UV_CACHE_DIR": str(UV_CACHE), "UV_OFFLINE": "1"}
    refused = subprocess.run([str(python), "-c", code], env=env, capture_output=True, text=True, timeout=600)
    assert "('all', 'demo', 'fresh', 'later') False True" in refused.stdout
    assert "refused: venv: extra 'later' was left out with --without" in refused.stdout, refused.stderr
    family = next((tmp_path / "home" / "installs").iterdir()) / "venv"
    before = json.loads((family / "selected.json").read_text())["generation"]
    ensured = subprocess.run([str(python), "-c", "from pm import Extras, Layout; e = Extras.load(Layout.resolve()); "
                              "e.ensure('fresh'); import certifi; print('imported', certifi.__name__)"],
                             env=env, capture_output=True, text=True, timeout=600)
    assert ensured.stdout.strip() == "imported certifi", ensured.stderr
    after = json.loads((family / "selected.json").read_text())["generation"]
    assert after != before, "ensure must build and select a generation holding the extra"
    assert json.loads((family / after / "manifest.json").read_text())["extras"] == ["all", "fresh"]


def test_gc_on_a_store_main_still_uses_keeps_what_main_records(tmp_path: Path, upstream: Upstream) -> None:
    """A gc before any install here: main's rows (owned by a checkout still on main, or with no
    owners at all) keep their trees; a directory main does not record goes."""
    make_checkout(tmp_path, lock_for(upstream))
    store, other = tmp_path / "store", tmp_path / "home" / "installs" / "0123456789abcdef"
    (other / "environments" / "g1" / "venv").mkdir(parents=True)
    (other / "facts.json").write_text('{"schema": 1, "packages": {"venv": {"environment": "x"}}}')
    rows = {}
    for name, owners in (("node", ["0123456789abcdef"]), ("chromium", None)):
        entry = store / f"{name}-1-linux-x64"
        entry.mkdir(parents=True)
        (entry / "file").write_text(name)
        rows[name] = {"entry": entry.name, "version": "1", "target": "linux-x64", "artifacts": ["a" * 64],
                      "digest": "x", **({"owners": owners} if owners else {})}
    (store / "facts.json").write_text(json.dumps({"schema": 1, "packages": rows}))
    (store / "stray-1-linux-x64").mkdir()
    gc = pm(tmp_path, "gc").stdout.splitlines()
    assert gc[0] == "removing stray-1-linux-x64"
    assert (store / "node-1-linux-x64" / "file").exists() and (store / "chromium-1-linux-x64" / "file").exists()
    assert (other / "environments" / "g1" / "venv").is_dir(), "main's selected venv belongs to main"
