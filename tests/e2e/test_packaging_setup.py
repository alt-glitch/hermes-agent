"""Hermes Setup (`apps/setup`, `just setup build`) as a person uses it: the built window, started through
WebKitGTK's WebDriver (`tauri-driver`) under a virtual display inside the builder image, clicked and read.

- Install runs every stage the installer lists, in order, each with `-Json -NonInteractive` and the
  background-at-login choice; a stage that needs a person is left for later and the success screen says
  which command finishes it; the live output shows the installer's lines without their colour codes.
- A stage that fails stops the install there: the window names the stage and the installer's reason,
  later stages never start, and "Try again" runs the install again.
- Unticking "Run Hermes in the background at login" passes `-NoGatewayService`.
- A pin (`HERMES_SETUP_COMMIT` / `_BRANCH`, or baked in at build time) reaches every call as `-Commit` /
  `-Branch`; without `HERMES_SETUP_INSTALLER` the installer at that revision is downloaded
  (`<source>/<revision>/packaging/install.sh`) on every attempt, so "Try again" after a failed download
  fetches it again.
- While a live `hermes update` holds the install (`.hermes-update-in-progress`) the window says so and
  runs nothing; a finished install (`.hermes-bootstrap-complete`) is named and offered as a repair.
- `--update` (`main`'s `Hermes-Setup --update`) runs `hermes update --yes` for its target in the window, with
  its output live; a failure names the exit code, a held update says what holds it, "Try again" reruns it.
- Cancel (`main`'s cancel_bootstrap) stops the running stage and everything it started, no later stage
  starts, the window says "cancelled by user", and "Try again" installs. A stage that leaves a process
  holding its output (a started gateway) still finishes (`main` b94a1613e3). Every line the window shows is
  also in `<home>/logs/bootstrap-installer.log`, named on the failure screen, whose "Open logs" hands its
  folder to the system's opener (`xdg-open`, as `main`'s opener plugin does).

- The deb as built, with no override and no pin, runs the install.sh it carries: its real manifest is the
  window's list and its real stages run (prerequisites, a clone of this tree, the config) until Cancel stops
  the dependency download with nothing left running.

Elsewhere the installer is the protocol stand-in `data/setup_installer.sh` (the real installers' protocol is held by
test_packaging_install.py); `hermes` is the stand-in `data/setup_hermes.sh` (`hermes update` itself is held
by the update tests). Opt-in: `HERMES_TEST_SETUP=<folder holding the built hermes-setup binary>`,
with `HERMES_TEST_SETUP_IMAGE` the builder image (default hermes-setup-builder:1, `just setup builder`).
"""

import http.server
import json
import os
import selectors
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

BUILT = os.environ.get("HERMES_TEST_SETUP", "")
IMAGE = os.environ.get("HERMES_TEST_SETUP_IMAGE", "hermes-setup-builder:1")
INSTALLER = Path(__file__).parent / "data" / "setup_installer.sh"
HERMES = Path(__file__).parent / "data" / "setup_hermes.sh"
pytestmark = [
    pytest.mark.platforms("linux"),
    pytest.mark.skipif(not BUILT or shutil.which("docker") is None, reason="set HERMES_TEST_SETUP to the built app"),
]
#: Resolves once `{0}` (a page expression) is truthy, watching the page for changes instead of polling.
_WAIT = """
const done = arguments[arguments.length - 1];
const probe = () => {{ const value = ({0}); if (value) {{ done(value); return true; }} return false; }};
if (!probe()) new MutationObserver((_, watch) => {{ if (probe()) watch.disconnect(); }})
    .observe(document.body, {{ subtree: true, childList: true, attributes: true, characterData: true }});
"""
STATES = "[...document.querySelectorAll('#stages li')].map(li => [li.dataset.stage, li.dataset.state])"


class Window:
    """One WebDriver session on the Setup window."""

    def __init__(self, port: int, container: str) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.session = ""
        self.container = container

    def alive(self, pid: str) -> bool:
        """Whether process `pid` of the window's container runs."""
        return subprocess.run(["docker", "exec", self.container, "kill", "-0", pid], capture_output=True,
                              timeout=60, check=False).returncode == 0

    def call(self, method: str, path: str, body: object = None) -> object:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{self.base}{path}", data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read() or b"{}").get("value")

    def open(self, args: list[str], app: str) -> None:
        answer = self.call("POST", "/session", {"capabilities": {"alwaysMatch": {
            "tauri:options": {"application": app, "args": args}}}})
        assert isinstance(answer, dict)
        self.session = str(answer["sessionId"])
        self.call("POST", f"/session/{self.session}/timeouts", {"script": 120_000})

    def run(self, expression: str) -> object:
        return self.call("POST", f"/session/{self.session}/execute/sync",
                         {"script": f"return {expression}", "args": []})

    def wait(self, expression: str) -> object:
        return self.call("POST", f"/session/{self.session}/execute/async",
                         {"script": _WAIT.format(expression), "args": []})

    def click(self, selector: str) -> None:
        found = self.call("POST", f"/session/{self.session}/element", {"using": "css selector", "value": selector})
        assert isinstance(found, dict)
        self.call("POST", f"/session/{self.session}/element/{next(iter(found.values()))}/click", {})

    def text(self, element_id: str) -> str:
        return str(self.run(f"document.getElementById('{element_id}').textContent"))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _healthy(name: str, since: str, deadline: float = 240) -> None:
    """Wait for the container's health check (the driver's `/status`) to turn healthy: docker reports it."""
    events = subprocess.Popen(["docker", "events", "--since", since, "--filter", f"container={name}", "--filter",
                               "event=health_status", "--format", "{{.Action}}"], stdout=subprocess.PIPE, text=True)
    assert events.stdout is not None
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(events.stdout, selectors.EVENT_READ)
            end = time.monotonic() + deadline
            while (left := end - time.monotonic()) > 0 and selector.select(left):
                if events.stdout.readline().strip() == "health_status: healthy":
                    return
    finally:
        events.kill()
        events.wait()
    logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True, check=False)
    raise AssertionError(f"tauri-driver never answered: {logs.stdout[-2000:]}{logs.stderr[-2000:]}")


#: Files to put in the home (relative path: text) before the window starts; set by a test.
files: dict[str, str] = {}


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Callable[..., tuple[Window, Path]]]:
    names: list[str] = []
    files.clear()

    def launch(args: list[str] | None = None, app: str = "/setup/hermes-setup", prepare: tuple[str, ...] = (),
               **env: str) -> tuple[Window, Path]:
        """`prepare`: a command run in the container before the window opens (as root)."""
        port, native = _free_port(), _free_port()
        work = tmp_path / f"run{len(names)}"
        work.mkdir(exist_ok=True)  # a test may have put files there first
        shutil.copy(INSTALLER, work / "install.sh")
        shutil.copy(HERMES, work / "hermes")
        (work / "calls").touch()
        os.chmod(work, 0o777)
        os.chmod(work / "calls", 0o666)
        name = f"hermes-setup-e2e-{uuid.uuid4().hex[:8]}"
        names.append(name)
        since = subprocess.run(["docker", "info", "--format", "{{.SystemTime}}"], capture_output=True, text=True,
                               check=True).stdout.strip()
        (work / "home").mkdir()
        os.chmod(work / "home", 0o777)
        for relative, text in files.items():
            (work / "home" / relative).parent.mkdir(parents=True, exist_ok=True)
            (work / "home" / relative).write_text(text)
        variables = {"SETUP_CALLS": "/work/calls", "HERMES_SETUP_INSTALLER": "/work/install.sh",
                     "HERMES_SETUP_HERMES": "/work/hermes", "HERMES_HOME": "/work/home", **env}
        started = subprocess.run(
            # --init: xvfb-run as PID 1 never sees Xvfb's ready signal, so it never starts the driver.
            ["docker", "run", "-d", "--init", "--name", name, "--network", "host",
             "--security-opt", "seccomp=unconfined",
             "-v", f"{Path(BUILT).resolve()}:/setup:ro", "-v", f"{work}:/work",
             "--health-cmd", f"curl -sf http://127.0.0.1:{port}/status", "--health-interval", "2s",
             "--health-start-period", "60s", "--health-start-interval", "1s",
             *[f"-e{key}={value}" for key, value in variables.items()],
             IMAGE, "xvfb-run", "-a", "tauri-driver", "--port", str(port), "--native-port", str(native)],
            capture_output=True, text=True, timeout=120, check=False)
        assert started.returncode == 0, started.stderr
        _healthy(name, since)
        if prepare:
            prepared = subprocess.run(["docker", "exec", name, *prepare], capture_output=True, text=True,
                                      timeout=300, check=False)
            assert prepared.returncode == 0, prepared.stdout + prepared.stderr
        window = Window(port, name)
        window.open(args or [], app)
        return window, work / "calls"

    yield launch
    for name in names:
        # The window runs as root in the container: what it wrote under /work goes back to this user.
        subprocess.run(["docker", "exec", name, "chown", "-R", f"{os.getuid()}:{os.getgid()}", "/work"],
                       capture_output=True, timeout=60, check=False)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60, check=False)


def test_install_runs_every_stage_and_says_what_is_left(start: Callable[..., tuple[Window, Path]]) -> None:
    window, calls = start()
    window.click("#install")
    window.wait("!document.getElementById('success').hidden")
    assert window.run(STATES) == [["prerequisites", "done"], ["repository", "done"], ["setup", "skipped"],
                                  ["complete", "done"]]
    assert window.text("skipped") == (
        "Configure API keys and settings was left for later: run `hermes setup` in a terminal.")
    output = window.text("output")
    assert "→ running repository" in output and "\x1b" not in output
    assert "a warning on stderr from complete" in output
    assert calls.read_text().splitlines() == ["-Manifest", *(
        f"-Stage {stage} -Json -NonInteractive -InstallGatewayService"
        for stage in ("prerequisites", "repository", "setup", "complete"))]


def test_a_failing_stage_stops_the_install_and_try_again_reruns_it(
    start: Callable[..., tuple[Window, Path]],
) -> None:
    window, calls = start(SETUP_FAIL="repository")
    window.click("#install")
    window.wait("!document.getElementById('failure').hidden")
    assert window.run(STATES) == [["prerequisites", "done"], ["repository", "failed"], ["setup", "waiting"],
                                  ["complete", "waiting"]]
    assert window.text("progress-title") == "Hermes could not be installed"
    assert window.text("failure-stage") == "The step “Download Hermes Agent” did not finish."
    assert window.text("failure-reason") == "git clone failed: network unreachable"
    assert window.run("document.getElementById('output-box').open") is True
    assert [line.split()[1] for line in calls.read_text().splitlines()[1:]] == ["prerequisites", "repository"]
    window.wait("!document.getElementById('log-path').hidden")
    assert window.text("log-path") == "Log: /work/home/logs/bootstrap-installer.log"
    log = (calls.parent / "home" / "logs" / "bootstrap-installer.log").read_text().splitlines()
    # main's tracing lines: the message, then the stage; colour codes written out, never raw.
    assert any(" INFO bootstrap.log: " in line and line.endswith("m running repository stage=repository")
               for line in log)
    assert any(line.endswith(" WARN bootstrap.log: stderr: a warning on stderr from repository stage=repository")
               for line in log)
    assert not any("\x1b" in line for line in log)
    window.click("#retry")
    window.wait("document.querySelectorAll('#stages li[data-state=failed]').length === 1 && "
                "!document.getElementById('failure').hidden && "
                "document.querySelectorAll('#stages li').length === 4")
    assert calls.read_text().splitlines().count("-Manifest") == 2


def test_open_logs_shows_the_log_folder_in_the_file_manager(
    start: Callable[..., tuple[Window, Path]], tmp_path: Path,
) -> None:
    """`main`'s failure screen "Open logs" (failure.tsx, paths.rs open_log_dir through tauri-plugin-opener): the
    installer log's folder goes to the desktop's opener. The container's `xdg-open` is a stand-in that writes its
    arguments to a pipe this test reads, so the call is seen when it happens."""
    work = tmp_path / "run0"
    work.mkdir()
    os.mkfifo(work / "opened", 0o666)
    opener = ("printf '#!/bin/sh\\necho \"$*\" > /work/opened\\n' > /usr/local/bin/xdg-open"
              " && chmod 755 /usr/local/bin/xdg-open")
    # Read and write ends held here: the stand-in's open never blocks, and a read never sees end-of-file.
    pipe = os.open(work / "opened", os.O_RDWR | os.O_NONBLOCK)
    try:
        window, _calls = start(prepare=("sh", "-c", opener), SETUP_FAIL="repository")
        window.click("#install")
        window.wait("!document.getElementById('failure').hidden")
        window.click("#open-logs")
        with selectors.DefaultSelector() as selector:
            selector.register(pipe, selectors.EVENT_READ)
            assert selector.select(120), "the opener was never called"
        assert os.read(pipe, 4096).decode().split() == ["/work/home/logs"]
        window.wait("!document.getElementById('open-logs').disabled")
        assert window.run("document.getElementById('open-logs-error').hidden") is True
    finally:
        os.close(pipe)


def test_cancel_stops_the_stage_and_what_it_started_and_try_again_installs(
    start: Callable[..., tuple[Window, Path]],
) -> None:
    files["block-stage"] = "repository"
    window, calls = start()
    window.click("#install")
    window.wait("document.getElementById('output').textContent.includes('waiting in repository')")
    held = (calls.parent / "home" / "held-pid").read_text().strip()
    assert window.alive(held)
    window.click("#cancel")
    window.wait("!document.getElementById('failure').hidden")
    assert window.run(STATES) == [["prerequisites", "done"], ["repository", "failed"], ["setup", "waiting"],
                                  ["complete", "waiting"]]
    assert window.text("failure-reason") == "cancelled by user"
    assert window.run("document.getElementById('cancel').hidden") is True
    assert not window.alive(held), "the cancelled stage left a process running"
    assert [line.split()[1] for line in calls.read_text().splitlines()[1:]] == ["prerequisites", "repository"]
    (calls.parent / "home" / "block-stage").unlink()
    window.click("#retry")
    window.wait("!document.getElementById('success').hidden")
    assert calls.read_text().splitlines().count("-Manifest") == 2


def test_a_stage_that_leaves_a_process_holding_its_output_still_finishes(
    start: Callable[..., tuple[Window, Path]],
) -> None:
    files["linger-stage"] = "prerequisites"
    window, _calls = start()
    window.click("#install")
    window.wait("!document.getElementById('success').hidden")
    assert window.run(STATES) == [["prerequisites", "done"], ["repository", "done"], ["setup", "skipped"],
                                  ["complete", "done"]]


def test_the_background_choice_reaches_the_installer(start: Callable[..., tuple[Window, Path]]) -> None:
    window, calls = start()
    window.click("#gateway-service")
    window.click("#install")
    window.wait("!document.getElementById('success').hidden")
    stages = [line for line in calls.read_text().splitlines() if line.startswith("-Stage")]
    assert stages and all(line.endswith("-NonInteractive -NoGatewayService") for line in stages)


SHA = "02d26981d3d4ad50e142399b8476f59ad5953ff0"


def test_a_pin_reaches_every_call(start: Callable[..., tuple[Window, Path]]) -> None:
    window, calls = start(HERMES_SETUP_COMMIT=SHA, HERMES_SETUP_BRANCH="feature/x")
    window.click("#install")
    window.wait("!document.getElementById('success').hidden")
    lines = calls.read_text().splitlines()
    assert lines[0] == f"-Manifest -Commit {SHA} -Branch feature/x"
    assert all(line.endswith(f"-InstallGatewayService -Commit {SHA} -Branch feature/x") for line in lines[1:])


class Source:
    """The repository's raw files over HTTP: what it holds, and every path asked for."""

    def __init__(self, root: Path) -> None:
        self.root, self.asked = root, []
        source = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                source.asked.append(self.path)
                path = source.root / self.path.lstrip("/")
                body = path.read_bytes() if path.is_file() else b"404"
                self.send_response(200 if path.is_file() else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def publish(self, revision: str) -> None:
        target = self.root / revision / "packaging" / "install.sh"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(INSTALLER, target)


@pytest.fixture
def source(tmp_path: Path) -> Iterator[Source]:
    served = Source(tmp_path / "raw")
    yield served
    served.server.shutdown()


def test_a_pinned_installer_is_downloaded_at_its_revision_and_fetched_again_on_retry(
    start: Callable[..., tuple[Window, Path]], source: Source,
) -> None:
    window, calls = start(HERMES_SETUP_INSTALLER="", HERMES_SETUP_SOURCE=source.url, HERMES_SETUP_COMMIT=SHA)
    window.click("#install")
    window.wait("!document.getElementById('failure').hidden")
    assert window.text("failure-reason") == (
        f"could not download the installer for {SHA[:12]} (HTTP 404): {source.url}/{SHA}/packaging/install.sh")
    assert calls.read_text() == ""  # nothing ran
    source.publish(SHA)
    window.click("#retry")
    window.wait("!document.getElementById('success').hidden")
    assert source.asked == [f"/{SHA}/packaging/install.sh"] * 2
    assert calls.read_text().splitlines()[0] == f"-Manifest -Commit {SHA}"


# The marker as `hermes update` writes it, its owner the container's first process: written inside the container
# once it runs, so its `ct` is not older than that process (written before the start, a container slow to start
# under load made the owner look like a reused pid, past the 2 s tolerance).
_LIVE_MARKER = ("sh", "-c", 'printf "1\\n2026-12-14T00:00:00+00:00\\nct:%s\\n" "$(date +%s.%N)" '
                            "> /work/home/.hermes-update-in-progress")


def test_an_update_holding_the_install_stops_setup_before_anything_runs(
    start: Callable[..., tuple[Window, Path]],
) -> None:
    """The marker as `hermes update` writes it; its owner is the container's first process, alive."""
    window, calls = start(prepare=_LIVE_MARKER)
    window.wait("!document.getElementById('state').hidden")
    held = "An update is still finishing (process 1). Setup will not change Hermes while it runs"
    assert held in window.text("state")
    window.click("#install")
    window.wait("!document.getElementById('failure').hidden")
    assert held in window.text("failure-reason")
    assert calls.read_text() == ""


def test_a_stale_update_marker_does_not_hold(start: Callable[..., tuple[Window, Path]]) -> None:
    """A pid that is not running (or a reused one, younger than the marker) holds nothing."""
    files[".hermes-update-in-progress"] = f"1\n2026-12-14T00:00:00+00:00\nct:{time.time() - 3600:.3f}\n"
    window, _calls = start()
    window.click("#install")
    window.wait("!document.getElementById('success').hidden")


def test_a_finished_install_is_named_and_offered_as_a_repair(start: Callable[..., tuple[Window, Path]]) -> None:
    files["hermes-agent/.hermes-bootstrap-complete"] = json.dumps(
        {"schemaVersion": 1, "pinnedCommit": SHA, "pinnedBranch": "main", "completedAt": "2026-12-14T00:00:00Z"})
    window, _calls = start()
    window.wait("!document.getElementById('state').hidden")
    assert window.text("state") == f"Hermes Agent is installed ({SHA[:12]} on main)."
    assert window.text("install") == "Repair"


def test_update_mode_runs_hermes_update_for_its_target(start: Callable[..., tuple[Window, Path]]) -> None:
    window, calls = start(args=["--update", "--branch", "feature/x"])
    window.wait("!document.getElementById('success').hidden")
    assert window.run(STATES) == [["update", "done"]]
    assert window.text("ready-title") == "Hermes is up to date"
    output = window.text("output")
    assert "→ Fetching updates" in output and "✓ Update complete!" in output and "\x1b" not in output
    assert "a note on stderr from hermes" in output
    assert calls.read_text().splitlines() == ["hermes update --yes --branch feature/x"]
    assert window.run("document.getElementById('cancel').hidden") is True  # main's Cancel never reached an update
    log = (calls.parent / "home" / "logs" / "bootstrap-installer.log").read_text()
    assert " INFO bootstrap.log: ✓ Update complete! stage=update\n" in log


def test_an_update_that_fails_says_why_and_try_again_runs_it_again(
    start: Callable[..., tuple[Window, Path]],
) -> None:
    files["update-exit"] = "1"
    window, calls = start(args=["--update"])
    window.wait("!document.getElementById('failure').hidden")
    assert window.run(STATES) == [["update", "failed"]]
    assert window.text("progress-title") == "Hermes could not be updated"
    assert window.text("failure-stage") == "The step “Update Hermes Agent” did not finish."
    assert window.text("failure-reason") == "hermes update failed (exit 1). The output shows what went wrong."
    held = "✗ Another `hermes update` is running on this install. Wait for it to finish, then run it again."
    (calls.parent / "home" / "update-exit").write_text("2")
    window.click("#retry")
    window.wait(f"document.getElementById('failure-reason').textContent === {json.dumps(held)}")
    (calls.parent / "home" / "update-exit").unlink()
    window.click("#retry")
    window.wait("!document.getElementById('success').hidden")
    assert calls.read_text().splitlines() == ["hermes update --yes --branch main"] * 3


def test_an_update_holding_the_install_stops_update_mode_before_it_runs(
    start: Callable[..., tuple[Window, Path]],
) -> None:
    window, calls = start(args=["--update"], prepare=_LIVE_MARKER)
    window.wait("!document.getElementById('failure').hidden")
    assert "An update is still finishing (process 1)." in window.text("failure-reason")
    assert calls.read_text() == ""


def _upstream(at: Path) -> tuple[Path, str]:
    """A repository whose `main` is one commit holding this tree as committed (what a release would publish)."""
    root = Path(__file__).resolve().parents[2]
    work = at / "upstream-work"
    work.mkdir()
    archive = subprocess.Popen(["git", "-C", str(root), "archive", "HEAD"], stdout=subprocess.PIPE)
    subprocess.run(["tar", "-x", "-C", str(work)], stdin=archive.stdout, check=True)
    assert archive.wait() == 0
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(work)]
    for step in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "this tree"]):
        subprocess.run([*git, *step], check=True, capture_output=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    bare = at / "run0" / "upstream.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], check=True)
    shutil.rmtree(work)
    return bare, commit


def test_the_built_app_installs_with_the_installer_it_carries(
    start: Callable[..., tuple[Window, Path]], tmp_path: Path,
) -> None:
    """No override and no pin: the deb's own install.sh (`/usr/lib/Hermes Setup/installer/`) runs, its manifest
    is the window's list, and its real stages run: prerequisites, the clone of the repository, the config.
    Cancel then stops the dependency stage (a download) and everything it started."""
    _bare, commit = _upstream(tmp_path)
    deb = next(Path(BUILT).glob("*.deb"))
    # The clone runs as root in the container: git serves only a repository root owns.
    install = f"dpkg -i '/setup/{deb.name}' && chown -R root /work/upstream.git"
    window, calls = start(app="/usr/bin/hermes-setup", prepare=("sh", "-c", install), HERMES_SETUP_INSTALLER="",
                          HERMES_REPO_URL="file:///work/upstream.git")
    window.click("#install")
    window.wait("document.querySelectorAll('#stages li').length > 0 || !document.getElementById('failure').hidden")
    names = window.run("[...document.querySelectorAll('#stages li')].map(li => li.dataset.stage)")
    manifest = subprocess.run(["sh", str(Path(__file__).resolve().parents[2] / "packaging" / "install.sh"),
                               "--manifest"], capture_output=True, text=True, check=True).stdout
    assert names == [stage["name"] for stage in json.loads(manifest)["stages"]], window.text("output")
    window.wait("document.querySelector('#stages li[data-stage=\"python-deps\"]').dataset.state === 'running'")
    window.click("#cancel")
    window.wait("!document.getElementById('failure').hidden")
    states = dict(window.run(STATES))  # type: ignore[arg-type]
    assert [states[name] for name in ("prerequisites", "repository", "config", "python-deps")] == [
        "done", "done", "done", "failed"], states
    assert window.text("failure-reason") == "cancelled by user"
    assert calls.read_text() == ""  # the stand-in installer never ran
    head = subprocess.run(["docker", "exec", window.container, "git", "-C", "/work/home/hermes-agent", "rev-parse",
                           "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    assert head == commit and (calls.parent / "home" / "config.yaml").is_file()
    left = subprocess.run(["docker", "exec", window.container, "pgrep", "-f", "install.sh"], capture_output=True,
                          text=True, check=False)
    assert left.stdout == "", f"the cancelled installer left processes: {left.stdout}"
