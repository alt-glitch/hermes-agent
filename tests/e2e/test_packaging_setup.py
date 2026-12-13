"""Hermes Setup (`apps/setup`, `just setup build`) as a person uses it: the built window, started through
WebKitGTK's WebDriver (`tauri-driver`) under a virtual display inside the builder image, clicked and read.

- Install runs every stage the installer lists, in order, each with `-Json -NonInteractive` and the
  background-at-login choice; a stage that needs a person is left for later and the success screen says
  which command finishes it; the live output shows the installer's lines without their colour codes.
- A stage that fails stops the install there: the window names the stage and the installer's reason,
  later stages never start, and "Try again" runs the install again.
- Unticking "Run Hermes in the background at login" passes `-NoGatewayService`.

The installer is the protocol stand-in `data/setup_installer.sh` (the real installers' protocol is held by
test_packaging_install.py). Opt-in: `HERMES_TEST_SETUP=<folder holding the built hermes-setup binary>`,
with `HERMES_TEST_SETUP_IMAGE` the builder image (default hermes-setup-builder:1, `just setup builder`).
"""

import json
import os
import selectors
import shutil
import socket
import subprocess
import time
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

BUILT = os.environ.get("HERMES_TEST_SETUP", "")
IMAGE = os.environ.get("HERMES_TEST_SETUP_IMAGE", "hermes-setup-builder:1")
INSTALLER = Path(__file__).parent / "data" / "setup_installer.sh"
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

    def __init__(self, port: int) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.session = ""

    def call(self, method: str, path: str, body: object = None) -> object:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{self.base}{path}", data=data, method=method,
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.loads(response.read() or b"{}").get("value")

    def open(self) -> None:
        answer = self.call("POST", "/session", {"capabilities": {"alwaysMatch": {
            "tauri:options": {"application": "/setup/hermes-setup"}}}})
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


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Callable[..., tuple[Window, Path]]]:
    names: list[str] = []

    def launch(**env: str) -> tuple[Window, Path]:
        port, native = _free_port(), _free_port()
        work = tmp_path / f"run{len(names)}"
        work.mkdir()
        shutil.copy(INSTALLER, work / "install.sh")
        (work / "calls").touch()
        os.chmod(work, 0o777)
        os.chmod(work / "calls", 0o666)
        name = f"hermes-setup-e2e-{uuid.uuid4().hex[:8]}"
        names.append(name)
        since = subprocess.run(["docker", "info", "--format", "{{.SystemTime}}"], capture_output=True, text=True,
                               check=True).stdout.strip()
        variables = {"SETUP_CALLS": "/work/calls", "HERMES_SETUP_INSTALLER": "/work/install.sh", **env}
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
        window = Window(port)
        window.open()
        return window, work / "calls"

    yield launch
    for name in names:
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
    window.click("#retry")
    window.wait("document.querySelectorAll('#stages li[data-state=failed]').length === 1 && "
                "!document.getElementById('failure').hidden && "
                "document.querySelectorAll('#stages li').length === 4")
    assert calls.read_text().splitlines().count("-Manifest") == 2


def test_the_background_choice_reaches_the_installer(start: Callable[..., tuple[Window, Path]]) -> None:
    window, calls = start()
    window.click("#gateway-service")
    window.click("#install")
    window.wait("!document.getElementById('success').hidden")
    stages = [line for line in calls.read_text().splitlines() if line.startswith("-Stage")]
    assert stages and all(line.endswith("-NonInteractive -NoGatewayService") for line in stages)
