"""A user's machine for real-profile browsing tests: Chromium as the default browser (xdg-settings answers
`chromium.desktop` unless told otherwise, `chromium` on PATH is the pm store's Chromium with its sandbox) and a
profile signed in to a local site whose pages echo the Cookie header they receive."""

import os
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from tests.integration.waiting import until

from hermes.tools.browser import cdp

RUNTIME = Path("/home/dev/workspaces/_refs/baseline-runtime")
CHROME = RUNTIME / "chromium-1254" / "chrome-linux64" / "chrome"
COOKIE = "sid=signed-in-as-ada"


@contextmanager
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
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


LEAN = ("--disable-gpu",)


def devtools(profile: Path, proc: subprocess.Popen[bytes]) -> str:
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


def user(tmp: Path, site: str, default: str = "chromium.desktop") -> dict[str, str]:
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
        url = devtools(profile, proc)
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


