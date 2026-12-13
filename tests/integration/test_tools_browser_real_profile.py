"""Real-profile browsing (`browser.use_real_profile`) end to end on Linux: a user whose default browser is
Chromium (xdg-settings answers `chromium.desktop`, `chromium` on PATH is the pm store's Chromium) and whose
profile already holds a site's login cookie. browser_exec then browses signed in, on a snapshot under
`<home>/browser-profile/chromium` that only the owner can read, with the user's own profile left as it was;
consent off stops that browser and deletes the snapshot; a profile that cannot load gives a fresh browser and
`main`'s note, once. `main`'s browser/session_real_profile.py and hermes_cli/browser_connect.py.
"""

import json
import os
import stat
import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from tests.integration.own_store import own_store
from tests.integration.waiting import until

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.browser import browser_exec, cdp
from hermes.tools.registry.types import ConversationState, ToolContext

RUNTIME = Path("/home/dev/workspaces/_refs/baseline-runtime")
CHROME = RUNTIME / "chromium-1254" / "chrome-linux64" / "chrome"
pytestmark = [pytest.mark.platforms("linux"),
              pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium in the pm store on this machine")]
LEAN = ("--disable-gpu",)
COOKIE = "sid=signed-in-as-ada"


@pytest.fixture
def site() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = (self.headers.get("Cookie") or "no cookie").encode()
            self.send_response(200)
            if self.path == "/login":
                self.send_header("Set-Cookie", f"{COOKIE}; Max-Age=86400; Path=/")
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _devtools(profile: Path, proc: subprocess.Popen[bytes]) -> str:
    def ready() -> str | None:
        try:
            port, path = (profile / "DevToolsActivePort").read_text().splitlines()[:2]
        except (OSError, ValueError):
            return None
        return f"ws://127.0.0.1:{port}{path}"

    until(lambda: ready() is not None or proc.poll() is not None, timeout=30, interval=0.1, why="Chromium started")
    url = ready()
    assert url, "Chromium exited before it opened DevTools"
    return url


def _user(tmp: Path, site: str, default: str = "chromium.desktop") -> dict[str, str]:
    """A user's machine: a default browser, its binary on PATH, and its profile signed in to *site*."""
    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    (bin_dir / "xdg-settings").write_text(f"#!/bin/sh\n[ \"$1 $2\" = 'get default-web-browser' ] && echo {default}\n")
    (bin_dir / "chromium").write_text(f"#!/bin/sh\nexec {CHROME} {' '.join(LEAN)} \"$@\"\n")
    for script in bin_dir.iterdir():
        script.chmod(0o755)
    env = {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp), "XDG_CONFIG_HOME": str(tmp / "config"),
           "TMPDIR": "/tmp"}
    profile = tmp / "config" / "chromium"
    proc = subprocess.Popen([str(bin_dir / "chromium"), "--headless=new", "--remote-debugging-port=0",
                             f"--user-data-dir={profile}", "--no-first-run", "about:blank"],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        url = _devtools(profile, proc)
        target = cdp.call_once(url, "Target.createTarget", {"url": f"{site}/login"}, None, 10, {})["targetId"]
        until(lambda: any(c["name"] == "sid" for c in cdp.call_once(url, "Storage.getCookies", {}, None, 10, {})
                          ["cookies"]), timeout=10, interval=0.1, why="the login cookie was set")
        cdp.call_once(url, "Target.closeTarget", {"targetId": target}, None, 10, {})
        cdp.call_once(url, "Browser.close", {}, None, 10, {})    # a clean exit writes the cookie database
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert (profile / "Default" / "Cookies").is_file()
    return env


def _ctx(tmp: Path, env: dict[str, str], config: str) -> ToolContext:
    home, work = tmp / "home", tmp / "work"
    home.mkdir(exist_ok=True)
    work.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(config, encoding="utf-8")
    environ = {**env, "HERMES_HOME": str(home),
               "HERMES_RUNTIME_DIR": str(own_store(tmp, "chromium", RUNTIME / "chromium-1254"))}
    return ToolContext(home=Home.at(home), cwd=work, environ=environ, config=ConfigStore(home).load(lookup=environ.get),
                       session_id="it-real-profile", platform="cli", state=ConversationState())


def _exec(ctx: ToolContext, code: str, **extra: Any) -> dict[str, Any]:
    outcome = browser_exec({"code": code, **extra}, ctx)
    assert isinstance(outcome, str), outcome
    return json.loads(outcome)


def _whoami(ctx: ToolContext, site: str) -> dict[str, Any]:
    return _exec(ctx, f"new_tab({site + '/whoami'!r})\nwait_for_load()\nprint(js('document.body.textContent'))")


def _browsers_on(folder: Path) -> list[int]:
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if f"--user-data-dir={folder}".encode() in Path(f"/proc/{pid}/cmdline").read_bytes():
                found.append(int(pid))
        except OSError:
            continue
    return found


def _main_process(folder: Path) -> list[int]:
    """The browser process itself (its renderers and helpers carry `--type=`)."""
    return [pid for pid in _browsers_on(folder) if b"--type=" not in Path(f"/proc/{pid}/cmdline").read_bytes()]


def _tree(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def test_a_consented_profile_browses_signed_in_on_an_owner_only_copy(tmp_path: Path, site: str) -> None:
    env = _user(tmp_path, site)
    profile = tmp_path / "config" / "chromium"
    before = _tree(profile)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        result = _whoami(ctx, site)
        assert result["success"] is True, result
        assert result["output"].strip() == COOKIE and "real_profile_unavailable" not in result
        assert _browsers_on(copy) and not _browsers_on(profile)        # the copy runs, the user's profile does not
        assert (copy / ".hermes-snapshot-complete").read_text() == "Default"
        # The copies of the user's cookies and logins are owner-only (main's #96729), and so are their folders.
        for path in (copy.parent, copy, copy / "Default" / "Cookies", copy / "Local State"):
            assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0, path
        assert json.loads((copy / "Local State").read_text())["profile"]["last_used"] == "Default"
        assert _tree(profile) == before                                  # nothing written into the user's profile
    finally:
        ctx.state.close()
    until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))


def test_consent_off_stops_that_browser_and_deletes_the_copies(tmp_path: Path, site: str) -> None:
    env = _user(tmp_path, site)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        assert _whoami(ctx, site)["output"].strip() == COOKIE
        off = _ctx(tmp_path, env, "browser:\n  use_real_profile: false\n")
        try:
            result = _whoami(off, site)
            assert result["output"].strip() == "no cookie" and "real_profile_unavailable" not in result, result
            assert not (tmp_path / "home" / "browser-profile").exists()
            until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))
        finally:
            off.state.close()
    finally:
        ctx.state.close()


@pytest.mark.parametrize(("default", "config", "reason"), [
    ("firefox.desktop", "", "browser.use_real_profile is on, but your default browser is not a supported Chromium "
     "browser (Chrome, Edge, Brave, Brave Origin, Chromium). Real-profile browsing requires a Chromium default; set "
     "one or turn the toggle off."),
    ("google-chrome-beta.desktop", "", "browser.use_real_profile is on, but your default browser is a pre-release "
     "Chromium channel (Beta / Dev / Canary), which real-profile browsing does not support. Set your default to a "
     "stable Chrome / Edge / Brave / Brave Origin / Chromium, or turn the toggle off."),
    ("chromium.desktop", "  real_profile_pin: Profile 9\n", "browser.use_real_profile is on, but "
     "browser.real_profile_pin is set to 'Profile 9' but that profile directory does not exist under {src!r}. "
     "Profile directories are named like 'Default' or 'Profile 2' — list them with: ls {src!r}. Fix the pin, or "
     "remove it to fall back to the last-used profile."),
])
def test_a_profile_that_cannot_load_gives_a_fresh_browser_and_says_why_once(
        tmp_path: Path, site: str, default: str, config: str, reason: str) -> None:
    env = _user(tmp_path, site, default)
    ctx = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n" + config)
    try:
        first = _whoami(ctx, site)
        src = str(tmp_path / "config" / "chromium")
        assert first["output"].strip() == "no cookie", first
        assert first["real_profile_unavailable"] == (
            reason.format(src=src) + " Using a fresh browser without the user's logins for this session instead; "
            "tell the user if the task needs their accounts.")
        assert "real_profile_unavailable" not in _whoami(ctx, site)           # said once, on the first result
        assert not (tmp_path / "home" / "browser-profile" / "chromium" / ".hermes-snapshot-complete").exists()
    finally:
        ctx.state.close()


def test_two_conversations_of_one_profile_share_one_browser(tmp_path: Path, site: str) -> None:
    env = _user(tmp_path, site)
    first = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    second = _ctx(tmp_path, env, "browser:\n  use_real_profile: true\n")
    copy = tmp_path / "home" / "browser-profile" / "chromium"
    try:
        assert _whoami(first, site)["output"].strip() == COOKIE
        browser = _main_process(copy)
        assert _whoami(second, site)["output"].strip() == COOKIE
        assert _main_process(copy) == browser
        first.state.close()
        assert _whoami(second, site)["output"].strip() == COOKIE           # the other conversation keeps it
    finally:
        first.state.close()
        second.state.close()
    until(lambda: not _browsers_on(copy), timeout=10, interval=0.1, why=lambda: _browsers_on(copy))
