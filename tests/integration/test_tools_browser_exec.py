"""browser_exec against a real Chromium: it navigates, reads and screenshots a page served from a local
HTTP server; a cloud provider's session comes from a recording stand-in for the vendor's API (its CDP
endpoint is a second real Chromium) and is released when the conversation ends; the URL floors refuse
with `main`'s words; and nothing browser_exec started outlives the conversation (TS13)."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from tests.integration.own_store import own_store
from tests.integration.standin_http import Reply, StandIn
from tests.integration.waiting import until

from hermes.agent.conversation.wire import tool_sent
from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import SurfaceContext, build_surface
from hermes.tools.browser import browser_exec
from hermes.tools.desktop.screen import Display
from hermes.tools.registry import dispatch
from hermes.tools.registry.types import ConversationState, Status, ToolContext

RUNTIME = Path("/home/dev/workspaces/_refs/baseline-runtime")
CHROME = RUNTIME / "chromium-1254" / "chrome-linux64" / "chrome"
pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium in the pm store on this machine")]
# One process per browser: the suite stays within a few processes on a shared host.
LEAN = "browser:\n  chromium_args: [--single-process, --no-zygote, --disable-gpu, --no-sandbox]\n"
PAGE = b"<html><head><title>Hermes test page</title></head><body><h1 id=h>hello from the stand-in</h1></body></html>"


def _ctx(tmp: Path, config: str = LEAN, **env: str) -> ToolContext:
    home, work = tmp / "home", tmp / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {"PATH": os.environ["PATH"], "HOME": str(tmp), "TMPDIR": "/tmp", "HERMES_HOME": str(home),
               "HERMES_RUNTIME_DIR": str(own_store(tmp, "chromium", RUNTIME / "chromium-1254")), **env}
    return ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="it-browser", platform="cli", state=ConversationState())


@pytest.fixture
def site() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/page"
    server.shutdown()
    server.server_close()


def _ours(marker: str) -> list[int]:
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker.encode() in Path(f"/proc/{pid}/cmdline").read_bytes() + Path(f"/proc/{pid}/environ").read_bytes():
                found.append(int(pid))
        except OSError:
            continue
    return found


def _exec(ctx: ToolContext, code: str, **extra: Any) -> dict[str, Any]:
    outcome = browser_exec({"code": code, **extra}, ctx)
    assert isinstance(outcome, str), outcome
    return json.loads(outcome)


def test_local_chromium_navigates_reads_and_screenshots(tmp_path: Path, site: str) -> None:
    ctx = _ctx(tmp_path)
    try:
        result = _exec(ctx, f"# Opening the test page\nnew_tab({site!r})\nwait_for_load()\n"
                            "print(js('document.title'))\nprint(js('document.getElementById(\"h\").textContent'))\n"
                            "print(capture_screenshot())")
        assert result["success"] is True and result["exit_code"] == 0, result
        assert "Hermes test page" in result["output"] and "hello from the stand-in" in result["output"]
        shot = Path(result["screenshot_path"])
        assert shot.is_file() and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        workspace = Path(result["workspace"])
        assert workspace == tmp_path / "home" / "cache" / "browser-use" / "workspace" / "it-browser"
        again = _exec(ctx, "print(js('location.href'))")       # the browser persists across calls
        assert again["output"].strip() == site
        assert _ours(str(tmp_path / "home" / "cache" / "browser" / "chromium"))
    finally:
        ctx.state.close()
    until(lambda: not _ours(str(tmp_path)), timeout=5, interval=0.1, why=lambda: _ours(str(tmp_path)))      # Chromium and the harness daemon died with the conversation


def test_a_named_session_and_the_result_shape(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    try:
        result = _exec(ctx, "import sys\nprint('out')\nprint('err', file=sys.stderr)\nraise SystemExit(3)",
                       session="r7k2")
        assert (result["success"], result["exit_code"], result["session"]) == (False, 3, "r7k2")
        assert result["output"] == "out\n" and "err" in result["stderr"]
        assert set(result) == {"success", "exit_code", "output", "workspace", "session", "stderr"}
        bad = _exec(ctx, "print(1)", session="../x")
        assert bad == {"error": "Invalid session name '../x': use 1-64 letters, digits, dashes, or underscores "
                                "(e.g. 'r7k2')."}
    finally:
        ctx.state.close()


def test_secrets_in_output_are_masked_before_the_stderr_cut(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    key = "sk-ant-api03-" + "Zq7x" * 20 + "AA"
    try:
        code = f"import sys\nprint({key!r})\nsys.stderr.write('x' * 3990 + {key!r})"
        result = _exec(ctx, code)
        assert key not in result["output"] and key[:20] not in result["output"]
        assert key[:12] not in result["stderr"].replace("sk-ant-api03", "")
        assert result["stderr"].endswith("\n… (stderr truncated)")
    finally:
        ctx.state.close()


@pytest.mark.parametrize(("url", "error"), [
    ("http://169.254.169.254/latest/meta-data/", "Blocked: URL targets a cloud metadata endpoint"),
    ("http://metadata.google.internal/computeMetadata/v1/", "Blocked: URL targets a cloud metadata endpoint"),
    ("https://example.com/?key=sk-ant-api03-" + "A" * 80, "Blocked: URL contains what appears to be an API key or "
                                                          "token. Secrets must not be sent in URLs."),
])
def test_floors_that_hold_on_every_backend(tmp_path: Path, url: str, error: str) -> None:
    ctx = _ctx(tmp_path)
    assert _exec(ctx, f"new_tab({url!r})") == {"error": error}
    assert ctx.state.extra.get("browser") is None or not ctx.state.extra["browser"].sessions


def test_the_website_blocklist(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, LEAN + "security:\n  website_blocklist:\n    enabled: true\n    domains: [blocked.test]\n")
    result = _exec(ctx, "new_tab('https://www.blocked.test/x')")
    assert result == {"error": "Blocked by website policy: 'www.blocked.test' matched rule 'blocked.test' from config"}


def _chromium(tmp: Path) -> tuple[subprocess.Popen[bytes], str]:
    profile = tmp / "vendor-browser"
    profile.mkdir()
    proc = subprocess.Popen([str(CHROME), "--remote-debugging-port=0", f"--user-data-dir={profile}", "--headless=new",
                             "--single-process", "--no-zygote", "--disable-gpu", "--no-sandbox", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            port, path = (profile / "DevToolsActivePort").read_text().splitlines()[:2]
            return proc, f"ws://127.0.0.1:{port}{path}"
        except (OSError, ValueError):
            time.sleep(0.1)
    proc.kill()
    raise AssertionError("the vendor's Chromium did not start")


@pytest.mark.parametrize("vendor", ["browserbase", "firecrawl"])
def test_a_cloud_session_is_created_driven_and_released(tmp_path: Path, vendor: str) -> None:
    browser, ws = _chromium(tmp_path)
    created = {"browserbase": {"id": "bb-1", "connectUrl": ws}, "firecrawl": {"id": "fc-1", "cdpUrl": ws}}[vendor]
    with StandIn({"POST /api.browserbase.com/v1/sessions": Reply(created, 201),
                  "POST /api.browserbase.com/v1/sessions/bb-1": Reply({"id": "bb-1"}),
                  "POST /api.firecrawl.dev/v2/browser": Reply(created),
                  "DELETE /api.firecrawl.dev/v2/browser/fc-1": Reply({"success": True})}) as standin:
        env = {"browserbase": {"BROWSERBASE_API_KEY": "bb_live_KEY", "BROWSERBASE_PROJECT_ID": "proj-9",
                               "BROWSERBASE_BASE_URL": standin.base("https://api.browserbase.com")},
               "firecrawl": {"FIRECRAWL_API_KEY": "fc-KEY", "FIRECRAWL_API_URL": standin.base("https://api.firecrawl.dev")},
               }[vendor]
        ctx = _ctx(tmp_path, LEAN + f"  cloud_provider: {vendor}\n", **env)
        try:
            page = "data:text/html,<title>cloud page</title>"
            result = _exec(ctx, f"new_tab({page!r})\nwait_for_load()\nprint(js('document.title'))")
            assert result["success"] and "cloud page" in result["output"], result
            private = _exec(ctx, "new_tab('http://10.1.2.3/')")
            assert "error" not in private          # a private URL goes to the local sidecar, not the vendor
        finally:
            ctx.state.close()
            browser.kill()
        sent = [(r.method, r.vendor_path, r.json()) for r in standin.requests]
    if vendor == "browserbase":
        assert sent == [("POST", "/v1/sessions", {"projectId": "proj-9", "keepAlive": True, "proxies": True}),
                        ("POST", "/v1/sessions/bb-1", {"projectId": "proj-9", "status": "REQUEST_RELEASE"})]
        assert all(r.headers["x-bb-api-key"] == "bb_live_KEY" for r in standin.requests)
    else:
        assert sent == [("POST", "/v2/browser", {"ttl": 300}), ("DELETE", "/v2/browser/fc-1", None)]
        assert all(r.headers["authorization"] == "Bearer fc-KEY" for r in standin.requests)


def test_a_cloud_backend_refuses_private_urls_without_the_sidecar(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, LEAN + "  cloud_provider: browserbase\n  auto_local_for_private_urls: false\n",
               BROWSERBASE_API_KEY="k", BROWSERBASE_PROJECT_ID="p")
    for url in ("http://127.0.0.1:9/", "http://[::ffff:0:127.0.0.1]/", "http://10.0.0.5/admin"):
        assert _exec(ctx, f"new_tab({url!r})") == {
            "error": "Blocked: URL targets a private or internal address"}


def test_no_hermes_credential_reaches_the_harness(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path, LEAN + "  cloud_provider: local\n", ANTHROPIC_AUTH_TOKEN="sk-ant-oat01-secret",
               OPENAI_API_KEY="sk-proj-secret",
               BROWSER_USE_API_KEY="bu_key_for_the_harness")
    try:
        result = _exec(ctx, "import os\nprint(sorted(k for k in os.environ if 'KEY' in k or 'TOKEN' in k))",
                       session="envcheck")
        names = json.loads(result["output"].replace("'", '"'))
        assert "ANTHROPIC_AUTH_TOKEN" not in names and "OPENAI_API_KEY" not in names
        assert "BROWSER_USE_API_KEY" in names        # the one credential the harness itself reads
    finally:
        ctx.state.close()


STUB = """#!/bin/sh
# Stands in for the `lightpanda` binary: `serve --host H --port P` runs a CDP server on that port.
if [ "$1" = help ]; then echo "serve  --host --port --http-cache-dir --block-private-networks"; exit 0; fi
port=""; while [ $# -gt 0 ]; do [ "$1" = --port ] && port=$2; echo "$1" >> "{log}"; shift; done
exec "{chrome}" --remote-debugging-port="$port" --user-data-dir="{profile}" --headless=new --single-process \\
    --no-zygote --disable-gpu --no-sandbox about:blank
"""


def test_the_lightpanda_engine_is_launched_and_driven(tmp_path: Path, site: str) -> None:
    scratch = Path("/home/dev/workspaces/_refs/tmp/tools3/media/browser")   # /tmp may be mounted noexec
    bin_dir = Path(tempfile.mkdtemp(dir=scratch if scratch.is_dir() else tmp_path))
    log = tmp_path / "args.log"
    (bin_dir / "lightpanda").write_text(STUB.format(log=log, chrome=CHROME, profile=tmp_path / "lp-profile"))
    (bin_dir / "lightpanda").chmod(0o755)
    ctx = _ctx(tmp_path, "browser:\n  engine: lightpanda\n", PATH=f"{bin_dir}:{os.environ['PATH']}")
    try:
        result = _exec(ctx, f"new_tab({site!r})\nwait_for_load()\nprint(js('document.title'))")
        assert result.get("success") and "Hermes test page" in result["output"], result
        args = log.read_text().split()
        assert args[:5] == ["serve", "--host", "127.0.0.1", "--port", args[4]] and "--http-cache-dir" in args
        assert "--block-private-networks" not in args          # a local backend may reach loopback
        assert (tmp_path / "home" / "cache" / "browser-use" / "lightpanda" / "http-cache").is_dir()
    finally:
        ctx.state.close()
        shutil.rmtree(bin_dir, ignore_errors=True)
    until(lambda: not _ours(str(tmp_path / "lp-profile")), timeout=5, interval=0.1,
          why=lambda: _ours(str(tmp_path / "lp-profile")))


def test_a_model_that_sees_gets_the_screenshot_sized_for_the_conversation(tmp_path: Path, site: str) -> None:
    """Where the model sees pictures in a tool result (`ToolContext.pictures`), the call's screenshot goes
    beside the JSON, within `vision.embed_target_bytes` (256 KB) and 1568 px, as `main` attaches it."""
    import base64
    import io
    from dataclasses import replace

    from PIL import Image

    from hermes.tools.registry.types import ToolOutcome

    ctx = replace(_ctx(tmp_path), pictures=True)
    try:
        outcome = browser_exec({"code": f"new_tab({site!r})\nwait_for_load()\nprint(capture_screenshot())"}, ctx)
        assert isinstance(outcome, ToolOutcome), outcome
        result = json.loads(outcome.content)
        assert result["success"] is True and Path(result["screenshot_path"]).is_file()
        text, image = tool_sent(outcome.content, outcome.parts)
        assert text == {"type": "text", "text": outcome.content + "\n\nThe screenshot from this call is attached — "
                                                                  "inspect it with your native vision."}
        url = image["image_url"]["url"]
        mime, data = url.removeprefix("data:").split(";base64,")
        picture = Image.open(io.BytesIO(base64.b64decode(data)))
        assert len(url) <= 256 * 1024 and max(picture.size) <= 1568
        assert mime == ("image/png" if picture.format == "PNG" else "image/jpeg")
    finally:
        ctx.state.close()


@pytest.mark.skipif(not shutil.which("Xvfb"), reason="needs private Xvfb")
def test_browser_exec_shares_only_the_agents_private_screen(tmp_path: Path, site: str) -> None:
    import base64
    import io

    from PIL import Image

    ctx = _ctx(tmp_path, "browser:\n  cloud_provider: local\n", DISPLAY=":not-the-users-display")
    surface = build_surface(SurfaceContext("cli", "gpt-5", "openai", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("browser", "terminal"), assume_available=True))
    display = Display(ctx.home.key)
    viewer = object()
    navigate = ToolCall("1", "browser_exec", json.dumps({
        "code": f"new_tab({site!r})\nwait_for_load()\n"
                "js(\"document.body.style.backgroundColor = 'rgb(12,232,76)'\")\nprint(js('document.title'))"}))
    inspect = ToolCall("2", "browser_exec", json.dumps({"code": "print(js('document.title'))"}))
    try:
        display.start(viewer, 800, 600)
        opened = dispatch.run(navigate, surface, ctx).outcome
        assert "Hermes test page" in opened.content, opened
        deadline = time.monotonic() + 5
        while True:
            with Image.open(io.BytesIO(base64.b64decode(display.send("frame")))) as picture:
                center = picture.convert("RGB").getpixel((400, 300))
                assert isinstance(center, tuple)
                red, green, blue = center
            if red < 30 and green > 200 and 55 < blue < 95:
                break
            assert time.monotonic() < deadline, "the tool's test page never appeared on Screen"
            time.sleep(0.05)
        display.control(viewer, True)
        blocked = dispatch.run(inspect, surface, ctx).outcome
        assert blocked.status is Status.DENIED and "viewer controls" in blocked.content
        display.control(viewer, False)
        assert "Hermes test page" in dispatch.run(inspect, surface, ctx).outcome.content
        display.detach(viewer)
        assert dispatch.run(inspect, surface, ctx).outcome.status is Status.DENIED
    finally:
        display.close()
        ctx.state.close()


@pytest.mark.parametrize("setting", ["executable", "harness"])
def test_browser_child_paths_expand_under_the_selected_home(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str) -> None:
    from hermes.tools.browser import harness, settings

    host = tmp_path / "other"
    monkeypatch.setenv("HOME", str(host))
    monkeypatch.setenv("USERPROFILE", str(host))
    ctx = _ctx(tmp_path, "browser:\n  executable_path: ~/bin/chrome\n  user_data_dir: ~/profile\n",
               BH_HOME="~/browser-home", USERPROFILE=str(tmp_path))
    if setting == "executable":
        config = settings.read(ctx)
        assert Path(config.executable) == tmp_path / "bin/chrome"
        assert Path(config.user_data_dir) == tmp_path / "profile"
    else:
        env = harness.environ(ctx, name="test", workspace=None)
        assert Path(env["BH_TMP_DIR"]).parent == tmp_path / "browser-home/tmp"
    assert not host.exists()


@pytest.mark.parametrize("action", ["reap", "close"])
def test_a_late_browser_timer_cannot_close_an_active_call_or_restart_after_teardown(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    from hermes.tools.browser import harness, session
    from hermes.tools.exec.spawn import Finished

    ctx = _ctx(tmp_path)
    state = session.of(ctx.state)
    key = ctx.session_id
    saved = session.Session(key, session.Kind.OVERRIDE, "local-fixture", ctx.turn)
    state.sessions[key] = saved
    entered, proceed = threading.Event(), threading.Event()

    def delayed_reap() -> None:
        entered.set()
        if proceed.wait(5):
            state._reap()

    timer = state._timer = threading.Timer(0, delayed_reap)
    timer.start()
    assert entered.wait(5)

    def execute(*args: object) -> Finished:
        if action == "close":
            state.close()
        proceed.set()
        timer.join(5)
        assert not timer.is_alive()
        return Finished(b"done", b"", 0)

    monkeypatch.setattr(harness, "available", lambda: True)
    monkeypatch.setattr(harness, "execute", execute)
    try:
        browser_exec({"code": "print('test')"}, ctx)
        assert proceed.is_set()
        if action == "reap":
            assert state.sessions.get(key) is saved
        else:
            assert not state.sessions and (state._timer is None or not state._timer.is_alive())
    finally:
        proceed.set()
        timer.join(5)
        ctx.state.close()


def test_a_persistent_browser_outlives_its_first_chat_then_reopens(tmp_path: Path) -> None:
    from hermes.tools.browser import session

    profile = tmp_path / "persistent"
    config = LEAN + f"  user_data_dir: '{profile}'\n"

    def chat(name: str) -> ToolContext:
        root = tmp_path / name
        root.mkdir()
        return _ctx(root, config)

    first, second, later = chat("one"), chat("two"), chat("later")
    try:
        assert _exec(first, "print(1)")["success"]
        note = profile / "user-data"
        note.write_text("keep")
        result = _exec(second, "print(2)")
        assert result["success"], result
        assert (session.of(first.state).sessions[first.session_id].cdp_url
                == session.of(second.state).sessions[second.session_id].cdp_url)
        first.state.close()
        result = _exec(second, "print(js('2+3'))")
        assert result["success"] and "5" in result["output"], result
        second.state.close()
        assert not _ours(str(profile))
        assert note.read_text() == "keep"
        result = _exec(later, "print(3)")
        assert result["success"], result
    finally:
        first.state.close()
        second.state.close()
        later.state.close()
    assert not _ours(str(profile)) and note.read_text() == "keep"


BUSY = (b"<html><body style='margin:0'><button id=b style='width:300px;height:300px' "
        b"onmousedown='const t=Date.now(); while (Date.now() - t < 120000) {}'>Submit</button></body></html>")


def test_a_run_stopped_at_its_deadline_says_what_happened_and_never_just_retry(tmp_path: Path) -> None:
    """Harness item 61. A run stopped at its deadline answered "The daemon may still be working; retry with a larger
    timeout_s", and a model that re-ran its code clicked submit a second time. The answer now lists the
    page-changing steps that finished and the one in flight (it may or may not have happened), keeps typed text
    out, and says to check the page and run only what did not happen."""
    class Busy(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(BUSY)))
            self.end_headers()
            self.wfile.write(BUSY)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Busy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/form"
    ctx = _ctx(tmp_path)
    try:
        answer = _exec(ctx, f"new_tab({url!r})\nwait_for_load()\nprint(page_info())\n"
                            "type_text('hunter2 secret words')\nclick_at_xy(50, 50)\nprint('never')", timeout_s=5)
        error = answer["error"]
        assert "timed out after 5s" in error and f"done: new_tab({url!r})" in error, error
        assert "done: type_text(<20 characters>)" in error and "hunter2" not in error, error
        assert "may or may not have happened: click_at_xy(50, 50)" in error, error
        assert "run only the steps that did not happen" in error and "retry with a larger" not in error
        steps = [line.strip() for line in error.splitlines() if line.strip().startswith(("done:", "may or"))]
        assert len(steps) == 3, steps   # the waits and looks in between are not steps
        assert not list((tmp_path / "home" / "cache" / "browser-use" / "journals").iterdir())
    finally:
        ctx.state.close()
        server.shutdown()
        server.server_close()
    until(lambda: not _ours(str(tmp_path)), timeout=10, interval=0.1, why=lambda: _ours(str(tmp_path)))


def _debian() -> bool:
    return shutil.which("docker") is not None and subprocess.run(
        ["docker", "image", "inspect", "debian:trixie-slim"], capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not _debian(), reason="docker or debian:trixie-slim is not here")
def test_localhost_while_the_terminal_runs_in_a_container_says_where_it_points(tmp_path: Path, site: str) -> None:
    """Harness item 60. The browser runs on this computer; a dev server the agent started in a docker terminal
    listens on the container's own localhost. With the terminal isolated, a loopback URL is refused as `main` refuses
    it (the browser may reach nothing the terminal can't), and the refusal now says why and what to do; with private
    URLs allowed it loads, and the result carries the same note. With the terminal on this computer, no note."""
    from hermes.tools.exec.terminal import terminal

    docker = "terminal:\n  backend: docker\n  docker_image: debian:trixie-slim\n  container_persistent: false\n" \
             "  docker_network: false\n"
    ctx = _ctx(tmp_path, LEAN + docker)
    try:
        assert json.loads(terminal({"command": "echo up"}, ctx))["output"] == "up"
        refused = _exec(ctx, f"new_tab({site!r})")["error"]
        assert refused.startswith("Blocked: URL targets a private or internal address. localhost here is this "
                                  "computer's, but your terminal runs in the docker environment"), refused
    finally:
        ctx.state.close()
    (tmp_path / "allowed").mkdir()
    (tmp_path / "local").mkdir()
    allowed = _ctx(tmp_path / "allowed", LEAN.replace("browser:\n", "browser:\n  allow_private_urls: true\n")
                   + docker)
    try:
        assert json.loads(terminal({"command": "echo up"}, allowed))["output"] == "up"
        there = _exec(allowed, f"new_tab({site!r})\nwait_for_load()\nprint(js('document.title'))")
        assert "Hermes test page" in there["output"] and "cannot reach" in there["loopback_note"], there
        assert "loopback_note" not in _exec(allowed, "print(js('1+1'))")
    finally:
        allowed.state.close()
    here = _ctx(tmp_path / "local")
    try:
        assert "loopback_note" not in _exec(here, f"new_tab({site!r})\nwait_for_load()\nprint(1)")
    finally:
        here.state.close()
